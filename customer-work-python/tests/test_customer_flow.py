import os
import asyncio
import tempfile
import threading
from pathlib import Path
from uuid import uuid4

os.environ['DATABASE_URL'] = 'sqlite:///' + (Path(tempfile.gettempdir()) / f'customer-work-test-{uuid4().hex}.db').as_posix()
os.environ['JWT_SECRET'] = 'test-only-secret-for-isolated-test-process-1234567890'
os.environ['SUPPORT_TOKEN'] = 'test-support-token-with-at-least-32-characters'

import pytest
from fastapi.testclient import TestClient

from app import agent
from app.db import Base, engine
from app.main import app


@pytest.fixture
def client(monkeypatch):
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)

    async def fake_answer(user_id, history):
        assert user_id
        return '这是测试回复'

    monkeypatch.setattr(agent, 'answer', fake_answer)
    with TestClient(app) as client:
        yield client
    Base.metadata.drop_all(engine)


def signup(client, username):
    assert client.post('/api/customer/auth/register', json={'username': username, 'password': 'test-password'}).status_code == 200
    login = client.post('/api/customer/auth/login', json={'username': username, 'password': 'test-password'})
    assert login.status_code == 200
    return login.json()


def headers(login):
    return {'Authorization': 'Bearer ' + login['token']}


def test_user_session_ownership_and_conflict(client):
    first = signup(client, 'first-user')
    second = signup(client, 'second-user')
    ticket = client.post('/api/customer/user/sessions', headers=headers(first)).json()
    conflict = client.post('/api/customer/user/sessions', headers=headers(first))
    assert conflict.status_code == 409
    assert conflict.json()['ticketId'] == ticket['ticketId']
    assert client.get('/api/customer/user/tickets/' + ticket['ticketId'], headers=headers(second)).status_code == 404
    assert client.get('/api/customer/user/sessions/' + ticket['sessionId'] + '/messages', headers=headers(second)).status_code == 404


def test_chat_receipt_history_and_duplicate(client):
    user = signup(client, 'chat-user')
    session = client.post('/api/customer/user/sessions', headers=headers(user)).json()
    data = {'sessionId': session['sessionId'], 'content': '你好', 'clientMsgId': 'unique-message-id'}
    with client.websocket_connect('/ws/user?token=' + user['token']) as ws:
        ws.send_json({'type': 'chat', 'data': data})
        accepted = ws.receive_json()
        completed = ws.receive_json()
        assert accepted['type'] == 'chat_accepted'
        assert completed['type'] == 'chat_done'
        assert completed['data']['content'] == '这是测试回复'
        ws.send_json({'type': 'chat', 'data': data})
        assert ws.receive_json()['data']['messageId'] == accepted['data']['messageId']
    history = client.get('/api/customer/user/sessions/' + session['sessionId'] + '/messages', headers=headers(user)).json()
    assert [m['senderType'] for m in history] == ['USER', 'BOT']
    receipt = client.get('/api/customer/user/sessions/' + session['sessionId'] + '/receipts/unique-message-id', headers=headers(user)).json()
    assert receipt['message']['messageId'] == accepted['data']['messageId']


def test_handoff_requires_owner_and_changes_status(client):
    user = signup(client, 'ticket-owner')
    outsider = signup(client, 'ticket-outsider')
    session = client.post('/api/customer/user/sessions', headers=headers(user)).json()
    path = '/api/customer/user/tickets/' + session['ticketId'] + '/handoff'
    assert client.post(path, headers=headers(outsider), json={'reason': 'x'}).status_code == 404
    assert client.post(path, headers=headers(user), json={'reason': '需要人工'}).json()['status'] == 'WAITING_AGENT'
    assert client.post(path, headers=headers(user), json={'reason': '重复'}).status_code == 409


def test_revocation_invalidates_old_token(client):
    user = signup(client, 'revoked-user')
    assert client.post('/api/customer/auth/revoke-sessions', headers=headers(user)).status_code == 200
    assert client.get('/api/customer/auth/me', headers=headers(user)).status_code == 401


def test_memory_consent_isolation_and_withdrawal(client):
    owner = signup(client, 'memory-owner')
    other = signup(client, 'memory-other')
    path = '/api/customer/user/privacy/memory'
    assert client.post(path, headers=headers(owner), json={'content': '不吃辣'}).status_code == 403
    consent = '/api/customer/user/privacy/memory-consent'
    assert client.put(consent, headers=headers(owner), json={'granted': True, 'consentVersion': 'v1'}).status_code == 200
    assert client.post(path, headers=headers(owner), json={'content': '不吃辣'}).status_code == 200
    assert client.get(path, headers=headers(owner)).json()['memories'] == ['不吃辣']
    assert client.get(path, headers=headers(other)).json()['memories'] == []
    assert client.put(consent, headers=headers(owner), json={'granted': False, 'consentVersion': 'v1'}).status_code == 200
    assert client.get(path, headers=headers(owner)).json()['memories'] == []
    assert client.post(path, headers=headers(owner), json={'content': '不吃辣'}).status_code == 403


def test_human_handoff_claim_reply_and_confirm(client):
    user = signup(client, 'handoff-user')
    session = client.post('/api/customer/user/sessions', headers=headers(user)).json()
    ticket_id = session['ticketId']
    support_headers = {'X-Support-Token': os.environ['SUPPORT_TOKEN']}
    assert client.get('/api/support/tickets').status_code == 401
    with client.websocket_connect('/ws/user?token=' + user['token']) as ws:
        assert client.post(f'/api/customer/user/tickets/{ticket_id}/handoff', headers=headers(user), json={'reason': '需要人工'}).status_code == 200
        claimed = client.post(f'/api/support/tickets/{ticket_id}/claim', headers=support_headers)
        assert claimed.status_code == 200
        assert ws.receive_json()['data']['toStatus'] == 'PROCESSING'
        assert client.post(f'/api/support/tickets/{ticket_id}/claim', headers=support_headers).status_code == 409
        reply = client.post(f'/api/support/tickets/{ticket_id}/reply', headers=support_headers, json={'content': '您好，我来帮您处理'})
        assert reply.status_code == 200
        assert ws.receive_json()['data']['content'] == '您好，我来帮您处理'
        assert client.post(f'/api/support/tickets/{ticket_id}/resolve', headers=support_headers).status_code == 200
        assert ws.receive_json()['data']['toStatus'] == 'WAITING_CONFIRM'
    assert client.post(f'/api/customer/user/tickets/{ticket_id}/confirm', headers=headers(user)).json()['status'] == 'RESOLVED'


def test_keyword_handoff_does_not_invoke_model(client, monkeypatch):
    user = signup(client, 'keyword-user')
    session = client.post('/api/customer/user/sessions', headers=headers(user)).json()

    async def must_not_call(*args):
        raise AssertionError('Model should not be called for explicit handoff')

    monkeypatch.setattr(agent, 'answer', must_not_call)
    with client.websocket_connect('/ws/user?token=' + user['token']) as ws:
        ws.send_json({'type': 'chat', 'data': {'sessionId': session['sessionId'], 'content': '我要找人工客服', 'clientMsgId': 'handoff-1'}})
        assert ws.receive_json()['type'] == 'chat_accepted'
        assert ws.receive_json()['data']['toStatus'] == 'WAITING_AGENT'
        assert ws.receive_json()['type'] == 'system'
    assert client.get('/api/customer/user/tickets/' + session['ticketId'], headers=headers(user)).json()['ticket']['status'] == 'WAITING_AGENT'


def test_handoff_during_model_call_does_not_send_late_ai_reply(client, monkeypatch):
    user = signup(client, 'slow-model-user')
    session = client.post('/api/customer/user/sessions', headers=headers(user)).json()
    entered, release = threading.Event(), threading.Event()

    async def slow_answer(*args):
        entered.set()
        await asyncio.to_thread(release.wait, 10)
        return '这条迟到的 AI 回复不应展示'

    monkeypatch.setattr(agent, 'answer', slow_answer)
    with client.websocket_connect('/ws/user?token=' + user['token']) as ws:
        ws.send_json({'type': 'chat', 'data': {'sessionId': session['sessionId'], 'content': '我的订单呢', 'clientMsgId': 'slow-message'}})
        assert ws.receive_json()['type'] == 'chat_accepted'
        assert entered.wait(5)
        assert client.post('/api/customer/user/tickets/' + session['ticketId'] + '/handoff', headers=headers(user), json={'reason': '需要人工'}).status_code == 200
        release.set()
        assert ws.receive_json()['type'] == 'system'
    history = client.get('/api/customer/user/sessions/' + session['sessionId'] + '/messages', headers=headers(user)).json()
    assert [item['senderType'] for item in history] == ['USER']


def test_reject_ticket_returns_to_processing_and_records_event(client):
    user = signup(client, 'reject-user')
    session = client.post('/api/customer/user/sessions', headers=headers(user)).json()
    ticket_id = session['ticketId']
    support_headers = {'X-Support-Token': os.environ['SUPPORT_TOKEN']}
    assert client.post(f'/api/customer/user/tickets/{ticket_id}/handoff', headers=headers(user), json={'reason': '需要人工'}).status_code == 200
    assert client.post(f'/api/support/tickets/{ticket_id}/claim', headers=support_headers).status_code == 200
    assert client.post(f'/api/support/tickets/{ticket_id}/resolve', headers=support_headers).status_code == 200

    with client.websocket_connect('/ws/user?token=' + user['token']) as ws:
        rejected = client.post(f'/api/customer/user/tickets/{ticket_id}/reject', headers=headers(user), json={'reason': '仍未解决'})
        assert rejected.status_code == 200
        assert rejected.json()['status'] == 'PROCESSING'
        assert rejected.json()['resolveNote'] == '仍未解决'
        event = ws.receive_json()
        assert event['type'] == 'ticket_event'
        assert event['data']['eventType'] == 'REJECT'
        assert event['data']['fromStatus'] == 'WAITING_CONFIRM'
        assert event['data']['toStatus'] == 'PROCESSING'
        assert event['data']['actorType'] == 'USER'

    detail = client.get(f'/api/customer/user/tickets/{ticket_id}', headers=headers(user)).json()
    assert detail['ticket']['status'] == 'PROCESSING'
    assert detail['events'][-1]['eventType'] == 'REJECT'
    assert detail['events'][-1]['note'] == '仍未解决'
    assert client.post(f'/api/customer/user/tickets/{ticket_id}/reject', headers=headers(user), json={'reason': '重复'}).status_code == 409


def test_close_reopen_conflict_and_idempotent_active_reopen(client):
    user = signup(client, 'reopen-user')
    first = client.post('/api/customer/user/sessions', headers=headers(user)).json()
    first_ticket = first['ticketId']

    with client.websocket_connect('/ws/user?token=' + user['token']) as ws:
        closed = client.post(f'/api/customer/user/tickets/{first_ticket}/close', headers=headers(user))
        assert closed.status_code == 200
        assert closed.json()['status'] == 'CLOSED'
        event = ws.receive_json()
        assert event['data']['eventType'] == 'CLOSE'
        assert event['data']['fromStatus'] == 'AI_SERVING'
        assert event['data']['toStatus'] == 'CLOSED'

        reopened = client.post(f'/api/customer/user/tickets/{first_ticket}/reopen', headers=headers(user), json={'reason': '继续咨询'})
        assert reopened.status_code == 200
        assert reopened.json()['status'] == 'AI_SERVING'
        assert reopened.json()['reopenCount'] == 1
        assert reopened.json()['handoffReason'] == '继续咨询'
        event = ws.receive_json()
        assert event['data']['eventType'] == 'REOPEN'
        assert event['data']['fromStatus'] == 'CLOSED'
        assert event['data']['toStatus'] == 'AI_SERVING'

        repeated = client.post(f'/api/customer/user/tickets/{first_ticket}/reopen', headers=headers(user), json={'reason': '重复重开'})
        assert repeated.status_code == 200
        assert repeated.json()['reopenCount'] == 1
        detail = client.get(f'/api/customer/user/tickets/{first_ticket}', headers=headers(user)).json()
        assert [item['eventType'] for item in detail['events']].count('REOPEN') == 1

        assert client.post(f'/api/customer/user/tickets/{first_ticket}/close', headers=headers(user)).status_code == 200
        assert ws.receive_json()['data']['eventType'] == 'CLOSE'

        second = client.post('/api/customer/user/sessions', headers=headers(user)).json()
        conflict = client.post(f'/api/customer/user/tickets/{first_ticket}/reopen', headers=headers(user), json={'reason': '再次咨询'})
        assert conflict.status_code == 409
        assert conflict.json() == {
            'code': 'TICKET-ACTIVE-SESSION-EXISTS',
            'message': '存在进行中的会话，请先结束后再重开',
            'sessionId': second['sessionId'],
            'ticketId': second['ticketId'],
            'status': 'AI_SERVING',
        }

        assert client.post(f"/api/customer/user/tickets/{second['ticketId']}/close", headers=headers(user)).status_code == 200
        assert ws.receive_json()['data']['eventType'] == 'CLOSE'
        reopened_again = client.post(f'/api/customer/user/tickets/{first_ticket}/reopen', headers=headers(user), json={'reason': '再次咨询'})
        assert reopened_again.status_code == 200
        assert reopened_again.json()['reopenCount'] == 2
        assert ws.receive_json()['data']['eventType'] == 'REOPEN'


def test_force_close_default_reason_and_ticket_ownership(client):
    owner = signup(client, 'force-owner')
    outsider = signup(client, 'force-outsider')
    session = client.post('/api/customer/user/sessions', headers=headers(owner)).json()
    ticket_id = session['ticketId']
    assert client.post(f'/api/customer/user/tickets/{ticket_id}/handoff', headers=headers(owner), json={'reason': '需要人工'}).status_code == 200
    assert client.post(f'/api/customer/user/tickets/{ticket_id}/close', headers=headers(owner)).status_code == 409

    with client.websocket_connect('/ws/user?token=' + owner['token']) as ws:
        forced = client.post(f'/api/customer/user/tickets/{ticket_id}/close', headers=headers(owner), json={'force': True})
        assert forced.status_code == 200
        assert forced.json()['status'] == 'CLOSED'
        assert forced.json()['resolveNote'] == 'user force close'
        event = ws.receive_json()
        assert event['data']['eventType'] == 'FORCE_CLOSE'
        assert event['data']['fromStatus'] == 'WAITING_AGENT'
        assert event['data']['toStatus'] == 'CLOSED'

    assert client.post(f'/api/customer/user/tickets/{ticket_id}/close', headers=headers(owner), json={'force': True}).status_code == 409
    for action in ('reject', 'reopen', 'close'):
        assert client.post(f'/api/customer/user/tickets/{ticket_id}/{action}', headers=headers(outsider), json={}).status_code == 404