import asyncio
import re

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from . import agent, connections, subject_quota
from .admin_security import agent_from_ws_token
from .customer import new_id, now_ms, submit_refund_form
from .db import SessionLocal
from .models import Message, SlotFillingProgress, Ticket, TicketEvent, User
from .answer_evidence import Answer
from .presentation import message_view
from .security import user_from_token
from .sensitive_words import BLOCKED_INPUT_MESSAGE, BLOCKED_OUTPUT, evaluate_text

router = APIRouter()
MAX_CHAT_BYTES = 65535


def valid_chat_key(value: object, max_chars: int) -> bool:
    if not isinstance(value, str) or not 1 <= len(value) <= max_chars:
        return False
    try:
        value.encode('utf-8')
        return True
    except UnicodeEncodeError:
        return False

def valid_chat_content(content: object) -> bool:
    if not isinstance(content, str) or len(content) > MAX_CHAT_BYTES or not content.strip():
        return False
    try:
        return len(content.encode('utf-8')) <= MAX_CHAT_BYTES
    except UnicodeEncodeError:
        return False

REFUND_REQUEST = re.compile(r'(我要|我想|申请|帮我|需要).{0,6}(退款|退钱)')
REFUND_INFORMATION = re.compile(r'(退款|退钱).{0,4}(进度|状态|到账|规则|政策|时间|多久)')


@router.websocket('/ws/agent')
async def agent_socket(ws: WebSocket):
    token = ws.query_params.get('token', '')
    with SessionLocal() as db:
        try:
            agent_from_ws_token(db, token)
        except HTTPException:
            await ws.close(code=1008)
            return
    await ws.accept()
    connections.agent_connections[ws] = token
    try:
        while True:
            frame = await ws.receive_json()
            with SessionLocal() as db:
                try:
                    agent_from_ws_token(db, token)
                except HTTPException:
                    await ws.close(code=1008)
                    return
            if isinstance(frame, dict) and frame.get('type') == 'ping':
                await ws.send_json({'type': 'pong', 'data': {}})
    except WebSocketDisconnect:
        return
    finally:
        connections.agent_connections.pop(ws, None)


@router.websocket('/ws/user')
async def user_socket(ws: WebSocket):
    token = ws.query_params.get('token', '')
    with SessionLocal() as db:
        try:
            user_id = user_from_token(db, token).id
        except HTTPException:
            await ws.close(code=1008)
            return
    await ws.accept()
    connections.connections[user_id].add(ws)
    try:
        while True:
            frame = await ws.receive_json()
            # Revalidate revocation and expiry for every frame, including heartbeats.
            with SessionLocal() as db:
                try:
                    user_from_token(db, token)
                except HTTPException:
                    await ws.close(code=1008)
                    return
            if not isinstance(frame, dict):
                await ws.send_json({'type': 'error', 'data': {'message': '消息格式不正确', 'acceptance': 'REJECTED'}})
                continue
            if frame.get('type') == 'ping':
                await ws.send_json({'type': 'pong', 'data': {}})
                continue
            if frame.get('type') != 'chat' or not isinstance(frame.get('data'), dict):
                continue
            data = frame['data']
            session_id, content, client_id = data.get('sessionId'), data.get('content'), data.get('clientMsgId')
            if not valid_chat_key(session_id, 40) or not valid_chat_content(content) or not valid_chat_key(client_id, 80):
                await ws.send_json({'type': 'error', 'data': {'message': '消息格式不正确',
                    'sessionId': session_id if valid_chat_key(session_id, 40) else None,
                    'clientMsgId': client_id if valid_chat_key(client_id, 80) else None, 'acceptance': 'REJECTED'}})
                continue
            with SessionLocal() as db:
                inbound_action, checked_content = evaluate_text(db, content, 'INBOUND', session_id, user_id)
            if inbound_action == 'BLOCK':
                await ws.send_json({'type': 'error', 'data': {'code': 'SENSITIVE_CONTENT',
                    'message': BLOCKED_INPUT_MESSAGE, 'sessionId': session_id, 'clientMsgId': client_id,
                    'acceptance': 'REJECTED'}})
                continue
            if checked_content is not None:
                content = checked_content
            with SessionLocal() as db:
                ticket = db.scalar(select(Ticket).where(Ticket.session_id == session_id, Ticket.user_id == user_id).with_for_update())
                if ticket is None or ticket.status not in ('AI_SERVING', 'WAITING_AGENT', 'PROCESSING', 'ON_HOLD'):
                    await ws.send_json({'type': 'error', 'data': {'message': '会话不可用或已转人工', 'sessionId': session_id, 'clientMsgId': client_id, 'acceptance': 'REJECTED'}})
                    continue
                saved = db.scalar(select(Message).where(Message.session_id == session_id, Message.client_msg_id == client_id))
                if saved and (saved.sender_type != 'USER' or saved.sender_id != user_id or saved.content != content):
                    await ws.send_json({'type': 'error', 'data': {'message': '消息标识已用于不同内容', 'sessionId': session_id, 'clientMsgId': client_id, 'acceptance': 'REJECTED'}})
                    continue
                duplicate = saved is not None
                handoff_event = None
                refund_bot = None
                quota_subject = subject_quota.QuotaSubject.user(user_id)
                if not saved:
                    quota_decision = subject_quota.check(quota_subject, 'ws:chat')
                    if quota_decision.should_block:
                        db.rollback()
                        await ws.send_json({'type': 'error', 'data': {'code': 'CHAT_QUOTA_EXCEEDED',
                            'message': quota_decision.message, 'sessionId': session_id,
                            'clientMsgId': client_id, 'acceptance': 'REJECTED'}})
                        continue
                    saved = Message(message_id=new_id('MSG'), session_id=session_id, ticket_id=ticket.id,
                                    sender_type='USER', sender_id=user_id, content=content, client_msg_id=client_id, created_at_ms=now_ms())
                    db.add(saved)
                    ticket.title = content[:50] if ticket.title == '客服咨询' else ticket.title
                    ticket.updated_at_ms = saved.created_at_ms
                    if ticket.status == 'AI_SERVING' and any(word in content for word in ('转人工', '人工客服', '人工服务', '真人客服', '找人工')):
                        ticket.status = 'WAITING_AGENT'
                        ticket.handoff_reason = '用户消息命中转人工关键词'
                        handoff_event = TicketEvent(ticket_id=ticket.id, event_type='REQUEST_HANDOFF', from_status='AI_SERVING',
                            to_status='WAITING_AGENT', actor_type='USER', note=ticket.handoff_reason, created_at_ms=saved.created_at_ms)
                        db.add(handoff_event)
                    if ticket.status == 'AI_SERVING':
                        # 延迟写入，确保消息、槽位和审批单在同一 commit 中成功或回滚。
                        with db.no_autoflush:
                            progress = db.get(SlotFillingProgress, f'{session_id}:refund')
                            refund_reply = None
                            if progress and content.strip() in ('取消退款', '取消申请', '不退款了'):
                                db.delete(progress)
                                refund_reply = '已取消本次退款信息收集，尚未生成审批单。'
                            elif progress or (REFUND_REQUEST.search(content) and not REFUND_INFORMATION.search(content)):
                                if len(content) > 4000:
                                    refund_reply = '退款信息过长，请将本次内容控制在 4000 字以内。'
                                else:
                                    form = submit_refund_form(db, session_id, content, now_ms(), owner_id=user_id, commit=False)
                                    refund_reply = form['message'] if form['complete'] else form['nextPrompt']
                            if refund_reply:
                                refund_bot = Message(message_id=new_id('MSG'), session_id=session_id, ticket_id=ticket.id,
                                                     sender_type='BOT', content=refund_reply, created_at_ms=now_ms())
                                db.add(refund_bot)
                    try:
                        db.commit()
                    except IntegrityError:
                        db.rollback()
                        await ws.send_json({'type': 'error', 'data': {'message': '消息受理冲突，请核对后重试', 'sessionId': session_id, 'clientMsgId': client_id, 'acceptance': 'UNKNOWN'}})
                        continue
                    subject_quota.record_request(quota_subject)
                ticket_id = ticket.id
                status = ticket.status
                handoff_event_id = handoff_event.id if handoff_event else None
                receipt = {'clientMsgId': client_id, 'id': saved.id, 'messageId': saved.message_id,
                           'sessionId': session_id, 'ticketId': ticket_id, 'ts': saved.created_at_ms}
                # Limit context for now; the durable message history remains intact.
                recent = db.scalars(select(Message).where(Message.session_id == session_id).order_by(Message.id.desc()).limit(20)).all()
                history = [{'role': 'user' if m.sender_type == 'USER' else 'assistant', 'content': m.content}
                           for m in reversed(recent) if m.sender_type in ('USER', 'BOT')]
            await ws.send_json({'type': 'chat_accepted', 'data': receipt})
            if duplicate:
                continue
            await connections.publish_agents({'type': 'chat', 'data': {'id': saved.id, 'messageId': saved.message_id,
                'sessionId': session_id, 'ticketId': ticket_id, 'senderType': 'USER', 'senderId': user_id,
                'content': content, 'ts': saved.created_at_ms}})
            if handoff_event_id is not None:
                event_frame = {'type': 'ticket_event', 'data': {'ticketId': ticket_id, 'eventId': handoff_event_id,
                    'eventType': 'REQUEST_HANDOFF', 'fromStatus': 'AI_SERVING', 'toStatus': 'WAITING_AGENT',
                    'actorType': 'USER', 'ts': now_ms()}}
                await ws.send_json(event_frame)
                await connections.publish_agents(event_frame)
            if status != 'AI_SERVING':
                await ws.send_json({'type': 'system', 'data': {'content': '已收到消息，请等待人工客服处理。',
                    'sessionId': session_id, 'ticketId': ticket_id, 'ts': now_ms()}})
                continue
            if refund_bot is not None:
                await connections.publish_agents({'type': 'chat', 'data': {'id': refund_bot.id,
                    'messageId': refund_bot.message_id, 'sessionId': session_id, 'ticketId': ticket_id,
                    'senderType': 'BOT', 'senderId': None, 'content': refund_bot.content, 'ts': refund_bot.created_at_ms}})
                await ws.send_json({'type': 'chat_done', 'data': {'id': refund_bot.id, 'messageId': refund_bot.message_id,
                    'clientMsgId': client_id, 'sessionId': session_id, 'ticketId': ticket_id, 'content': refund_bot.content,
                    'ts': refund_bot.created_at_ms, 'finishReason': 'MODEL_STOP', 'traceId': '',
                    'usage': {'inputTokens': None, 'outputTokens': None, 'cachedTokens': None, 'totalTokens': None, 'timeSeconds': None},
                    'citations': [], 'taskPlan': []}})
                continue
            try:
                reply = await asyncio.wait_for(agent.answer(user_id, history, session_id, saved.message_id, token), timeout=90)
                with SessionLocal() as db:
                    db.scalar(select(User).where(User.id==user_id).with_for_update().execution_options(populate_existing=True))
                    user_from_token(db,token)
                    # A user may request a human while a model call is in flight.
                    current_ticket = db.scalar(select(Ticket).where(Ticket.id == ticket_id).with_for_update())
                    if not current_ticket or current_ticket.status != 'AI_SERVING':
                        await ws.send_json({'type': 'system', 'data': {'content': '当前会话已转人工，请等待客服处理。',
                            'sessionId': session_id, 'ticketId': ticket_id, 'ts': now_ms()}})
                        continue
                    evidence_json=None
                    if isinstance(reply,Answer):
                        reply.knowledge.validate(db,lock=True)
                        evidence_json=reply.evidence_json
                    reply=str(reply)
                    outbound_action, checked_reply = evaluate_text(db, reply, 'OUTBOUND', session_id, user_id)
                    if outbound_action == 'BLOCK':
                        reply = BLOCKED_OUTPUT
                        evidence_json=None
                    elif checked_reply is not None:
                        reply = checked_reply
                    bot = Message(message_id=new_id('MSG'), session_id=session_id, ticket_id=ticket_id,
                                  sender_type='BOT', sender_id=None, content=reply,answer_evidence_json=evidence_json,
                                  reply_to_message_id=saved.message_id, created_at_ms=now_ms())
                    db.add(bot)
                    db.commit()
                    saved_bot = message_view(bot)
                await connections.publish_agents({'type': 'chat', 'data': {'id': saved_bot['id'],
                    'messageId': saved_bot['messageId'], 'sessionId': session_id, 'ticketId': ticket_id,
                    'senderType': 'BOT', 'senderId': None, 'content': reply, 'ts': saved_bot['createdAtMs'],
                    'citations':saved_bot.get('citations',[]),'taskPlan':[]}})
                await ws.send_json({'type': 'chat_done', 'data': {'id': saved_bot['id'], 'messageId': saved_bot['messageId'],
                    'clientMsgId': client_id, 'sessionId': session_id, 'ticketId': ticket_id, 'content': reply,
                    'ts': saved_bot['createdAtMs'], 'finishReason': 'MODEL_STOP', 'traceId': '',
                    'usage': {'inputTokens': None, 'outputTokens': None, 'cachedTokens': None, 'totalTokens': None, 'timeSeconds': None},
                    'citations': saved_bot.get('citations',[]), 'taskPlan': []}})
            except Exception:
                # Do not disclose provider credentials, endpoint details, or raw user data.
                await ws.send_json({'type': 'error', 'data': {'code': 'MODEL_ERROR', 'message': '模型调用失败，请稍后重试',
                    'sessionId': session_id, 'clientMsgId': client_id, 'acceptance': 'ACCEPTED'}})
    except WebSocketDisconnect:
        return
    finally:
        connections.connections[user_id].discard(ws)
