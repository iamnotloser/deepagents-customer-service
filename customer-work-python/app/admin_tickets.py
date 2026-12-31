"""Original admin ticket HTTP contract, backed by Python ticket data."""
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import connections, support, ticket_assist
from .admin import current_admin, result
from .admin_security import has_permission, issue_agent_ws_token
from .config import settings
from .customer import now_ms
from .db import get_db
from .models import AdminAccount, Ticket, TicketEvent
from .presentation import ticket_view

router = APIRouter(prefix='/api/ticket')
STATUSES = {'AI_SERVING', 'WAITING_AGENT', 'PROCESSING', 'ON_HOLD', 'WAITING_CONFIRM', 'RESOLVED', 'CLOSED'}
PRIORITIES = {'LOW', 'NORMAL', 'HIGH', 'URGENT'}
CATEGORIES = {'CONSULT', 'ORDER', 'AFTER_SALE', 'COMPLAINT', 'OTHER'}


def require(permission: str):
    def check(account: AdminAccount = Depends(current_admin)) -> AdminAccount:
        if not has_permission(account, permission):
            raise HTTPException(403, '没有工单操作权限')
        return account
    return check


def admin_ticket_view(ticket: Ticket) -> dict:
    return {**ticket_view(ticket), 'handoffAtMs': None, 'claimedAtMs': None,
            'resolvedAtMs': None, 'closedAtMs': None}


def admin_event_view(event: TicketEvent) -> dict:
    return {'id': event.id, 'ticketId': event.ticket_id, 'eventType': event.event_type,
            'fromStatus': event.from_status, 'toStatus': event.to_status, 'actorType': event.actor_type,
            'actorId': event.actor_id, 'note': event.note, 'createdAtMs': event.created_at_ms}


class AgentReply(BaseModel):
    content: str = Field(min_length=1, max_length=10000)
    clientMsgId: str = Field(min_length=1, max_length=80)


class Note(BaseModel):
    note: str = Field(min_length=1, max_length=1000)


class Transfer(BaseModel):
    toAgent: str = Field(default='', max_length=40)


class Hold(BaseModel):
    reason: str = Field(default='', max_length=1000)


class Priority(BaseModel):
    priority: str


class Category(BaseModel):
    category: str


class Close(BaseModel):
    reason: str = Field(min_length=1, max_length=1000)


@router.get('/page')
def page(status: str = '', category: str = '', priority: str = '', assignee: str = '',
         page_num: int = Query(default=1, ge=1, alias='pageNum'),
         page_size: int = Query(default=20, ge=1, le=100, alias='pageSize'),
         _account: AdminAccount = Depends(require('user-ticket:view')), db: Session = Depends(get_db)):
    for value, allowed in ((status, STATUSES), (category, CATEGORIES), (priority, PRIORITIES)):
        if value and value not in allowed:
            raise HTTPException(400, '无效的工单筛选条件')
    conditions = [column == value for column, value in ((Ticket.status, status), (Ticket.category, category),
                  (Ticket.priority, priority), (Ticket.assignee, assignee)) if value]
    total = db.scalar(select(func.count()).select_from(Ticket).where(*conditions))
    rows = db.scalars(select(Ticket).where(*conditions).order_by(Ticket.updated_at_ms.desc(), Ticket.id.desc())
                      .offset((page_num - 1) * page_size).limit(page_size)).all()
    return result({'total': total, 'items': [admin_ticket_view(row) for row in rows]})


@router.get('/ws-credential')
def ws_credential(account: AdminAccount = Depends(require('user-ticket:view'))):
    token, expires = issue_agent_ws_token(account)
    return result({'token': token, 'wsUrl': settings.agent_ws_url, 'expiresAtMs': expires,
                   'agentId': account.id, 'tenantId': 'default'})


@router.get('/{ticket_id}')
def detail(ticket_id: str, _account: AdminAccount = Depends(require('user-ticket:view')),
           db: Session = Depends(get_db)):
    ticket = db.get(Ticket, ticket_id)
    if not ticket:
        raise HTTPException(404, '工单不存在')
    events = db.scalars(select(TicketEvent).where(TicketEvent.ticket_id == ticket_id).order_by(TicketEvent.id)).all()
    return result({'ticket': admin_ticket_view(ticket), 'events': [admin_event_view(event) for event in events]})


@router.get('/{ticket_id}/messages')
def messages(ticket_id: str, before_id: int | None = Query(default=None, gt=0, alias='beforeId'),
             limit: int = Query(default=50, ge=1, le=200),
             _account: AdminAccount = Depends(require('user-ticket:view')), db: Session = Depends(get_db)):
    return result(support.messages(ticket_id, before_id, limit, db))


@router.get('/{ticket_id}/assist')
def assist(ticket_id: str, _account: AdminAccount = Depends(require('user-ticket:view')),
           db: Session = Depends(get_db)):
    ticket = db.get(Ticket, ticket_id)
    if not ticket:
        raise HTTPException(404, '工单不存在')
    return result(ticket_assist.read_assist(db, ticket))


@router.get('/{ticket_id}/execution')
def execution(ticket_id: str, _account: AdminAccount = Depends(require('user-ticket:view')),
              db: Session = Depends(get_db)):
    if not db.get(Ticket, ticket_id):
        raise HTTPException(404, '工单不存在')
    # This Python build does not yet persist agent execution traces or dialog stages.
    return result({'ticketId': ticket_id, 'dialogStage': None, 'recorded': False, 'complete': False, 'steps': []})


@router.get('/{ticket_id}/receipts/{client_id}')
def receipt(ticket_id: str, client_id: str, account: AdminAccount = Depends(require('user-ticket:view')),
            db: Session = Depends(get_db)):
    return result(support.reply_receipt_for(ticket_id, client_id, account.id, db))


@router.post('/{ticket_id}/claim')
async def claim(ticket_id: str, account: AdminAccount = Depends(require('user-ticket:claim')),
                db: Session = Depends(get_db)):
    await support.claim_for(ticket_id, account.id, db)
    return result(None)


@router.post('/{ticket_id}/reply')
async def reply(ticket_id: str, data: AgentReply, account: AdminAccount = Depends(require('user-ticket:reply')),
                db: Session = Depends(get_db)):
    return result(await support.reply_for(ticket_id, support.Reply(**data.model_dump()), account.id, db))


@router.post('/{ticket_id}/hold')
async def hold(ticket_id: str, _data: Hold | None = None,
               account: AdminAccount = Depends(require('user-ticket:edit')), db: Session = Depends(get_db)):
    await support.transition_for(ticket_id, 'hold', account.id, db)
    return result(None)


@router.post('/{ticket_id}/resume')
async def resume(ticket_id: str, account: AdminAccount = Depends(require('user-ticket:edit')),
                 db: Session = Depends(get_db)):
    await support.transition_for(ticket_id, 'resume', account.id, db)
    return result(None)


@router.post('/{ticket_id}/resolve')
async def resolve(ticket_id: str, data: Note, account: AdminAccount = Depends(require('user-ticket:resolve')),
                  db: Session = Depends(get_db)):
    if not data.note.strip():
        raise HTTPException(400, '处理说明不能为空')
    await support.resolve_for(ticket_id, account.id, data.note.strip(), db)
    return result(None)


@router.post('/{ticket_id}/transfer')
async def transfer(ticket_id: str, data: Transfer | None = None,
                   account: AdminAccount = Depends(require('user-ticket:transfer')), db: Session = Depends(get_db)):
    target_id = data.toAgent.strip() if data else ''
    if not target_id:
        await support.transition_for(ticket_id, 'transfer', account.id, db)
        return result(None)
    target = db.get(AdminAccount, target_id)
    if not target or not target.enabled or not has_permission(target, 'user-ticket:claim'):
        raise HTTPException(400, '目标坐席不可用')
    ticket = db.scalar(select(Ticket).where(Ticket.id == ticket_id).with_for_update())
    if not ticket:
        raise HTTPException(404, '工单不存在')
    if ticket.status != 'PROCESSING' or ticket.assignee != account.id:
        raise HTTPException(409, '当前工单不能转派')
    ticket.assignee, ticket.updated_at_ms = target_id, now_ms()
    event = TicketEvent(ticket_id=ticket_id, event_type='TRANSFER', from_status='PROCESSING',
                        to_status='PROCESSING', actor_type='AGENT', actor_id=account.id,
                        note=f'转派至 {target_id}', created_at_ms=ticket.updated_at_ms)
    db.add(event)
    db.commit()
    await connections.publish_to_all(ticket.user_id, {'type': 'ticket_event', 'data': {'ticketId': ticket_id,
        'eventId': event.id, 'eventType': 'TRANSFER', 'fromStatus': 'PROCESSING', 'toStatus': 'PROCESSING',
        'actorType': 'AGENT', 'ts': event.created_at_ms}})
    return result(None)


async def _change_ticket(ticket_id: str, account: AdminAccount, db: Session,
                         field: str, value: str, event_type: str):
    ticket = db.scalar(select(Ticket).where(Ticket.id == ticket_id).with_for_update())
    if not ticket:
        raise HTTPException(404, '工单不存在')
    if ticket.status == 'CLOSED':
        raise HTTPException(409, '已关闭工单不可修改')
    before = getattr(ticket, field)
    setattr(ticket, field, value)
    ticket.updated_at_ms = now_ms()
    event = TicketEvent(ticket_id=ticket.id, event_type=event_type, from_status=ticket.status,
                        to_status=ticket.status, actor_type='AGENT', actor_id=account.id,
                        note=f'{before} → {value}', created_at_ms=ticket.updated_at_ms)
    db.add(event)
    db.commit()
    await connections.publish_to_all(ticket.user_id, {'type': 'ticket_event', 'data': {'ticketId': ticket.id,
        'eventId': event.id, 'eventType': event_type, 'fromStatus': ticket.status, 'toStatus': ticket.status,
        'actorType': 'AGENT', 'ts': event.created_at_ms}})


@router.put('/{ticket_id}/priority')
async def priority(ticket_id: str, data: Priority, account: AdminAccount = Depends(require('user-ticket:edit')),
                   db: Session = Depends(get_db)):
    if data.priority not in PRIORITIES:
        raise HTTPException(400, '优先级无效')
    await _change_ticket(ticket_id, account, db, 'priority', data.priority, 'PRIORITY_CHANGE')
    return result(None)


@router.put('/{ticket_id}/category')
async def category(ticket_id: str, data: Category, account: AdminAccount = Depends(require('user-ticket:edit')),
                   db: Session = Depends(get_db)):
    if data.category not in CATEGORIES:
        raise HTTPException(400, '工单分类无效')
    await _change_ticket(ticket_id, account, db, 'category', data.category, 'CATEGORY_CHANGE')
    return result(None)


@router.post('/{ticket_id}/close')
async def close(ticket_id: str, data: Close, account: AdminAccount = Depends(require('user-ticket:close')),
                db: Session = Depends(get_db)):
    reason = data.reason.strip()
    if not reason:
        raise HTTPException(400, '关闭原因不能为空')
    ticket = db.scalar(select(Ticket).where(Ticket.id == ticket_id).with_for_update())
    if not ticket:
        raise HTTPException(404, '工单不存在')
    if ticket.status not in ('AI_SERVING', 'RESOLVED', 'WAITING_CONFIRM'):
        raise HTTPException(409, '当前工单状态不能关闭')
    previous = ticket.status
    ticket.status, ticket.resolve_note, ticket.updated_at_ms = 'CLOSED', reason, now_ms()
    event = TicketEvent(ticket_id=ticket.id, event_type='CLOSE', from_status=previous, to_status='CLOSED',
                        actor_type='AGENT', actor_id=account.id, note=reason, created_at_ms=ticket.updated_at_ms)
    db.add(event)
    db.commit()
    await connections.publish_to_all(ticket.user_id, {'type': 'ticket_event', 'data': {'ticketId': ticket.id,
        'eventId': event.id, 'eventType': 'CLOSE', 'fromStatus': previous, 'toStatus': 'CLOSED',
        'actorType': 'AGENT', 'ts': event.created_at_ms}})
    return result(None)
