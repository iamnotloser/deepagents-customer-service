import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError,SQLAlchemyError
from sqlalchemy.orm import Session

from . import attachments, avatars, connections, subject_quota
from .db import SessionLocal, get_db
from .models import (
    ApprovalRequest, ChatAttachment, CsatSurvey, DemoMember, MemoryConsent, Message, MessageFeedback, Order, SlotFillingProgress,
    Ticket, TicketEvent, User,
)
from .memory import memory_store
from .presentation import (
    csat_view, event_view, feedback_view, message_view, order_view, refund_approval_view, ticket_view,
)
from .security import current_user, issue_token, passwords, require_support, user_from_token

logger = logging.getLogger(__name__)
router = APIRouter(prefix='/api/customer')
ACTIVE = ('AI_SERVING', 'WAITING_AGENT', 'PROCESSING', 'ON_HOLD', 'WAITING_CONFIRM')
CSAT_DEFAULT_WINDOW_MS = 7 * 24 * 60 * 60 * 1000


def now_ms() -> int:
    return time.time_ns() // 1_000_000


def new_id(prefix: str) -> str:
    return f'{prefix}-{uuid4().hex}'


class Register(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=6, max_length=64)
    nickname: str = Field(default='', max_length=80)
    phone: str = Field(default='', max_length=32)


class Login(BaseModel):
    username: str
    password: str


class Reason(BaseModel):
    reason: str = Field(default='', max_length=1000)


class CloseRequest(BaseModel):
    force: bool = False
    reason: str | None = Field(default=None, max_length=1000)


class ConsentInput(BaseModel):
    granted: bool
    consentVersion: str = Field(default='v1', max_length=40)


class ForgetInput(BaseModel):
    content: str = Field(min_length=1, max_length=500)


class AddMemoryInput(BaseModel):
    content: str = Field(min_length=1, max_length=500)


class FeedbackInput(BaseModel):
    sessionId: str = Field(max_length=64)
    messageId: str = Field(max_length=64)
    type: str = Field(max_length=10)
    comment: str | None = Field(default=None, max_length=500)


class RefundFormInput(BaseModel):
    sessionId: str | None = Field(default=None, max_length=128)
    message: str = Field(default='', max_length=4000)


@router.post('/auth/register')
def register(data: Register, db: Session = Depends(get_db)):
    username = data.username.strip()
    if len(username) < 3:
        raise HTTPException(400, '用户名长度至少为 3')
    user = User(id=new_id('U'), username=username, password_hash=passwords.hash(data.password),
                nickname=data.nickname.strip() or username, phone=data.phone)
    db.add(user)
    try:
        db.flush()
        db.add(Order(id=new_id('DEMO'), user_id=user.id, product_name='演示商品（非真实订单）',
                     amount='99.00', status='SHIPPED', created_at_ms=now_ms()))
        db.add(DemoMember(user_id=user.id, level='演示会员', points=0, points_expiring=0,
                          benefits='仅供演示，不提供真实会员权益。'))
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, '用户名已存在') from None
    return {'userId': user.id}


@router.post('/auth/login')
def login(data: Login, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.username == data.username.strip()))
    if user is None or not passwords.verify(data.password, user.password_hash):
        raise HTTPException(401, '用户名或密码错误')
    token, expiry = issue_token(user)
    return {'token': token, 'userId': user.id, 'nickname': user.nickname, 'expiresAtMs': expiry}


@router.get('/auth/me')
def me(user: User = Depends(current_user)):
    return {'userId': user.id, 'username': user.username, 'nickname': user.nickname, 'phone': user.phone, 'avatarUrl': user.avatar_url}


@router.post('/auth/avatar')
async def upload_avatar(file: UploadFile = File(...), user: User = Depends(current_user),
                       db: Session = Depends(get_db)):
    try:
        extension = avatars.validate_file_name(file.filename or '')
    except avatars.AvatarValidationError as error:
        raise HTTPException(error.status_code, str(error)) from None
    try:
        data = await file.read(avatars.MAX_AVATAR_SIZE_BYTES + 1)
    except Exception:
        logger.exception('avatar read failed, user_id=%s', user.id)
        raise HTTPException(500, '头像保存失败') from None
    try:
        storage_path, avatar_url = avatars.store_avatar(data, extension)
    except avatars.AvatarValidationError as error:
        raise HTTPException(error.status_code, str(error)) from None
    except Exception:
        logger.exception('avatar disk store failed, user_id=%s', user.id)
        raise HTTPException(500, '头像保存失败') from None

    user.avatar_url = avatar_url
    try:
        db.commit()
    except Exception:
        db.rollback()
        avatars.delete_avatar(storage_path)
        logger.exception('avatar metadata persist failed, user_id=%s', user.id)
        raise HTTPException(500, '头像保存失败') from None
    return {'avatarUrl': avatar_url}


@router.post('/auth/revoke-sessions')
def revoke(user: User = Depends(current_user), db: Session = Depends(get_db)):
    user = db.get(User, user.id)
    user.session_epoch += 1
    db.commit()
    return {'revoked': True, 'sessionEpoch': user.session_epoch}


def owned_ticket(db: Session, user_id: str, ticket_id: str) -> Ticket:
    ticket = db.scalar(select(Ticket).where(Ticket.id == ticket_id, Ticket.user_id == user_id))
    if ticket is None:
        raise HTTPException(404, '工单不存在')
    return ticket


def owned_session(db: Session, user_id: str, session_id: str) -> Ticket:
    ticket = db.scalar(select(Ticket).where(Ticket.session_id == session_id, Ticket.user_id == user_id))
    if ticket is None:
        raise HTTPException(404, '会话不存在')
    return ticket


def invite_csat(db: Session, session_id: str, timestamp: int) -> CsatSurvey:
    """工单进入终态时幂等发出 CSAT 邀请；已有记录时保留邀请时间和评分。"""
    survey = db.get(CsatSurvey, session_id)
    if survey is None:
        survey = CsatSurvey(session_id=session_id, scope_id='default', score=None, comment=None,
                            invited_at_ms=timestamp, submitted_at_ms=0)
        db.add(survey)
    return survey


@router.get('/csat/summary', dependencies=[Depends(require_support)])
def csat_summary(
    scope_id: str | None = Query(default=None, alias='scopeId'),
    window_start_ms: int | None = Query(default=None, alias='windowStartMs'),
    window_end_ms: int | None = Query(default=None, alias='windowEndMs'),
    db: Session = Depends(get_db),
):
    end_ms = window_end_ms if window_end_ms is not None else now_ms()
    start_ms = window_start_ms if window_start_ms is not None else end_ms - CSAT_DEFAULT_WINDOW_MS
    scope = scope_id if scope_id and scope_id.strip() else 'default'
    surveys = db.scalars(
        select(CsatSurvey).where(
            CsatSurvey.scope_id == scope,
            CsatSurvey.invited_at_ms >= start_ms,
            CsatSurvey.invited_at_ms < end_ms,
        )
    ).all()
    answered_scores = [survey.score for survey in surveys if survey.score is not None]
    invited = len(surveys)
    answered = len(answered_scores)
    satisfied = sum(score >= 4 for score in answered_scores)
    total_score = sum(answered_scores)
    return {
        'invited': invited,
        'answered': answered,
        'satisfied': satisfied,
        'totalScore': total_score,
        'csat': satisfied / answered if answered else 0.0,
        'responseRate': answered / invited if invited else 0.0,
        'averageScore': total_score / answered if answered else 0.0,
    }


async def publish_ticket_event(ticket: Ticket, event: TicketEvent) -> None:
    await connections.publish_to_all(ticket.user_id, {
        'type': 'ticket_event',
        'data': {
            'ticketId': ticket.id,
            'eventId': event.id,
            'eventType': event.event_type,
            'fromStatus': event.from_status,
            'toStatus': event.to_status,
            'actorType': event.actor_type,
            'ts': event.created_at_ms,
        },
    })


def store_pdf_attachment(data: bytes, file_name: str, session_id: str, user_id: str) -> ChatAttachment:
    # Use a separate session because parsing and storage run outside the event loop.
    with SessionLocal() as worker_db:
        if session_id.strip():
            owned_session(worker_db, user_id, session_id)
        return attachments.parse_and_store(worker_db, data=data, file_name=file_name, session_id=session_id,
                                           uploader_id=user_id, channel='user_chat')


@router.post('/attachment')
async def upload_attachment(file: UploadFile = File(...), sessionId: str | None = Form(default=None),
                            user: User = Depends(current_user), db: Session = Depends(get_db)):
    session_id = sessionId or ''
    if session_id.strip():
        owned_session(db, user.id, session_id)
    # 多读 1 字节即可识别超限，避免恶意超大文件整体进入内存。
    try:
        data = await file.read(attachments.MAX_FILE_SIZE_BYTES + 1)
    except Exception:
        raise HTTPException(503, '附件暂时无法读取，请稍后重试') from None
    if len(data) > attachments.MAX_FILE_SIZE_BYTES:
        raise HTTPException(
            400,
            f'file too large: exceeds {attachments.MAX_FILE_SIZE_BYTES} bytes, '
            f'limit {attachments.MAX_FILE_SIZE_BYTES // (1024 * 1024)}MB',
        )
    try:
        file_name = file.filename or ''
        if file_name.lower().endswith('.pdf'):
            user_id = user.id
            db.close()  # Release the request connection before waiting on the isolated worker.
            record = await asyncio.to_thread(store_pdf_attachment, data, file_name, session_id, user_id)
        else:
            record = attachments.parse_and_store(
                db, data=data, file_name=file_name, session_id=session_id,
                uploader_id=user.id, channel='user_chat',
            )
    except attachments.AttachmentValidationError as error:
        raise HTTPException(400, str(error)) from None
    except attachments.AttachmentStorageError as error:
        raise HTTPException(503, str(error)) from None
    return attachments.attachment_response(record)


@router.post('/user/sessions')
def create_session(user: User = Depends(current_user), db: Session = Depends(get_db)):
    # Lock the user row to serialize concurrent session creation on MySQL.
    db.scalar(select(User).where(User.id == user.id).with_for_update())
    # MySQL repeatable-read may already have a snapshot from authentication;
    # a locking read observes the latest committed active ticket after user-row lock.
    existing = db.scalar(select(Ticket).where(Ticket.user_id == user.id, Ticket.status.in_(ACTIVE)).with_for_update())
    if existing:
        return JSONResponse(status_code=409, content={'message': '已有进行中的会话', 'sessionId': existing.session_id,
                                                      'ticketId': existing.id, 'status': existing.status})
    timestamp = now_ms()
    ticket = Ticket(id=new_id('T'), session_id=new_id('S'), user_id=user.id, created_at_ms=timestamp, updated_at_ms=timestamp)
    db.add(ticket)
    db.flush()
    db.add(TicketEvent(ticket_id=ticket.id, event_type='CREATE', from_status=None, to_status='AI_SERVING', actor_type='USER', created_at_ms=timestamp))
    db.commit()
    return {'sessionId': ticket.session_id, 'ticketId': ticket.id}


@router.get('/user/tickets')
def tickets(status: str | None = None, page: int = Query(default=1, ge=1), size: int = Query(default=20, ge=1, le=100),
            user: User = Depends(current_user), db: Session = Depends(get_db)):
    conditions = [Ticket.user_id == user.id]
    if status:
        conditions.append(Ticket.status == status)
    total = db.scalar(select(func.count()).select_from(Ticket).where(*conditions))
    items = db.scalars(select(Ticket).where(*conditions).order_by(Ticket.created_at_ms.desc()).offset((page - 1) * size).limit(size)).all()
    return {'total': total, 'items': [ticket_view(t) for t in items]}


@router.get('/user/tickets/{ticket_id}')
def ticket_detail(ticket_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    ticket = owned_ticket(db, user.id, ticket_id)
    events = db.scalars(select(TicketEvent).where(TicketEvent.ticket_id == ticket.id).order_by(TicketEvent.id)).all()
    return {'ticket': ticket_view(ticket), 'events': [event_view(e) for e in events]}


@router.get('/user/sessions/{session_id}/messages')
def history(session_id: str, beforeId: int | None = None, limit: int = Query(default=50, ge=1, le=100),
            user: User = Depends(current_user), db: Session = Depends(get_db)):
    owned_session(db, user.id, session_id)
    q = select(Message).where(Message.session_id == session_id)
    if beforeId is not None:
        q = q.where(Message.id < beforeId)
    items = db.scalars(q.order_by(Message.id.desc()).limit(limit)).all()
    return [message_view(m) for m in reversed(items)]


def owned_bot_message(db: Session, user_id: str, session_id: str, message_id: str) -> Message:
    row=db.execute(select(Message,Ticket).join(Ticket,(Ticket.id==Message.ticket_id)&(Ticket.session_id==Message.session_id))
        .where(Ticket.user_id==user_id,Message.message_id==message_id,Message.session_id==session_id,Message.sender_type=='BOT')).first()
    if row is None:
        raise HTTPException(404, '消息来源不存在')
    item,ticket=row
    if (ticket.user_id!=user_id or ticket.session_id!=session_id or item.session_id!=session_id
            or item.message_id!=message_id or item.ticket_id!=ticket.id):
        raise HTTPException(404,'消息来源不存在')
    return item


def source_error(exc: HTTPException) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={'message': str(exc.detail)},
                        headers={'Cache-Control': 'no-store'})


@router.get('/user/sessions/{session_id}/messages/{message_id}/sources')
def answer_sources(session_id: str, message_id: str, response: Response,
                   user: User = Depends(current_user), db: Session = Depends(get_db)):
    response.headers['Cache-Control'] = 'no-store'
    try:
        from .answer_evidence import sources_for
        item=owned_bot_message(db,user.id,session_id,message_id)
        return sources_for(db,item)
    except HTTPException as exc:
        return source_error(exc)
    except SQLAlchemyError:
        return source_error(HTTPException(503,'资料来源存储暂时不可用'))


@router.get('/user/sessions/{session_id}/messages/{message_id}/sources/{source_index}')
def answer_source_preview(session_id: str, message_id: str, source_index: int, response: Response,
                          user: User = Depends(current_user), db: Session = Depends(get_db)):
    response.headers['Cache-Control'] = 'no-store'
    try:
        from .answer_evidence import sources_for
        item=owned_bot_message(db,user.id,session_id,message_id)
        return sources_for(db,item,source_index)
    except HTTPException as exc:
        return source_error(exc)
    except SQLAlchemyError:
        return source_error(HTTPException(503,'资料来源存储暂时不可用'))


REFUND_FORM = 'refund'
REFUND_APPROVAL_TYPE = 'REFUND'
# 与 Java SlotFillingForm.ORDER_NO_REGEX 一致：GMLOC 前缀单号或 6 位以上数字。
REFUND_ORDER_PATTERN = re.compile(r'(DEMO-[0-9a-f]{32}|GMLOC\w+|\d{6,})', re.ASCII | re.IGNORECASE)


@dataclass(frozen=True)
class RefundSlot:
    """退款表单槽位：带 pattern 的槽位可从任意输入抽取，自由文本槽位只在被追问的下一轮整句取值。"""
    name: str
    prompt: str
    pattern: re.Pattern[str] | None = None

    def extract(self, text: str) -> str | None:
        if self.pattern is None:
            return None
        matched = self.pattern.search(text)
        return matched.group(0) if matched else None


REFUND_SLOTS: tuple[RefundSlot, ...] = (
    RefundSlot('orderId', '请提供需要退款的订单号。', REFUND_ORDER_PATTERN),
    RefundSlot('reason', '请简要说明退款原因（如：质量问题 / 七天无理由 / 拍错了）。'),
)


def submit_refund_form(db: Session, session_id: str, message: str, timestamp: int,
                       *, owner_id: str | None = None, commit: bool = True) -> dict:
    """推进退款表单收集一轮；未收齐保存进度并追问，收齐后清理进度并生成待人工审批退款单。"""
    progress_key = f'{session_id}:{REFUND_FORM}'
    progress = db.scalar(select(SlotFillingProgress).where(SlotFillingProgress.progress_key == progress_key))
    collected: dict[str, str] = json.loads(progress.collected_json) if progress and progress.collected_json else {}
    # 1) 上一轮追问的自由文本槽位：本轮整句 trim 后作为取值。
    if progress is not None and progress.asking:
        asked = next((slot for slot in REFUND_SLOTS if slot.name == progress.asking), None)
        if asked is not None and asked.pattern is None and message.strip():
            collected[asked.name] = message.strip()
    # 2) 带正则的未填槽位：尝试从本轮文本抽取。
    for slot in REFUND_SLOTS:
        if slot.name not in collected:
            value = slot.extract(message)
            if value is not None:
                collected[slot.name] = value
    if owner_id and 'orderId' in collected:
        own_order = db.scalar(select(Order.id).where(Order.id == collected['orderId'], Order.user_id == owner_id))
        if own_order is None:
            collected.pop('orderId')
            collected.pop('reason', None)
    # 3) 第一个必填未填槽位：保存进度并继续追问。
    missing = next((slot for slot in REFUND_SLOTS if slot.name not in collected), None)
    if missing is not None:
        if progress is None:
            progress = SlotFillingProgress(progress_key=progress_key, session_id=session_id,
                                           form_name=REFUND_FORM, collected_json='{}', updated_at_ms=timestamp)
            db.add(progress)
        progress.asking = missing.name
        progress.collected_json = json.dumps(collected, ensure_ascii=False)
        progress.updated_at_ms = timestamp
        if commit:
            db.commit()
        return {'sessionId': session_id, 'complete': False, 'nextPrompt': missing.prompt, 'collected': collected}
    # 收齐：清理进度并生成待人工审批退款单；金额与退款单号留待人工审批/执行流程补齐。
    if progress is not None:
        db.delete(progress)
    approval = ApprovalRequest(
        id=new_id('AP'), type=REFUND_APPROVAL_TYPE, session_id=session_id, order_id=collected['orderId'],
        amount=None, reason=collected['reason'], created_at_ms=timestamp,
        status='PENDING', decided_at_ms=0, execution_status='NOT_APPLICABLE', execution_attempts=0,
    )
    db.add(approval)
    if commit:
        db.commit()
    return {
        'sessionId': session_id,
        'complete': True,
        'collected': collected,
        'approvalId': approval.id,
        'message': f'信息已收齐，已生成待人工审批退款单 {approval.id}。审批通过不代表退款到账，请以办理进度为准。',
    }


@router.post('/forms/refund')
def collect_refund_form(data: RefundFormInput, request: Request, db: Session = Depends(get_db)):
    if not data.message.strip():
        raise HTTPException(400, 'message 不能为空')
    session_id = data.sessionId if data.sessionId and data.sessionId.strip() else f'refund-{uuid4()}'
    ticket = db.scalar(select(Ticket).where(Ticket.session_id == session_id).with_for_update())
    if ticket:
        header = request.headers.get('Authorization', '')
        if not header.startswith('Bearer '):
            raise HTTPException(401, '请先登录')
        user = user_from_token(db, header[7:])
        if ticket.user_id != user.id:
            raise HTTPException(404, '会话不存在')
        return submit_refund_form(db, session_id, data.message, now_ms(), owner_id=user.id)
    return submit_refund_form(db, session_id, data.message, now_ms())


@router.get('/user/sessions/{session_id}/refund-approvals')
def refund_approvals(session_id: str, response: Response, page: int = 1, size: int = 10,
                     user: User = Depends(current_user), db: Session = Depends(get_db)):
    response.headers['Cache-Control'] = 'no-store'
    if page < 1 or size < 1 or size > 50:
        raise HTTPException(400, 'invalid pagination')
    owned_session(db, user.id, session_id)
    # 只返回本人订单关联的 REFUND 审批单，审批与执行状态分别返回，不做是否到账的推断。
    conditions = (ApprovalRequest.type == REFUND_APPROVAL_TYPE, ApprovalRequest.session_id == session_id,
                  Order.user_id == user.id)
    total = db.scalar(select(func.count()).select_from(ApprovalRequest)
                      .join(Order, Order.id == ApprovalRequest.order_id).where(*conditions))
    rows = db.scalars(
        select(ApprovalRequest).join(Order, Order.id == ApprovalRequest.order_id).where(*conditions)
        .order_by(ApprovalRequest.created_at_ms.desc(), ApprovalRequest.id.desc())
        .offset((page - 1) * size).limit(size)
    ).all()
    return {'total': total, 'items': [refund_approval_view(row) for row in rows]}

@router.get('/user/sessions/{session_id}/receipts/{client_id}')
def receipt(session_id: str, client_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    owned_session(db, user.id, session_id)
    item = db.scalar(select(Message).where(Message.session_id == session_id, Message.client_msg_id == client_id,
                                            Message.sender_type == 'USER', Message.sender_id == user.id))
    return {'clientMsgId': client_id, 'message': message_view(item) if item else None}


@router.post('/user/tickets/{ticket_id}/handoff')
async def handoff(ticket_id: str, data: Reason, user: User = Depends(current_user), db: Session = Depends(get_db)):
    ticket = owned_ticket(db, user.id, ticket_id)
    db.refresh(ticket, with_for_update=True)
    if ticket.status != 'AI_SERVING':
        raise HTTPException(409, '当前工单状态不能申请转人工')
    ticket.status = 'WAITING_AGENT'
    ticket.handoff_reason = data.reason
    ticket.updated_at_ms = now_ms()
    event = TicketEvent(ticket_id=ticket.id, event_type='REQUEST_HANDOFF', from_status='AI_SERVING',
                        to_status=ticket.status, actor_type='USER', actor_id=user.id,
                        note=data.reason, created_at_ms=ticket.updated_at_ms)
    db.add(event)
    db.commit()
    await connections.publish_agents({'type': 'ticket_event', 'data': {'ticketId': ticket.id, 'eventId': event.id,
        'eventType': event.event_type, 'fromStatus': 'AI_SERVING', 'toStatus': ticket.status,
        'actorType': 'USER', 'ts': event.created_at_ms}})
    return ticket_view(ticket)


@router.post('/user/tickets/{ticket_id}/confirm')
async def confirm(ticket_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    ticket = owned_ticket(db, user.id, ticket_id)
    db.refresh(ticket, with_for_update=True)
    if ticket.status != 'WAITING_CONFIRM':
        raise HTTPException(409, '当前工单不需要确认')
    timestamp = now_ms()
    ticket.status, ticket.updated_at_ms = 'RESOLVED', timestamp
    event = TicketEvent(ticket_id=ticket.id, event_type='CONFIRM', from_status='WAITING_CONFIRM',
                        to_status='RESOLVED', actor_type='USER', actor_id=user.id, created_at_ms=timestamp)
    db.add(event)
    invite_csat(db, ticket.session_id, timestamp)
    db.commit()
    await connections.publish_agents({'type': 'ticket_event', 'data': {'ticketId': ticket.id, 'eventId': event.id,
        'eventType': event.event_type, 'fromStatus': 'WAITING_CONFIRM', 'toStatus': 'RESOLVED',
        'actorType': 'USER', 'ts': timestamp}})
    return ticket_view(ticket)


@router.post('/user/tickets/{ticket_id}/reject')
async def reject(ticket_id: str, data: Reason | None = None, user: User = Depends(current_user),
                 db: Session = Depends(get_db)):
    ticket = owned_ticket(db, user.id, ticket_id)
    db.refresh(ticket, with_for_update=True)
    if ticket.status != 'WAITING_CONFIRM':
        raise HTTPException(409, '当前工单不需要反馈未解决')
    timestamp = now_ms()
    reason = data.reason if data else None
    from_status = ticket.status
    ticket.status, ticket.resolve_note, ticket.updated_at_ms = 'PROCESSING', reason, timestamp
    event = TicketEvent(ticket_id=ticket.id, event_type='REJECT', from_status=from_status,
                        to_status='PROCESSING', actor_type='USER', note=reason, created_at_ms=timestamp)
    db.add(event)
    db.commit()
    await publish_ticket_event(ticket, event)
    return ticket_view(ticket)


@router.post('/user/tickets/{ticket_id}/reopen')
async def reopen(ticket_id: str, data: Reason | None = None, user: User = Depends(current_user),
                 db: Session = Depends(get_db)):
    ticket = owned_ticket(db, user.id, ticket_id)
    # Serialize with create_session on the user row before checking the active-session constraint.
    db.scalar(select(User).where(User.id == user.id).with_for_update())
    active = db.scalar(select(Ticket).where(Ticket.user_id == user.id, Ticket.status.in_(ACTIVE))
                       .with_for_update().execution_options(populate_existing=True))
    if active:
        # Concurrent repeats of the same reopen are idempotent and must not append another event.
        if active.id == ticket.id:
            return ticket_view(active)
        return JSONResponse(status_code=409, content={
            'code': 'TICKET-ACTIVE-SESSION-EXISTS',
            'message': '存在进行中的会话，请先结束后再重开',
            'sessionId': active.session_id,
            'ticketId': active.id,
            'status': active.status,
        })
    db.refresh(ticket, with_for_update=True)
    if ticket.status not in ('RESOLVED', 'CLOSED'):
        raise HTTPException(409, '当前工单状态不能重新打开')
    timestamp = now_ms()
    reason = data.reason if data else None
    from_status = ticket.status
    ticket.status = 'AI_SERVING'
    ticket.assignee = None
    ticket.handoff_reason = reason
    ticket.reopen_count += 1
    ticket.updated_at_ms = timestamp
    event = TicketEvent(ticket_id=ticket.id, event_type='REOPEN', from_status=from_status,
                        to_status='AI_SERVING', actor_type='USER', note=reason, created_at_ms=timestamp)
    db.add(event)
    db.commit()
    await publish_ticket_event(ticket, event)
    return ticket_view(ticket)


@router.post('/user/tickets/{ticket_id}/close')
async def close(ticket_id: str, data: CloseRequest | None = None, user: User = Depends(current_user),
                db: Session = Depends(get_db)):
    ticket = owned_ticket(db, user.id, ticket_id)
    db.refresh(ticket, with_for_update=True)
    force = bool(data and data.force)
    reason = data.reason if data else None
    from_status = ticket.status
    if force:
        if from_status == 'CLOSED':
            raise HTTPException(409, '工单已经关闭')
        event_type = 'FORCE_CLOSE'
        note = reason if reason and reason.strip() else 'user force close'
    else:
        if from_status not in ('AI_SERVING', 'RESOLVED', 'WAITING_CONFIRM'):
            raise HTTPException(409, '当前工单状态不能直接关闭')
        event_type = 'CLOSE'
        note = reason
    timestamp = now_ms()
    ticket.status, ticket.resolve_note, ticket.updated_at_ms = 'CLOSED', note, timestamp
    event = TicketEvent(ticket_id=ticket.id, event_type=event_type, from_status=from_status,
                        to_status='CLOSED', actor_type='USER', note=note, created_at_ms=timestamp)
    db.add(event)
    invite_csat(db, ticket.session_id, timestamp)
    db.commit()
    await publish_ticket_event(ticket, event)
    return ticket_view(ticket)


@router.get('/csat/{session_id}')
def csat_status(session_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    owned_session(db, user.id, session_id)
    survey = db.get(CsatSurvey, session_id)
    if survey is None:
        raise HTTPException(404, '满意度调查不存在')
    return csat_view(survey)


@router.post('/csat/{session_id}')
def submit_csat(session_id: str, score: int = Query(...), comment: str | None = Query(default=None),
                user: User = Depends(current_user), db: Session = Depends(get_db)):
    owned_session(db, user.id, session_id)
    if score < 1 or score > 5:
        raise HTTPException(400, '评分必须为 1-5')
    timestamp = now_ms()
    survey = db.get(CsatSurvey, session_id)
    if survey is None:
        survey = CsatSurvey(session_id=session_id, scope_id='default', score=score, comment=comment,
                            invited_at_ms=timestamp, submitted_at_ms=timestamp)
        db.add(survey)
    else:
        survey.score, survey.comment, survey.submitted_at_ms = score, comment, timestamp
    db.commit()
    return csat_view(survey)


@router.post('/feedback')
def submit_feedback(data: FeedbackInput, user: User = Depends(current_user), db: Session = Depends(get_db)):
    session_id, message_id = data.sessionId.strip(), data.messageId.strip()
    if not session_id or not message_id:
        raise HTTPException(400, 'sessionId 和 messageId 不能为空')
    if data.type not in ('UP', 'DOWN'):
        raise HTTPException(400, '反馈类型只能为 UP 或 DOWN')
    # 先确认会话属于当前用户，再确认消息属于该会话；统一 404，避免伪造 messageId 污染他人反馈。
    owned_session(db, user.id, session_id)
    message = db.scalar(select(Message).where(Message.message_id == message_id, Message.session_id == session_id))
    if message is None:
        raise HTTPException(404, '消息不存在')
    timestamp = now_ms()
    feedback = db.get(MessageFeedback, message_id)
    if feedback is None:
        feedback = MessageFeedback(message_id=message_id, session_id=session_id, type=data.type,
                                   comment=data.comment, created_at_ms=timestamp)
        db.add(feedback)
    else:
        feedback.session_id = session_id
        feedback.type = data.type
        feedback.comment = data.comment
        feedback.created_at_ms = timestamp
    try:
        db.commit()
    except IntegrityError:
        # 同一 messageId 的并发首提：回滚后覆盖已落库记录，保持按最新一次提交的 upsert 语义。
        db.rollback()
        feedback = db.get(MessageFeedback, message_id)
        feedback.session_id = session_id
        feedback.type = data.type
        feedback.comment = data.comment
        feedback.created_at_ms = timestamp
        db.commit()
    return feedback_view(feedback)


@router.get('/feedback')
def session_feedback(sessionId: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    owned_session(db, user.id, sessionId)
    items = db.scalars(select(MessageFeedback).where(MessageFeedback.session_id == sessionId)
                       .order_by(MessageFeedback.created_at_ms, MessageFeedback.message_id)).all()
    return [feedback_view(item) for item in items]


@router.get('/feedback/{message_id}')
def feedback_detail(message_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    feedback = db.get(MessageFeedback, message_id)
    # 非本人反馈与不存在的反馈统一 404，不泄露他人会话是否存在。
    if feedback is None or db.scalar(select(Ticket.id).where(Ticket.session_id == feedback.session_id,
                                                             Ticket.user_id == user.id)) is None:
        raise HTTPException(404, '反馈不存在')
    return feedback_view(feedback)


@router.get('/user/quota')
def quota(user: User = Depends(current_user)):
    # 主体配额未启用或用户没有生效等级时返回与 Java SubjectQuotaUsage.unlimited() 一致的空快照。
    return subject_quota.usage(subject_quota.QuotaSubject.user(user.id)).view()

@router.get('/user/orders')
def orders(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return [order_view(o) for o in db.scalars(select(Order).where(Order.user_id == user.id)).all()]


@router.get('/user/orders/{order_id}')
def order_detail(order_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    order = db.scalar(select(Order).where(Order.id == order_id, Order.user_id == user.id))
    if not order:
        raise HTTPException(404, '订单不存在')
    return order_view(order)


def consent_view(consent: MemoryConsent | None) -> dict:
    return {'granted': consent.granted if consent else False, 'consentVersion': consent.version if consent else None,
            'grantedAtMs': consent.granted_at_ms if consent else None,
            'withdrawnAtMs': consent.withdrawn_at_ms if consent else None,
            'updatedAtMs': consent.updated_at_ms if consent else 0}


@router.get('/user/privacy/memory-consent')
def get_consent(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return consent_view(db.get(MemoryConsent, user.id))


@router.put('/user/privacy/memory-consent')
def update_consent(data: ConsentInput, user: User = Depends(current_user), db: Session = Depends(get_db)):
    db.scalar(select(User).where(User.id == user.id).with_for_update())
    record = db.scalar(select(MemoryConsent).where(MemoryConsent.user_id == user.id).with_for_update())
    timestamp = now_ms()
    if not record:
        record = MemoryConsent(user_id=user.id, granted=False, updated_at_ms=timestamp)
        db.add(record)
    record.granted, record.version, record.updated_at_ms = data.granted, data.consentVersion, timestamp
    if data.granted:
        record.granted_at_ms = timestamp
    else:
        record.withdrawn_at_ms = timestamp
        memory_store.clear(db, user.id)
    db.commit()
    return consent_view(record)


@router.get('/user/privacy/memory')
def list_memories(limit: int = Query(default=50, ge=1, le=200), user: User = Depends(current_user), db: Session = Depends(get_db)):
    consent = db.get(MemoryConsent, user.id)
    items = memory_store.list(db, user.id, limit) if consent and consent.granted else []
    return {'memories': [m.content for m in items], 'facts': [], 'profile': '', 'count': len(items)}


@router.post('/user/privacy/memory')
def add_memory(data: AddMemoryInput, user: User = Depends(current_user), db: Session = Depends(get_db)):
    # Lock the same user row as consent withdrawal so a concurrent write cannot resurrect erased memory.
    db.scalar(select(User).where(User.id == user.id).with_for_update())
    record = db.scalar(select(MemoryConsent).where(MemoryConsent.user_id == user.id).with_for_update())
    if not record or not record.granted:
        raise HTTPException(403, '请先开启长期记忆授权')
    content = data.content.strip()
    if not content:
        raise HTTPException(400, '记忆内容不能为空')
    item = memory_store.add(db, user.id, content, now_ms())
    db.commit()
    return {'content': item.content, 'createdAtMs': item.created_at_ms}


@router.get('/user/privacy/memory/export')
def export_memories(limit: int = Query(default=200, ge=1, le=200), user: User = Depends(current_user), db: Session = Depends(get_db)):
    items = memory_store.list(db, user.id, limit)
    return {'consent': consent_view(db.get(MemoryConsent, user.id)), 'memories': [m.content for m in items], 'facts': []}


@router.post('/user/privacy/memory/forget')
def forget_memory(data: ForgetInput, user: User = Depends(current_user), db: Session = Depends(get_db)):
    deleted = memory_store.forget(db, user.id, data.content)
    db.commit()
    return {'deleted': deleted > 0}


@router.delete('/user/privacy/memory')
def delete_memories(user: User = Depends(current_user), db: Session = Depends(get_db)):
    db.scalar(select(User).where(User.id == user.id).with_for_update())
    memory_store.clear(db, user.id)
    record = db.scalar(select(MemoryConsent).where(MemoryConsent.user_id == user.id).with_for_update())
    if record:
        record.granted = False
        record.withdrawn_at_ms = now_ms()
        record.updated_at_ms = record.withdrawn_at_ms
    db.commit()
    return {'deleted': True}
