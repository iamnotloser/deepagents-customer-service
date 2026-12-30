"""Local single-operator development workbench, not a replacement for full admin RBAC."""
from secrets import compare_digest

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from . import connections
from .config import settings
from .customer import new_id, now_ms
from .db import get_db
from .models import Message, Ticket, TicketEvent
from .presentation import message_view, ticket_view

router = APIRouter(prefix='/api/support')


def require_support(x_support_token: str = Header(default='')):
    if len(settings.support_token) < 32 or not compare_digest(x_support_token, settings.support_token):
        raise HTTPException(401, '坐席凭证无效')


class Reply(BaseModel):
    content: str = Field(min_length=1, max_length=10000)


@router.get('/tickets', dependencies=[Depends(require_support)])
def list_tickets(db: Session = Depends(get_db)):
    items = db.scalars(select(Ticket).where(Ticket.status.in_(['WAITING_AGENT', 'PROCESSING', 'WAITING_CONFIRM'])).order_by(Ticket.updated_at_ms.desc()).limit(100)).all()
    return [ticket_view(t) for t in items]


@router.get('/tickets/{ticket_id}/messages', dependencies=[Depends(require_support)])
def messages(ticket_id: str, db: Session = Depends(get_db)):
    ticket = db.get(Ticket, ticket_id)
    if not ticket:
        raise HTTPException(404, '工单不存在')
    items = db.scalars(select(Message).where(Message.ticket_id == ticket_id).order_by(Message.id).limit(200)).all()
    return [message_view(m) for m in items]


@router.post('/tickets/{ticket_id}/claim', dependencies=[Depends(require_support)])
async def claim(ticket_id: str, db: Session = Depends(get_db)):
    timestamp = now_ms()
    result = db.execute(update(Ticket).where(Ticket.id == ticket_id, Ticket.status == 'WAITING_AGENT')
                        .values(status='PROCESSING', assignee='local-support', updated_at_ms=timestamp))
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(409, '工单不存在或已被接单')
    event = TicketEvent(ticket_id=ticket_id, event_type='CLAIM', from_status='WAITING_AGENT', to_status='PROCESSING', actor_type='AGENT', created_at_ms=timestamp)
    db.add(event)
    db.commit()
    ticket = db.get(Ticket, ticket_id)
    await connections.publish(ticket.user_id, {'type': 'ticket_event', 'data': {'ticketId': ticket.id,
        'eventId': event.id, 'eventType': event.event_type, 'fromStatus': 'WAITING_AGENT',
        'toStatus': 'PROCESSING', 'actorType': 'AGENT', 'ts': timestamp}})
    return ticket_view(ticket)


@router.post('/tickets/{ticket_id}/reply', dependencies=[Depends(require_support)])
async def reply(ticket_id: str, data: Reply, db: Session = Depends(get_db)):
    ticket = db.scalar(select(Ticket).where(Ticket.id == ticket_id).with_for_update())
    if not ticket or ticket.status != 'PROCESSING':
        raise HTTPException(409, '请先接单再回复')
    content = data.content.strip()
    if not content:
        raise HTTPException(400, '回复不能为空')
    message = Message(message_id=new_id('MSG'), session_id=ticket.session_id, ticket_id=ticket.id,
                      sender_type='AGENT', sender_id='local-support', content=content, created_at_ms=now_ms())
    db.add(message)
    ticket.updated_at_ms = message.created_at_ms
    db.commit()
    output = message_view(message)
    await connections.publish(ticket.user_id, {'type': 'chat', 'data': {'id': output['id'], 'messageId': output['messageId'],
        'sessionId': output['sessionId'], 'ticketId': output['ticketId'], 'senderType': 'AGENT',
        'senderId': 'local-support', 'content': output['content'], 'ts': output['createdAtMs']}})
    return output


@router.post('/tickets/{ticket_id}/resolve', dependencies=[Depends(require_support)])
async def resolve(ticket_id: str, db: Session = Depends(get_db)):
    ticket = db.scalar(select(Ticket).where(Ticket.id == ticket_id).with_for_update())
    if not ticket or ticket.status != 'PROCESSING':
        raise HTTPException(409, '只有处理中工单可以提交完成')
    ticket.status = 'WAITING_CONFIRM'
    ticket.updated_at_ms = now_ms()
    event = TicketEvent(ticket_id=ticket.id, event_type='MARK_RESOLVED', from_status='PROCESSING',
                        to_status='WAITING_CONFIRM', actor_type='AGENT', created_at_ms=ticket.updated_at_ms)
    db.add(event)
    db.commit()
    await connections.publish(ticket.user_id, {'type': 'ticket_event', 'data': {'ticketId': ticket.id,
        'eventId': event.id, 'eventType': event.event_type, 'fromStatus': 'PROCESSING',
        'toStatus': 'WAITING_CONFIRM', 'actorType': 'AGENT', 'ts': event.created_at_ms}})
    return ticket_view(ticket)
