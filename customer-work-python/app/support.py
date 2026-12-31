"""Local single-operator development workbench, not a replacement for full admin RBAC."""
from secrets import compare_digest

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import connections
from .config import settings
from .customer import new_id, now_ms
from .db import get_db
from .models import AfterSalesRequest, ApprovalRequest, Message, Order, Ticket, TicketEvent
from .presentation import event_view, message_view, ticket_view

router = APIRouter(prefix='/api/support')


def require_support(x_support_token: str = Header(default='')):
    if len(settings.support_token) < 32 or not compare_digest(x_support_token, settings.support_token):
        raise HTTPException(401, '坐席凭证无效')


class Reply(BaseModel):
    content: str = Field(min_length=1, max_length=10000)
    clientMsgId: str | None = Field(default=None, min_length=1, max_length=80)


class ApprovalDecision(BaseModel):
    note: str = Field(default='', max_length=2000)


def approval_view(item: ApprovalRequest) -> dict:
    return {'id': item.id, 'sessionId': item.session_id, 'orderId': item.order_id,
            'amount': item.amount, 'reason': item.reason, 'status': item.status,
            'operator': item.operator, 'decisionNote': item.decision_note,
            'createdAtMs': item.created_at_ms, 'decidedAtMs': item.decided_at_ms,
            'executionStatus': item.execution_status, 'executionFailureReason': item.execution_failure_reason,
            'executionAttempts': item.execution_attempts}


@router.get('/refund-approvals', dependencies=[Depends(require_support)])
def list_refund_approvals(status: str = 'PENDING', db: Session = Depends(get_db)):
    status = status.strip().upper()
    if status not in {'PENDING', 'APPROVED', 'DENIED'}:
        raise HTTPException(400, '无效的审批状态')
    items = db.scalars(select(ApprovalRequest).where(ApprovalRequest.type == 'REFUND',
                       ApprovalRequest.status == status).order_by(
                       ApprovalRequest.created_at_ms.desc(), ApprovalRequest.id.desc()).limit(100)).all()
    return [approval_view(item) for item in items]


@router.post('/refund-approvals/{approval_id}/{decision}', dependencies=[Depends(require_support)])
def decide_refund(approval_id: str, decision: str, data: ApprovalDecision, db: Session = Depends(get_db)):
    return decide_refund_for(approval_id, decision, data, 'local-support', db)


def decide_refund_for(approval_id: str, decision: str, data: ApprovalDecision, operator: str, db: Session):
    if decision not in {'approve', 'deny'}:
        raise HTTPException(404, '操作不存在')
    item = db.get(ApprovalRequest, approval_id)
    if item is None or item.type != 'REFUND':
        raise HTTPException(404, '审批单不存在')
    note = data.note.strip()
    if decision == 'deny' and not note:
        raise HTTPException(400, '请填写拒绝原因')
    if decision == 'approve':
        # 匿名表单不能证明订单归属：审批前必须核对订单属于该会话用户。
        owner_order = db.scalar(select(Order.id).join(Ticket, Ticket.user_id == Order.user_id)
                                .where(Ticket.session_id == item.session_id, Order.id == item.order_id))
        if owner_order is None:
            raise HTTPException(409, '订单不存在或不属于该会话用户，无法放行')
    linked = None
    if item.refund_no is not None:
        linked = db.scalar(select(AfterSalesRequest).where(AfterSalesRequest.refund_no == item.refund_no).with_for_update())
        if not linked or linked.type != 'REFUND' or linked.order_id != item.order_id:
            raise HTTPException(409, '关联售后申请不存在或订单不一致')
        if linked.status != 'PENDING':
            raise HTTPException(409, '关联售后申请状态已变化')
    timestamp = now_ms()
    execution = ({'execution_status': 'EXECUTE_FAILED', 'execution_attempts': 1,
                  'execution_failure_reason': '未配置退款执行器'} if decision == 'approve' else {})
    result = db.execute(update(ApprovalRequest).where(ApprovalRequest.id == approval_id,
                        ApprovalRequest.type == 'REFUND', ApprovalRequest.status == 'PENDING')
                        .values(status='APPROVED' if decision == 'approve' else 'DENIED',
                                operator=operator, decision_note=note or None, decided_at_ms=timestamp, **execution),
                        execution_options={'synchronize_session': False})
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(409, '审批单已处理')
    if linked:
        changed = db.execute(update(AfterSalesRequest).where(AfterSalesRequest.refund_no == linked.refund_no,
            AfterSalesRequest.status == 'PENDING').values(status='APPROVED' if decision == 'approve' else 'DENIED',
            operator=operator, handle_note=(note[:500] or None), handled_at_ms=timestamp),
            execution_options={'synchronize_session': False})
        if changed.rowcount != 1:
            db.rollback()
            raise HTTPException(409, '关联售后申请状态已变化')
    db.commit()
    db.refresh(item)
    return approval_view(item)


@router.get('/tickets', dependencies=[Depends(require_support)])
def list_tickets(db: Session = Depends(get_db)):
    items = db.scalars(select(Ticket).where(Ticket.status.in_(['WAITING_AGENT', 'PROCESSING', 'ON_HOLD', 'WAITING_CONFIRM'])).order_by(Ticket.updated_at_ms.desc(), Ticket.id.desc()).limit(100)).all()
    return [ticket_view(t) for t in items]


@router.get('/overview', dependencies=[Depends(require_support)])
def overview(db: Session = Depends(get_db)):
    counts = dict(db.execute(select(Ticket.status, func.count()).group_by(Ticket.status)).all())
    pending = db.scalar(select(func.count()).select_from(ApprovalRequest).where(
        ApprovalRequest.type == 'REFUND', ApprovalRequest.status == 'PENDING'))
    failed = db.scalar(select(func.count()).select_from(ApprovalRequest).where(
        ApprovalRequest.type == 'REFUND', ApprovalRequest.status == 'APPROVED',
        ApprovalRequest.execution_status == 'EXECUTE_FAILED'))
    return {'waiting': counts.get('WAITING_AGENT', 0), 'processing': counts.get('PROCESSING', 0),
            'onHold': counts.get('ON_HOLD', 0), 'waitingConfirm': counts.get('WAITING_CONFIRM', 0),
            'pendingRefunds': pending, 'failedRefunds': failed}


@router.get('/tickets/{ticket_id}', dependencies=[Depends(require_support)])
def ticket_detail(ticket_id: str, db: Session = Depends(get_db)):
    ticket = db.get(Ticket, ticket_id)
    if not ticket:
        raise HTTPException(404, '工单不存在')
    events = db.scalars(select(TicketEvent).where(TicketEvent.ticket_id == ticket_id)
                        .order_by(TicketEvent.id)).all()
    return {'ticket': ticket_view(ticket), 'events': [event_view(event) for event in events]}


@router.get('/tickets/{ticket_id}/messages', dependencies=[Depends(require_support)])
def messages(ticket_id: str, before_id: int | None = Query(default=None, alias='beforeId', gt=0),
             limit: int = Query(default=50, ge=1, le=200), db: Session = Depends(get_db)):
    ticket = db.get(Ticket, ticket_id)
    if not ticket:
        raise HTTPException(404, '工单不存在')
    query = select(Message).where(Message.ticket_id == ticket_id)
    if before_id is not None:
        query = query.where(Message.id < before_id)
    items = db.scalars(query.order_by(Message.id.desc()).limit(limit)).all()
    return [message_view(m) for m in reversed(items)]


@router.post('/tickets/{ticket_id}/hold', dependencies=[Depends(require_support)])
@router.post('/tickets/{ticket_id}/resume', dependencies=[Depends(require_support)])
@router.post('/tickets/{ticket_id}/transfer', dependencies=[Depends(require_support)])
async def transition(ticket_id: str, request: Request, db: Session = Depends(get_db)):
    action = request.url.path.rsplit('/', 1)[-1]
    return await transition_for(ticket_id, action, 'local-support', db)


async def transition_for(ticket_id: str, action: str, operator: str, db: Session):
    transitions = {'hold': ('PROCESSING', 'ON_HOLD', 'HOLD'),
                   'resume': ('ON_HOLD', 'PROCESSING', 'RESUME'),
                   'transfer': (None, 'WAITING_AGENT', 'TRANSFER')}
    if action not in transitions:
        raise HTTPException(404, '操作不存在')
    source, target, event_type = transitions[action]
    # 锁住工单，确保状态与事件作为一个事务提交；单坐席开发凭证只能处理本坐席的工单。
    ticket = db.scalar(select(Ticket).where(Ticket.id == ticket_id).with_for_update())
    valid_states = (source,) if source else ('PROCESSING', 'ON_HOLD')
    if not ticket:
        raise HTTPException(404, '工单不存在')
    if ticket.status not in valid_states or ticket.assignee != operator:
        raise HTTPException(409, '当前工单状态不允许此操作')
    previous, timestamp = ticket.status, now_ms()
    ticket.status, ticket.updated_at_ms = target, timestamp
    if action == 'transfer':
        ticket.assignee = None
    event = TicketEvent(ticket_id=ticket.id, event_type=event_type, from_status=previous,
                        to_status=target, actor_type='AGENT', actor_id=operator, created_at_ms=timestamp)
    db.add(event)
    db.commit()
    await connections.publish_to_all(ticket.user_id, {'type': 'ticket_event', 'data': {'ticketId': ticket.id,
        'eventId': event.id, 'eventType': event_type, 'fromStatus': previous,
        'toStatus': target, 'actorType': 'AGENT', 'ts': timestamp}})
    return ticket_view(ticket)


@router.post('/tickets/{ticket_id}/claim', dependencies=[Depends(require_support)])
async def claim(ticket_id: str, db: Session = Depends(get_db)):
    return await claim_for(ticket_id, 'local-support', db)


async def claim_for(ticket_id: str, operator: str, db: Session):
    timestamp = now_ms()
    result = db.execute(update(Ticket).where(Ticket.id == ticket_id, Ticket.status == 'WAITING_AGENT')
                        .values(status='PROCESSING', assignee=operator, updated_at_ms=timestamp))
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(409, '工单不存在或已被接单')
    event = TicketEvent(ticket_id=ticket_id, event_type='CLAIM', from_status='WAITING_AGENT', to_status='PROCESSING', actor_type='AGENT', actor_id=operator, created_at_ms=timestamp)
    db.add(event)
    db.commit()
    ticket = db.get(Ticket, ticket_id)
    await connections.publish_to_all(ticket.user_id, {'type': 'ticket_event', 'data': {'ticketId': ticket.id,
        'eventId': event.id, 'eventType': event.event_type, 'fromStatus': 'WAITING_AGENT',
        'toStatus': 'PROCESSING', 'actorType': 'AGENT', 'ts': timestamp}})
    return ticket_view(ticket)


@router.post('/tickets/{ticket_id}/reply', dependencies=[Depends(require_support)])
async def reply(ticket_id: str, data: Reply, db: Session = Depends(get_db)):
    return await reply_for(ticket_id, data, 'local-support', db)


async def reply_for(ticket_id: str, data: Reply, operator: str, db: Session):
    ticket = db.scalar(select(Ticket).where(Ticket.id == ticket_id).with_for_update())
    if not ticket:
        raise HTTPException(404, '工单不存在')
    content = data.content.strip()
    if not content:
        raise HTTPException(400, '回复不能为空')
    if data.clientMsgId and not data.clientMsgId.strip():
        raise HTTPException(400, '消息标识不能为空')
    if data.clientMsgId:
        saved = db.scalar(select(Message).where(Message.session_id == ticket.session_id,
                                                Message.client_msg_id == data.clientMsgId))
        if saved:
            if saved.sender_type != 'AGENT' or saved.sender_id != operator or saved.content != content:
                raise HTTPException(409, '消息标识已用于不同的消息')
            return message_view(saved)
    if ticket.assignee != operator:
        raise HTTPException(403, '工单由其他坐席处理')
    if ticket.status not in ('PROCESSING', 'ON_HOLD'):
        raise HTTPException(409, '请先接单再回复')
    message = Message(message_id=new_id('MSG'), session_id=ticket.session_id, ticket_id=ticket.id,
                      sender_type='AGENT', sender_id=operator, content=content,
                      client_msg_id=data.clientMsgId, created_at_ms=now_ms())
    db.add(message)
    ticket.updated_at_ms = message.created_at_ms
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        if not data.clientMsgId:
            raise
        saved = db.scalar(select(Message).where(Message.session_id == ticket.session_id,
                                                Message.client_msg_id == data.clientMsgId))
        if saved and saved.sender_type == 'AGENT' and saved.sender_id == operator and saved.content == content:
            return message_view(saved)
        raise HTTPException(409, '消息标识已用于不同的消息') from None
    output = message_view(message)
    await connections.publish_to_all(ticket.user_id, {'type': 'chat', 'data': {'id': output['id'], 'messageId': output['messageId'],
        'sessionId': output['sessionId'], 'ticketId': output['ticketId'], 'senderType': 'AGENT',
        'senderId': operator, 'content': output['content'], 'ts': output['createdAtMs']}})
    return output


@router.get('/tickets/{ticket_id}/receipts/{client_id}', dependencies=[Depends(require_support)])
def reply_receipt(ticket_id: str, client_id: str, db: Session = Depends(get_db)):
    return reply_receipt_for(ticket_id, client_id, 'local-support', db)


def reply_receipt_for(ticket_id: str, client_id: str, operator: str, db: Session):
    ticket = db.get(Ticket, ticket_id)
    if not ticket:
        raise HTTPException(404, '工单不存在')
    message = db.scalar(select(Message).where(Message.ticket_id == ticket_id, Message.client_msg_id == client_id,
                                              Message.sender_type == 'AGENT', Message.sender_id == operator))
    return {'clientMsgId': client_id, 'message': message_view(message) if message else None}


@router.post('/tickets/{ticket_id}/resolve', dependencies=[Depends(require_support)])
async def resolve(ticket_id: str, db: Session = Depends(get_db)):
    return await resolve_for(ticket_id, 'local-support', None, db)


async def resolve_for(ticket_id: str, operator: str, note: str | None, db: Session):
    ticket = db.scalar(select(Ticket).where(Ticket.id == ticket_id).with_for_update())
    if not ticket or ticket.status != 'PROCESSING' or ticket.assignee != operator:
        raise HTTPException(409, '只有处理中工单可以提交完成')
    ticket.status = 'WAITING_CONFIRM'
    ticket.resolve_note = note
    ticket.updated_at_ms = now_ms()
    event = TicketEvent(ticket_id=ticket.id, event_type='MARK_RESOLVED', from_status='PROCESSING',
                        to_status='WAITING_CONFIRM', actor_type='AGENT', actor_id=operator,
                        note=note, created_at_ms=ticket.updated_at_ms)
    db.add(event)
    db.commit()
    await connections.publish_to_all(ticket.user_id, {'type': 'ticket_event', 'data': {'ticketId': ticket.id,
        'eventId': event.id, 'eventType': event.event_type, 'fromStatus': 'PROCESSING',
        'toStatus': 'WAITING_CONFIRM', 'actorType': 'AGENT', 'ts': event.created_at_ms}})
    return ticket_view(ticket)
