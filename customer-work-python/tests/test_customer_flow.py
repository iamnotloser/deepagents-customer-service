import os
import asyncio
import re
import tempfile
import threading
from pathlib import Path
from uuid import uuid4

os.environ['DATABASE_URL'] = 'sqlite:///' + (Path(tempfile.gettempdir()) / f'customer-work-test-{uuid4().hex}.db').as_posix()
os.environ['JWT_SECRET'] = 'test-only-secret-for-isolated-test-process-1234567890'
os.environ['SUPPORT_TOKEN'] = 'test-support-token-with-at-least-32-characters'
TEST_ATTACHMENT_DIR = Path(tempfile.gettempdir()) / f'customer-work-test-attachments-{uuid4().hex}'
os.environ['ATTACHMENT_DIR'] = TEST_ATTACHMENT_DIR.as_posix()
TEST_AVATAR_DIR = Path(tempfile.gettempdir()) / f'customer-work-test-avatars-{uuid4().hex}'
os.environ['AVATAR_DIR'] = TEST_AVATAR_DIR.as_posix()
TEST_LOGIN_IMAGE_DIR = Path(tempfile.gettempdir()) / f'customer-work-test-login-images-{uuid4().hex}'
os.environ['LOGIN_IMAGE_DIR'] = TEST_LOGIN_IMAGE_DIR.as_posix()
TEST_SKILL_STORAGE_DIR = Path(tempfile.gettempdir()) / f'customer-work-test-skills-{uuid4().hex}'
os.environ['SKILL_STORAGE_DIR'] = TEST_SKILL_STORAGE_DIR.as_posix()

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from starlette.websockets import WebSocketDisconnect

from app import admin, admin_after_sales, admin_security, agent, attachments, avatars, customer, subject_quota
from app.admin_captcha import CaptchaStore
from app.db import Base, SessionLocal, engine
from app.main import app
from app.models import AdminAccount, AfterSalesRequest, ApprovalRequest, ChatAttachment, CsatSurvey, InvoiceRequest, Message, ModelCallObservation, Order, OrderActionAudit, SemanticCacheEntry, SlotFillingProgress, TicketEvent, User
from app.security import passwords, user_from_token
from scripts import bootstrap_admin

ORIGINAL_AGENT_ANSWER = agent.answer


@pytest.fixture
def client(monkeypatch):
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    subject_quota.reset_runtime()

    async def fake_answer(user_id, history, *_context):
        assert user_id
        return '这是测试回复'

    monkeypatch.setattr(agent, 'answer', fake_answer)
    with TestClient(app) as client:
        yield client
    subject_quota.reset_runtime()
    Base.metadata.drop_all(engine)


def signup(client, username):
    assert client.post('/api/customer/auth/register', json={'username': username, 'password': 'test-password'}).status_code == 200
    login = client.post('/api/customer/auth/login', json={'username': username, 'password': 'test-password'})
    assert login.status_code == 200
    return login.json()


def test_admin_identity_is_separate_and_permissions_refresh(client):
    customer_login = signup(client, 'identity-user')
    with SessionLocal() as db:
        account = AdminAccount(id='ADM-test', username='operator', password_hash=passwords.hash('long-password-123'),
                               nickname='坐席', role='AGENT', enabled=True, session_epoch=0)
        db.add(account)
        db.commit()
        assert admin_security.authenticate(db, 'operator', 'wrong') is None
        assert admin_security.authenticate(db, 'operator', 'long-password-123').id == account.id
        token = admin_security.issue_admin_token(account)
        assert admin_security.has_permission(admin_security.admin_from_token(db, token), 'ticket:write')
        assert not admin_security.has_permission(account, 'refund:decide')
        with pytest.raises(HTTPException) as user_token_error:
            admin_security.admin_from_token(db, customer_login['token'])
        assert user_token_error.value.status_code == 401
        with pytest.raises(HTTPException) as admin_token_error:
            user_from_token(db, token)
        assert admin_token_error.value.status_code == 401
        account.role = 'ADMIN'
        db.commit()
        assert admin_security.has_permission(admin_security.admin_from_token(db, token), 'refund:decide')
        account.session_epoch += 1
        db.commit()
        with pytest.raises(HTTPException) as revoked:
            admin_security.admin_from_token(db, token)
        assert revoked.value.status_code == 401
        account.enabled = False
        db.commit()
        assert admin_security.authenticate(db, 'operator', 'long-password-123') is None


def test_admin_change_password_verifies_old_password_and_revokes_all_sessions(client):
    with SessionLocal() as db:
        account = AdminAccount(id='ADM-password', username='password-operator',
                               password_hash=passwords.hash('old-password'), nickname='坐席',
                               role='AGENT', enabled=True, session_epoch=0)
        db.add(account)
        db.commit()
        token = admin_security.issue_admin_token(account)
        second_token = admin_security.issue_admin_token(account, remember=True)
        ws_token, _ = admin_security.issue_agent_ws_token(account)

    endpoint = '/api/auth/change-password'
    auth = {'Authorization': token}
    assert client.post(endpoint, json={'oldPassword': 'old-password', 'newPassword': 'new-password'}).status_code == 401
    assert client.post(endpoint, headers=auth, json={'oldPassword': 'wrong', 'newPassword': 'new-password'}).status_code == 400
    assert client.post(endpoint, headers=auth, json={'oldPassword': 'old-password', 'newPassword': 'short'}).status_code == 422
    assert client.post(endpoint, headers=auth, json={'oldPassword': 'old-password', 'newPassword': '      '}).status_code == 400
    assert client.get('/api/auth/permissions', headers=auth).status_code == 200

    response = client.post(endpoint, headers=auth, json={'oldPassword': 'old-password', 'newPassword': 'new-password'})
    assert response.status_code == 200 and response.json()['code'] == 0
    assert response.headers['cache-control'] == 'no-store'
    assert client.get('/api/auth/permissions', headers=auth).status_code == 401
    assert client.get('/api/auth/permissions', headers={'Authorization': second_token}).status_code == 401
    with SessionLocal() as db:
        assert admin_security.authenticate(db, 'password-operator', 'old-password') is None
        assert admin_security.authenticate(db, 'password-operator', 'new-password') is not None
        with pytest.raises(HTTPException) as revoked:
            admin_security.agent_from_ws_token(db, ws_token)
        assert revoked.value.status_code == 401


def test_admin_change_password_does_not_overwrite_a_concurrent_revocation(client, monkeypatch):
    with SessionLocal() as db:
        account = AdminAccount(id='ADM-race', username='race-operator',
                               password_hash=passwords.hash('old-password'), nickname='坐席',
                               role='AGENT', enabled=True, session_epoch=0)
        db.add(account)
        db.commit()
        token = admin_security.issue_admin_token(account)

    real_hash = passwords.hash

    def revoke_during_hash(password):
        encoded = real_hash(password)
        with SessionLocal() as db:
            account = db.get(AdminAccount, 'ADM-race')
            account.session_epoch += 1
            db.commit()
        return encoded

    monkeypatch.setattr(passwords, 'hash', revoke_during_hash)
    response = client.post('/api/auth/change-password', headers={'Authorization': token},
                           json={'oldPassword': 'old-password', 'newPassword': 'new-password'})
    assert response.status_code == 401
    with SessionLocal() as db:
        assert admin_security.authenticate(db, 'race-operator', 'old-password') is not None
        assert admin_security.authenticate(db, 'race-operator', 'new-password') is None


def test_bootstrap_admin_creates_only_first_account_without_default_password(client, monkeypatch):
    monkeypatch.setattr('builtins.input', lambda _: 'first-admin')
    monkeypatch.setattr(bootstrap_admin, 'getpass', lambda _: 'strong-local-password')
    bootstrap_admin.main()
    with SessionLocal() as db:
        admin = admin_security.authenticate(db, 'first-admin', 'strong-local-password')
        assert admin and admin.role == 'ADMIN'
        assert admin.password_hash != 'strong-local-password'
    with pytest.raises(SystemExit, match='已有后台账号'):
        bootstrap_admin.main()


def test_admin_slider_login_one_time_proof_and_role_isolation(client, monkeypatch):
    store = CaptchaStore()
    now = [10.0]
    store.clock = lambda: now[0]
    monkeypatch.setattr(admin, 'captcha', store)
    user = signup(client, 'admin-auth-customer')
    with SessionLocal() as db:
        db.add(AdminAccount(id='ADM-login', username='operator-login', password_hash=passwords.hash('long-password-123'),
                            nickname='坐席', role='AGENT', enabled=True, session_epoch=0))
        db.commit()
    assert client.get('/api/auth/permissions', headers=headers(user)).status_code == 401

    def get_proof():
        challenge = client.post('/api/auth/login-captcha/challenge').json()['data']
        assert challenge['backgroundImage'].startswith('data:image/png;base64,iVBOR')
        assert 'targetX' not in challenge
        target = store.challenges[challenge['challengeId']][2]
        points = [{'x': round(target * i / 5), 'y': 0, 't': i * 100} for i in range(6)]
        request = {'challengeId': challenge['challengeId'], 'placementX': target, 'trajectory': points}
        now[0] += .5
        assert client.post('/api/auth/login-captcha/verify', headers={'User-Agent': 'different'}, json=request).status_code == 400
        response = client.post('/api/auth/login-captcha/verify', json=request)
        assert response.status_code == 200
        assert client.post('/api/auth/login-captcha/verify', json=request).status_code == 400
        return response.json()['data']['proof']

    proof = get_proof()
    payload = {'username': 'operator-login', 'password': 'wrong-password', 'captchaProof': proof}
    assert client.post('/api/auth/login', json=payload).status_code == 401
    payload['password'] = 'long-password-123'
    assert client.post('/api/auth/login', json=payload).status_code == 400
    payload['captchaProof'] = get_proof()
    response = client.post('/api/auth/login', json=payload)
    assert response.status_code == 200
    assert response.headers['cache-control'] == 'no-store'
    token = response.json()['data']['token']
    authorization = {'Authorization': token}
    permissions = client.get('/api/auth/permissions', headers=authorization).json()['data']
    assert 'ticket:write' in permissions and 'refund:decide' not in permissions
    menu = client.get('/api/menu/routes', headers=authorization).json()['data']
    assert menu[0]['children'][0]['path'] == '/ticket/user-ticket'
    assert client.post('/api/auth/logout', headers=authorization).status_code == 200
    assert client.get('/api/auth/permissions', headers=authorization).status_code == 401
    assert client.get('/api/customer/auth/me', headers={'Authorization': 'Bearer ' + token}).status_code == 401


def test_admin_slider_rejects_expired_invalid_and_rate_limited_challenges(client, monkeypatch):
    store = CaptchaStore()
    now = [10.0]
    store.clock = lambda: now[0]
    monkeypatch.setattr(admin, 'captcha', store)
    challenge = client.post('/api/auth/login-captcha/challenge').json()['data']
    target = store.challenges[challenge['challengeId']][2]
    points = [{'x': round(target * i / 5), 'y': 0, 't': i * 100} for i in range(6)]
    now[0] += 121
    payload = {'challengeId': challenge['challengeId'], 'placementX': target, 'trajectory': points}
    assert client.post('/api/auth/login-captcha/verify', json=payload).status_code == 400
    for _ in range(30):
        assert client.post('/api/auth/login-captcha/challenge').status_code == 200
    assert client.post('/api/auth/login-captcha/challenge').status_code == 429


def test_admin_ticket_contract_permissions_and_distinct_assignees(client):
    user = signup(client, 'admin-ticket-customer')
    session = client.post('/api/customer/user/sessions', headers=headers(user)).json()
    ticket_id = session['ticketId']
    with SessionLocal() as db:
        first = AdminAccount(id='ADM-a', username='agent-a', password_hash=passwords.hash('long-password-a'),
                             nickname='坐席一', role='AGENT', enabled=True, session_epoch=0)
        second = AdminAccount(id='ADM-b', username='agent-b', password_hash=passwords.hash('long-password-b'),
                              nickname='坐席二', role='AGENT', enabled=True, session_epoch=0)
        manager = AdminAccount(id='ADM-c', username='manager', password_hash=passwords.hash('long-password-c'),
                               nickname='管理员', role='ADMIN', enabled=True, session_epoch=0)
        db.add_all([first, second, manager])
        db.commit()
        first_auth = {'Authorization': admin_security.issue_admin_token(first)}
        second_auth = {'Authorization': admin_security.issue_admin_token(second)}
        manager_auth = {'Authorization': admin_security.issue_admin_token(manager)}
    root = '/api/ticket'
    path = f'{root}/{ticket_id}'
    assert client.get(root + '/page').status_code == 401
    assert client.get(root + '/page', headers=headers(user)).status_code == 401
    assert client.post(f'/api/customer/user/tickets/{ticket_id}/handoff', headers=headers(user), json={}).status_code == 200
    queue = client.get(root + '/page', headers=first_auth, params={'status': 'WAITING_AGENT', 'pageNum': 1, 'pageSize': 10})
    assert queue.status_code == 200 and queue.json()['data']['total'] == 1
    assert client.get(root + '/page', headers=first_auth, params={'status': 'invalid'}).status_code == 400
    assert client.post(path + '/claim', headers=first_auth).status_code == 200
    assert client.post(path + '/claim', headers=second_auth).status_code == 409
    body = {'clientMsgId': 'agent-a-001', 'content': '请提供订单号'}
    assert client.post(path + '/reply', headers=second_auth, json=body).status_code == 403
    reply = client.post(path + '/reply', headers=first_auth, json=body)
    assert reply.json()['data']['senderId'] == 'ADM-a'
    assert client.post(path + '/reply', headers=first_auth, json=body).json()['data'] == reply.json()['data']
    assert client.get(path + '/receipts/agent-a-001', headers=second_auth).json()['data']['message'] is None
    assert client.get(path + '/receipts/agent-a-001', headers=first_auth).json()['data']['message'] == reply.json()['data']
    assert client.post(path + '/hold', headers=second_auth, json={}).status_code == 409
    assert client.post(path + '/hold', headers=first_auth, json={}).status_code == 200
    assert client.post(path + '/reply', headers=first_auth, json={'clientMsgId': 'hold-reply', 'content': '补充信息'}).status_code == 200
    assert client.post(path + '/resume', headers=first_auth).status_code == 200
    assert client.post(path + '/transfer', headers=first_auth, json={'toAgent': 'ADM-b'}).status_code == 200
    assert client.post(path + '/reply', headers=first_auth, json={'clientMsgId': 'old-agent', 'content': '旧坐席'}).status_code == 403
    assert client.put(path + '/priority', headers=second_auth, json={'priority': 'URGENT'}).status_code == 200
    assert client.put(path + '/category', headers=second_auth, json={'category': 'AFTER_SALE'}).status_code == 200
    assert client.post(path + '/resolve', headers=second_auth, json={'note': '已经处理'}).status_code == 200
    assert client.post(path + '/close', headers=second_auth, json={'reason': '关闭'}).status_code == 403
    assert client.post(path + '/close', headers=manager_auth, json={'reason': '用户已确认'}).status_code == 200
    detail = client.get(path, headers=manager_auth).json()['data']
    assert detail['ticket']['status'] == 'CLOSED'
    assert detail['ticket']['priority'] == 'URGENT' and detail['ticket']['category'] == 'AFTER_SALE'
    agent_events = [e for e in detail['events'] if e['actorType'] == 'AGENT']
    assert agent_events[0]['actorId'] == 'ADM-a'
    assert agent_events[-1]['actorId'] == 'ADM-c'
    assert client.put(path + '/priority', headers=manager_auth, json={'priority': 'LOW'}).status_code == 409
    assert client.get(path + '/messages', headers=manager_auth).json()['data'][-1]['content'] == '补充信息'


def test_admin_agent_websocket_ticket_events_and_revocation(client):
    user = signup(client, 'agent-ws-customer')
    session = client.post('/api/customer/user/sessions', headers=headers(user)).json()
    with SessionLocal() as db:
        account = AdminAccount(id='ADM-ws', username='agent-ws', password_hash=passwords.hash('long-password-ws'),
                               nickname='坐席', role='AGENT', enabled=True, session_epoch=0)
        db.add(account)
        db.commit()
        auth = {'Authorization': admin_security.issue_admin_token(account)}
    assert client.get('/api/ticket/ws-credential').status_code == 401
    credential = client.get('/api/ticket/ws-credential', headers=auth).json()['data']
    assert credential['agentId'] == 'ADM-ws' and credential['tenantId'] == 'default'
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect('/ws/agent?token=' + auth['Authorization']):
            pass
    with client.websocket_connect('/ws/agent?token=' + credential['token']) as agent_ws:
        agent_ws.send_json({'type': 'ping'})
        assert agent_ws.receive_json()['type'] == 'pong'
        ticket_id = session['ticketId']
        assert client.post(f'/api/customer/user/tickets/{ticket_id}/handoff', headers=headers(user), json={}).status_code == 200
        assert agent_ws.receive_json()['data']['eventType'] == 'REQUEST_HANDOFF'
        assert client.post(f'/api/ticket/{ticket_id}/claim', headers=auth).status_code == 200
        assert agent_ws.receive_json()['data']['eventType'] == 'CLAIM'
        with client.websocket_connect('/ws/user?token=' + user['token']) as user_ws:
            user_ws.send_json({'type': 'chat', 'data': {'sessionId': session['sessionId'], 'content': '我有订单问题', 'clientMsgId': 'ws-user-1'}})
            assert user_ws.receive_json()['type'] == 'chat_accepted'
            assert user_ws.receive_json()['type'] == 'system'
            frame = agent_ws.receive_json()
            assert frame['type'] == 'chat' and frame['data']['content'] == '我有订单问题'
            reply = client.post(f'/api/ticket/{ticket_id}/reply', headers=auth,
                                json={'content': '请提供订单号', 'clientMsgId': 'ws-agent-1'})
            assert reply.status_code == 200
            assert user_ws.receive_json()['data']['content'] == '请提供订单号'
            assert agent_ws.receive_json()['data']['content'] == '请提供订单号'
        assert client.post('/api/auth/logout', headers=auth).status_code == 200
        agent_ws.send_json({'type': 'ping'})
        with pytest.raises(WebSocketDisconnect) as closed:
            agent_ws.receive_json()
        assert closed.value.code == 1008


def test_user_socket_rejects_agent_message_id_even_when_content_matches(client):
    user = signup(client, 'user-id-collision')
    session = client.post('/api/customer/user/sessions', headers=headers(user)).json()
    ticket_id = session['ticketId']
    auth = {'X-Support-Token': os.environ['SUPPORT_TOKEN']}
    assert client.post(f'/api/customer/user/tickets/{ticket_id}/handoff', headers=headers(user), json={}).status_code == 200
    assert client.post(f'/api/support/tickets/{ticket_id}/claim', headers=auth).status_code == 200
    assert client.post(f'/api/support/tickets/{ticket_id}/reply', headers=auth,
                       json={'content': '同一内容', 'clientMsgId': 'agent-id'}).status_code == 200
    with client.websocket_connect('/ws/user?token=' + user['token']) as ws:
        ws.send_json({'type': 'chat', 'data': {'sessionId': session['sessionId'], 'content': '同一内容', 'clientMsgId': 'agent-id'}})
        error = ws.receive_json()
        assert error['type'] == 'error' and error['data']['acceptance'] == 'REJECTED'


def test_agent_delivery_identity_store_failure_does_not_undo_customer_handoff(client, monkeypatch):
    user = signup(client, 'agent-ws-store-error')
    session = client.post('/api/customer/user/sessions', headers=headers(user)).json()
    with SessionLocal() as db:
        account = AdminAccount(id='ADM-ws-error', username='agent-ws-error',
                               password_hash=passwords.hash('long-password-ws'), nickname='坐席',
                               role='AGENT', enabled=True, session_epoch=0)
        db.add(account)
        db.commit()
        token = admin_security.issue_agent_ws_token(account)[0]
    with client.websocket_connect('/ws/agent?token=' + token) as agent_ws:
        def fail_identity(*_args):
            raise SQLAlchemyError('temporary identity store error')
        monkeypatch.setattr(admin_security, 'agent_from_ws_token', fail_identity)
        response = client.post(f"/api/customer/user/tickets/{session['ticketId']}/handoff", headers=headers(user), json={})
        assert response.status_code == 200 and response.json()['status'] == 'WAITING_AGENT'
        with pytest.raises(WebSocketDisconnect) as closed:
            agent_ws.receive_json()
        assert closed.value.code == 1011


def test_ticket_assist_is_scoped_to_actual_history_and_invalidates_version(client):
    user = signup(client, 'assist-customer')
    other = signup(client, 'assist-other-customer')
    session = client.post('/api/customer/user/sessions', headers=headers(user)).json()
    other_session = client.post('/api/customer/user/sessions', headers=headers(other)).json()
    with SessionLocal() as db:
        account = AdminAccount(id='ADM-assist', username='assist-agent', password_hash=passwords.hash('test-assist-password'),
                               nickname='坐席', role='AGENT', enabled=True, session_epoch=0)
        db.add(account)
        db.commit()
        auth = {'Authorization': admin_security.issue_admin_token(account)}
    path = f"/api/ticket/{session['ticketId']}"
    assert client.get(path + '/assist').status_code == 401
    assert client.get(path + '/assist', headers=headers(user)).status_code == 401
    empty = client.get(path + '/assist', headers=auth).json()['data']['summary']
    assert empty['oneLineSummary'] == '暂无会话历史' and empty['evidence']['sources'] == []
    assert client.get('/api/ticket/missing/assist', headers=auth).status_code == 404
    assert client.get(path + '/execution', headers=auth).json()['data'] == {
        'ticketId': session['ticketId'], 'dialogStage': None, 'recorded': False, 'complete': False, 'steps': [],
    }
    with SessionLocal() as db:
        db.add_all([Message(message_id=f'assist-{i}', session_id=session['sessionId'], ticket_id=session['ticketId'],
                            sender_type='BOT', content='早期消息', created_at_ms=i) for i in range(30)])
        db.add(Message(message_id='assist-long', session_id=session['sessionId'], ticket_id=session['ticketId'],
                       sender_type='BOT', content='😀' * 7000, created_at_ms=31))
        db.add(Message(message_id='assist-user', session_id=session['sessionId'], ticket_id=session['ticketId'],
                       sender_type='USER', sender_id=user['userId'], content='我希望申请退款', created_at_ms=32))
        db.add(Message(message_id='assist-other', session_id=other_session['sessionId'], ticket_id=other_session['ticketId'],
                       sender_type='USER', sender_id=other['userId'], content='其他客户的私密信息', created_at_ms=33))
        db.commit()
    first = client.get(path + '/assist', headers=auth).json()['data']['summary']
    assert first['fromModel'] is False and first['userIntent'] == '我希望申请退款'
    assert '核对' in first['suggestedReply'] and '到账' in first['suggestedNextStep']
    assert first['evidence']['historyLimit'] == 30 and first['evidence']['truncated'] is True
    assert first['evidence']['sources'][0]['truncated'] is True
    assert '其他客户的私密信息' not in str(first)
    assert first['evidence']['version'].startswith('summary-v1:')
    assert client.get(path + '/assist', headers=auth).json()['data']['summary']['evidence']['version'] == first['evidence']['version']
    with SessionLocal() as db:
        db.add(Message(message_id='assist-new', session_id=session['sessionId'], ticket_id=session['ticketId'],
                       sender_type='USER', sender_id=user['userId'], content='物流在哪里', created_at_ms=34))
        db.commit()
    updated = client.get(path + '/assist', headers=auth).json()['data']['summary']
    assert updated['evidence']['version'] != first['evidence']['version']
    assert '物流' in updated['suggestedReply']


def test_admin_invalid_slider_track_consumes_challenge(client, monkeypatch):
    store = CaptchaStore()
    now = [10.0]
    store.clock = lambda: now[0]
    monkeypatch.setattr(admin, 'captcha', store)
    challenge = client.post('/api/auth/login-captcha/challenge').json()['data']
    target = store.challenges[challenge['challengeId']][2]
    points = [{'x': round(target * i / 5), 'y': 0, 't': i * 100} for i in range(6)]
    payload = {'challengeId': challenge['challengeId'], 'placementX': target, 'trajectory': points}
    now[0] += .5
    invalid = {**payload, 'trajectory': [{'x': 0, 'y': 0, 't': i * 100} for i in range(6)]}
    assert client.post('/api/auth/login-captcha/verify', json=invalid).status_code == 400
    assert client.post('/api/auth/login-captcha/verify', json=payload).status_code == 400


def headers(login):
    return {'Authorization': 'Bearer ' + login['token']}


def chat_exchange(client, user, session_id, client_msg_id, content='你好'):
    with client.websocket_connect('/ws/user?token=' + user['token']) as ws:
        ws.send_json({'type': 'chat', 'data': {'sessionId': session_id, 'content': content, 'clientMsgId': client_msg_id}})
        accepted = ws.receive_json()
        completed = ws.receive_json()
    assert accepted['type'] == 'chat_accepted'
    assert completed['type'] == 'chat_done'
    return accepted['data']['messageId'], completed['data']['messageId']


def seed_order(user_id, order_id, amount='99.00'):
    with SessionLocal() as db:
        db.add(Order(id=order_id, user_id=user_id, product_name='测试商品', amount=amount,
                     status='SHIPPED', created_at_ms=1_700_000_000_000))
        db.commit()


def submit_refund(client, session_id, message, user=None):
    body = {'message': message}
    if session_id is not None:
        body['sessionId'] = session_id
    return client.post('/api/customer/forms/refund', json=body, headers=headers(user) if user else {})


def test_refund_chat_end_to_end_and_duplicate_receipt(client, monkeypatch):
    user = signup(client, 'refund-chat-owner')
    session = client.post('/api/customer/user/sessions', headers=headers(user)).json()
    session_id = session['sessionId']
    seed_order(user['userId'], '20260614001')

    async def unexpected_model(*args):
        raise AssertionError('refund collection must not call the model')

    monkeypatch.setattr(agent, 'answer', unexpected_model)
    with client.websocket_connect('/ws/user?token=' + user['token']) as ws:
        for client_id, content, expected in [('r1', '我要退款', '订单号'),
                                              ('r2', '20260614001', '退款原因'),
                                              ('r3', '质量问题', '待人工审批退款单')]:
            payload = {'type': 'chat', 'data': {'sessionId': session_id, 'content': content, 'clientMsgId': client_id}}
            ws.send_json(payload)
            assert ws.receive_json()['type'] == 'chat_accepted'
            result = ws.receive_json()
            assert result['type'] == 'chat_done'
            assert expected in result['data']['content']
        ws.send_json(payload)
        assert ws.receive_json()['type'] == 'chat_accepted'

    catalog = client.get(f'/api/customer/user/sessions/{session_id}/refund-approvals', headers=headers(user)).json()
    assert catalog['total'] == 1
    assert catalog['items'][0]['orderId'] == '20260614001'
    history = client.get(f'/api/customer/user/sessions/{session_id}/messages', headers=headers(user)).json()
    assert len(history) == 6
    assert '不代表退款到账' in history[-1]['content']


def test_refund_session_access_order_ownership_and_cancel(client):
    owner = signup(client, 'refund-flow-owner')
    outsider = signup(client, 'refund-flow-outsider')
    session_id = client.post('/api/customer/user/sessions', headers=headers(owner)).json()['sessionId']
    seed_order(outsider['userId'], '20260614002')
    assert submit_refund(client, session_id, '我要退款').status_code == 401
    assert submit_refund(client, session_id, '我要退款', outsider).status_code == 404
    with client.websocket_connect('/ws/user?token=' + owner['token']) as ws:
        for client_id, content, expected in [('r1', '我要退款', '订单号'),
                                              ('r2', '20260614002', '订单号'),
                                              ('r3', '取消申请', '已取消')]:
            ws.send_json({'type': 'chat', 'data': {'sessionId': session_id, 'content': content, 'clientMsgId': client_id}})
            assert ws.receive_json()['type'] == 'chat_accepted'
            assert expected in ws.receive_json()['data']['content']
    with SessionLocal() as db:
        assert db.get(SlotFillingProgress, f'{session_id}:refund') is None
        assert db.query(ApprovalRequest).count() == 0


def test_refund_status_question_uses_normal_chat_and_demo_order_is_supported(client):
    owner = signup(client, 'refund-demo-order')
    session_id = client.post('/api/customer/user/sessions', headers=headers(owner)).json()['sessionId']
    with SessionLocal() as db:
        order_id = db.query(Order).filter_by(user_id=owner['userId']).one().id
    with client.websocket_connect('/ws/user?token=' + owner['token']) as ws:
        for client_id, content, expected in [('q1', '我想查询退款进度', '这是测试回复'),
                                              ('q2', '我要退款 ' + order_id, '退款原因'),
                                              ('q3', '商品破损', '待人工审批退款单')]:
            ws.send_json({'type': 'chat', 'data': {'sessionId': session_id, 'content': content, 'clientMsgId': client_id}})
            assert ws.receive_json()['type'] == 'chat_accepted'
            assert expected in ws.receive_json()['data']['content']
    catalog = client.get(f'/api/customer/user/sessions/{session_id}/refund-approvals', headers=headers(owner)).json()
    assert catalog['items'][0]['orderId'] == order_id


def test_support_refund_approval_flow_and_conflicts(client):
    owner = signup(client, 'approval-owner')
    session = client.post('/api/customer/user/sessions', headers=headers(owner)).json()
    seed_order(owner['userId'], '20260613001')
    submit_refund(client, session['sessionId'], '订单 20260613001 退款', owner)
    approval_id = submit_refund(client, session['sessionId'], '质量问题', owner).json()['approvalId']
    path = '/api/support/refund-approvals'
    support_headers = {'X-Support-Token': os.environ['SUPPORT_TOKEN']}
    assert client.get(path).status_code == 401
    assert client.get('/api/support/overview', headers=support_headers).json()['pendingRefunds'] == 1
    assert client.post(f'{path}/{approval_id}/approve', json={}).status_code == 401
    assert client.get(path, headers=support_headers, params={'status': 'bad'}).status_code == 400
    assert client.get(path, headers=support_headers).json()[0]['id'] == approval_id
    assert client.post(f'{path}/{approval_id}/deny', headers=support_headers, json={'note': '  '}).status_code == 400
    result = client.post(f'{path}/{approval_id}/approve', headers=support_headers, json={'note': '已核对'})
    assert result.status_code == 200
    assert result.json()['status'] == 'APPROVED'
    assert result.json()['operator'] == 'local-support'
    assert result.json()['decisionNote'] == '已核对'
    assert result.json()['decidedAtMs'] > 0
    assert result.json()['executionStatus'] == 'EXECUTE_FAILED'
    assert result.json()['executionFailureReason'] == '未配置退款执行器'
    assert result.json()['executionAttempts'] == 1
    overview = client.get('/api/support/overview', headers=support_headers).json()
    assert overview['pendingRefunds'] == 0 and overview['failedRefunds'] == 1
    assert client.post(f'{path}/{approval_id}/deny', headers=support_headers, json={'note': '重复'}).status_code == 409
    assert client.get(path, headers=support_headers).json() == []
    assert client.get(path, headers=support_headers, params={'status': 'approved'}).json()[0]['id'] == approval_id
    catalog = client.get(f"/api/customer/user/sessions/{session['sessionId']}/refund-approvals", headers=headers(owner)).json()
    assert catalog['items'][0]['approvalStatus'] == 'APPROVED'
    assert catalog['items'][0]['executionStatus'] == 'EXECUTE_FAILED'


def test_admin_after_sales_approval_and_manual_recording(client):
    owner = signup(client, 'admin-after-sales-customer')
    session = client.post('/api/customer/user/sessions', headers=headers(owner)).json()
    seed_order(owner['userId'], '20260615001')
    submit_refund(client, session['sessionId'], '订单 20260615001 申请退款', owner)
    approval_id = submit_refund(client, session['sessionId'], '质量问题', owner).json()['approvalId']
    with SessionLocal() as db:
        manager = AdminAccount(id='ADM-refund', username='refund-manager', password_hash=passwords.hash('long-password-123'),
                               nickname='审批人', role='ADMIN', enabled=True, session_epoch=0)
        agent = AdminAccount(id='ADM-read', username='refund-reader', password_hash=passwords.hash('long-password-456'),
                             nickname='坐席', role='AGENT', enabled=True, session_epoch=0)
        db.add_all([manager, agent])
        db.commit()
        manager_auth = {'Authorization': admin_security.issue_admin_token(manager)}
        agent_auth = {'Authorization': admin_security.issue_admin_token(agent)}
    root = '/api/ticket/after-sales'
    path = f'{root}/approvals/{approval_id}'
    assert client.get(root + '/approvals').status_code == 401
    assert client.get(root + '/summary', headers=agent_auth).json()['data'] == {'approvals': 1, 'requests': 0, 'invoices': 0}
    assert client.get(root + '/requests', headers=agent_auth).json()['data']['items'] == []
    assert client.get(root + '/invoices', headers=agent_auth).json()['data']['items'] == []
    rows = client.get(root + '/approvals', headers=agent_auth, params={'status': 'PENDING'}).json()['data']
    assert rows['total'] == 1 and rows['items'][0]['id'] == approval_id
    assert client.post(path + '/approve', headers=agent_auth, json={}).status_code == 403
    assert client.post(path + '/deny', headers=manager_auth, json={'note': ' '}).status_code == 400
    approved = client.post(path + '/approve', headers=manager_auth, json={'note': '已核对'})
    assert approved.status_code == 200
    assert approved.json()['data']['operator'] == 'ADM-refund'
    assert approved.json()['data']['executionStatus'] == 'EXECUTE_FAILED'
    assert client.post(path + '/approve', headers=manager_auth, json={}).status_code == 409
    assert client.post(path + '/confirm-execution', headers=agent_auth).status_code == 403
    recorded = client.post(path + '/confirm-execution', headers=manager_auth)
    assert recorded.status_code == 200 and recorded.json()['data']['executionStatus'] == 'EXECUTED'
    assert recorded.json()['data']['executionAttempts'] == 2
    assert client.post(path + '/confirm-execution', headers=manager_auth).status_code == 409
    assert client.post(path + '/sync', headers=manager_auth).status_code == 200
    user_view = client.get(f"/api/customer/user/sessions/{session['sessionId']}/refund-approvals", headers=headers(owner)).json()
    assert user_view['items'][0]['executionStatus'] == 'EXECUTED'
    with SessionLocal() as db:
        assert db.get(Order, '20260615001').status == 'SHIPPED'
        saved = db.get(ApprovalRequest, approval_id)
        assert saved.executed_by == 'ADM-refund' and saved.executed_at_ms > 0 and saved.write_back_status == 'NONE'


def test_manual_payment_fact_is_preserved_when_linked_order_is_missing(client):
    with SessionLocal() as db:
        manager = AdminAccount(id='ADM-link', username='refund-link', password_hash=passwords.hash('long-password-link'),
                               nickname='审批人', role='ADMIN', enabled=True, session_epoch=0)
        item = ApprovalRequest(id='AP-linked', type='REFUND', session_id='s-linked', order_id='order-linked',
                               reason='test', status='APPROVED', created_at_ms=1, refund_no='RF-linked',
                               execution_status='EXECUTE_FAILED', execution_attempts=1)
        db.add_all([manager, item])
        db.commit()
        auth = {'Authorization': admin_security.issue_admin_token(manager)}
    path = '/api/ticket/after-sales/approvals/AP-linked'
    recorded = client.post(path + '/confirm-execution', headers=auth)
    assert recorded.status_code == 200
    assert recorded.json()['data']['executionStatus'] == 'EXECUTED'
    assert recorded.json()['data']['writeBackStatus'] == 'PENDING'
    assert client.post(path + '/sync', headers=auth).status_code == 409
    with SessionLocal() as db:
        assert db.get(ApprovalRequest, 'AP-linked').execution_status == 'EXECUTED'


def test_after_sales_requests_and_invoices_follow_state_and_permissions(client):
    owner = signup(client, 'sales-request-owner')
    seed_order(owner['userId'], '20260616001')
    with SessionLocal() as db:
        manager = AdminAccount(id='ADM-sales', username='sales-manager', password_hash=passwords.hash('test-sales-password'),
                               nickname='处理人', role='ADMIN', enabled=True, session_epoch=0)
        agent = AdminAccount(id='ADM-sales-read', username='sales-reader', password_hash=passwords.hash('test-sales-reader'),
                             nickname='只读坐席', role='AGENT', enabled=True, session_epoch=0)
        direct = AfterSalesRequest(refund_no='RT-1', order_id='20260616001', type='RETURN', status='PENDING',
                                   reason='尺寸不合适', created_at_ms=10, handled_at_ms=0)
        linked = AfterSalesRequest(refund_no='RF-1', order_id='20260616001', type='REFUND', status='PENDING',
                                   reason='退款', created_at_ms=11, handled_at_ms=0)
        approval = ApprovalRequest(id='AP-linked-sales', type='REFUND', session_id='sales-session',
                                   order_id='20260616001', refund_no='RF-1', status='PENDING', created_at_ms=12)
        invoice = InvoiceRequest(order_id='20260616001', invoice_title='测试抬头', status='PENDING',
                                 created_at_ms=13, handled_at_ms=0)
        denied_invoice = InvoiceRequest(order_id='20260616001', invoice_title='另一抬头', status='PENDING',
                                        created_at_ms=14, handled_at_ms=0)
        db.add_all([manager, agent, direct, linked, approval, invoice, denied_invoice])
        db.commit()
        invoice_id, denied_id = invoice.id, denied_invoice.id
        auth = {'Authorization': admin_security.issue_admin_token(manager)}
        reader = {'Authorization': admin_security.issue_admin_token(agent)}
    root = '/api/ticket/after-sales'
    assert client.get(root + '/summary', headers=reader).json()['data'] == {'approvals': 1, 'requests': 1, 'invoices': 2}
    rows = client.get(root + '/requests', headers=reader, params={'type': 'REFUND'}).json()['data']
    assert rows['total'] == 1 and rows['items'][0]['approvalId'] == 'AP-linked-sales'
    assert client.post(root + '/requests/RT-1/approve', headers=reader, json={}).status_code == 403
    assert client.post(root + '/requests/RF-1/approve', headers=auth, json={}).status_code == 409
    assert client.post(root + '/approvals/AP-linked-sales/approve', headers=auth, json={}).status_code == 409
    assert client.post(root + '/requests/RT-1/deny', headers=auth, json={'note': ' '}).status_code == 400
    approved = client.post(root + '/requests/RT-1/approve', headers=auth, json={'note': '确认退货'})
    assert approved.status_code == 200 and approved.json()['data']['status'] == 'APPROVED'
    assert client.post(root + '/requests/RT-1/approve', headers=auth, json={}).status_code == 409
    completed = client.post(root + '/requests/RT-1/complete', headers=auth, json={'note': '已验收'})
    assert completed.json()['data']['status'] == 'COMPLETED'
    assert completed.json()['data']['operator'] == 'ADM-sales'
    assert client.post(f'{root}/invoices/{invoice_id}/issue', headers=reader, json={'invoiceNo': 'INV-1'}).status_code == 403
    assert client.post(f'{root}/invoices/{invoice_id}/issue', headers=auth, json={'invoiceNo': ' '}).status_code == 400
    issued = client.post(f'{root}/invoices/{invoice_id}/issue', headers=auth, json={'invoiceNo': 'INV-1'})
    assert issued.json()['data']['status'] == 'ISSUED' and issued.json()['data']['invoiceNo'] == 'INV-1'
    assert client.post(f'{root}/invoices/{invoice_id}/issue', headers=auth, json={'invoiceNo': 'INV-2'}).status_code == 409
    assert client.post(f'{root}/invoices/{denied_id}/reject', headers=auth, json={'note': ''}).status_code == 400
    assert client.post(f'{root}/invoices/{denied_id}/reject', headers=auth, json={'note': '资料不全'}).json()['data']['status'] == 'REJECTED'
    assert client.get(root + '/summary', headers=auth).json()['data'] == {'approvals': 1, 'requests': 0, 'invoices': 0}


def test_linked_refund_decisions_and_retryable_writeback(client, monkeypatch):
    owner = signup(client, 'linked-refund-owner')
    session = client.post('/api/customer/user/sessions', headers=headers(owner)).json()
    seed_order(owner['userId'], '20260617001')
    with SessionLocal() as db:
        manager = AdminAccount(id='ADM-linked', username='linked-manager', password_hash=passwords.hash('test-password-linked'),
                               nickname='审批人', role='ADMIN', enabled=True, session_epoch=0)
        db.add(manager)
        for i in range(1, 4):
            db.add(AfterSalesRequest(refund_no=f'RF-{i}', order_id='20260617001', type='REFUND',
                                     status='PENDING', reason='测试退款', created_at_ms=i, handled_at_ms=0))
            db.add(ApprovalRequest(id=f'AP-linked-{i}', type='REFUND', session_id=session['sessionId'],
                                   order_id='20260617001', refund_no=f'RF-{i}', reason='测试退款',
                                   status='PENDING', created_at_ms=i))
        db.commit()
        auth = {'Authorization': admin_security.issue_admin_token(manager)}
        db.add(ApprovalRequest(id='AP-duplicate', type='REFUND', session_id=session['sessionId'],
                               order_id='20260617001', refund_no='RF-1', status='PENDING', created_at_ms=9))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()
    root = '/api/ticket/after-sales'
    first = root + '/approvals/AP-linked-1'
    assert client.post(root + '/requests/RF-1/approve', headers=auth, json={}).status_code == 409
    approved = client.post(first + '/approve', headers=auth, json={'note': '核对通过'})
    assert approved.status_code == 200 and approved.json()['data']['executionStatus'] == 'EXECUTE_FAILED'
    with SessionLocal() as db:
        linked = db.get(AfterSalesRequest, 'RF-1')
        assert linked.status == 'APPROVED' and linked.operator == 'ADM-linked' and linked.handle_note == '核对通过'
    paid = client.post(first + '/confirm-execution', headers=auth)
    assert paid.json()['data']['executionStatus'] == 'EXECUTED' and paid.json()['data']['writeBackStatus'] == 'SYNCED'
    assert client.post(first + '/confirm-execution', headers=auth).status_code == 409
    assert client.post(first + '/sync', headers=auth).json()['data']['writeBackStatus'] == 'SYNCED'
    with SessionLocal() as db:
        assert db.get(AfterSalesRequest, 'RF-1').status == 'COMPLETED'
        assert db.get(Order, '20260617001').status == 'SHIPPED'
    second = root + '/approvals/AP-linked-2'
    assert client.post(second + '/deny', headers=auth, json={'note': '不符合条件'}).status_code == 200
    with SessionLocal() as db:
        assert db.get(AfterSalesRequest, 'RF-2').status == 'DENIED'
    third = root + '/approvals/AP-linked-3'
    assert client.post(third + '/approve', headers=auth, json={}).status_code == 200
    with monkeypatch.context() as patch:
        def writeback_failed(*_args):
            raise SQLAlchemyError('simulated writeback failure')
        patch.setattr(admin_after_sales, 'sync_linked', writeback_failed)
        pending = client.post(third + '/confirm-execution', headers=auth)
    assert pending.status_code == 200
    assert pending.json()['data']['executionStatus'] == 'EXECUTED'
    assert pending.json()['data']['writeBackStatus'] == 'PENDING'
    assert client.get(root + '/approvals', headers=auth, params={'status': 'WRITE_BACK_PENDING'}).json()['data']['total'] == 1
    assert client.post(third + '/confirm-execution', headers=auth).status_code == 409
    synced = client.post(third + '/sync', headers=auth)
    assert synced.status_code == 200 and synced.json()['data']['writeBackStatus'] == 'SYNCED'
    with SessionLocal() as db:
        assert db.get(AfterSalesRequest, 'RF-3').status == 'COMPLETED'


def test_linked_refund_conflicting_state_leaves_approval_undecided(client):
    owner = signup(client, 'linked-conflict-owner')
    session = client.post('/api/customer/user/sessions', headers=headers(owner)).json()
    seed_order(owner['userId'], '20260617002')
    with SessionLocal() as db:
        manager = AdminAccount(id='ADM-conflict', username='linked-conflict', password_hash=passwords.hash('test-password-conflict'),
                               nickname='审批人', role='ADMIN', enabled=True, session_epoch=0)
        db.add_all([manager, AfterSalesRequest(refund_no='RF-conflict', order_id='20260617002', type='REFUND',
                    status='COMPLETED', created_at_ms=1, handled_at_ms=0),
                    ApprovalRequest(id='AP-conflict', type='REFUND', session_id=session['sessionId'],
                    order_id='20260617002', refund_no='RF-conflict', status='PENDING', created_at_ms=1)])
        db.commit()
        auth = {'Authorization': admin_security.issue_admin_token(manager)}
    path = '/api/ticket/after-sales/approvals/AP-conflict/approve'
    assert client.post(path, headers=auth, json={}).status_code == 409
    with SessionLocal() as db:
        assert db.get(ApprovalRequest, 'AP-conflict').status == 'PENDING'
        assert db.get(AfterSalesRequest, 'RF-conflict').status == 'COMPLETED'


def test_support_refund_rejects_foreign_order_and_records_denial(client):
    owner = signup(client, 'approval-session-owner')
    outsider = signup(client, 'approval-order-owner')
    session = client.post('/api/customer/user/sessions', headers=headers(owner)).json()
    seed_order(outsider['userId'], '20260613002')
    approval_id = 'AP-foreign'
    with SessionLocal() as db:
        db.add(ApprovalRequest(id=approval_id, type='REFUND', session_id=session['sessionId'],
                               order_id='20260613002', reason='原因', created_at_ms=1, status='PENDING'))
        db.commit()
    path = f'/api/support/refund-approvals/{approval_id}'
    auth = {'X-Support-Token': os.environ['SUPPORT_TOKEN']}
    assert client.post(path + '/approve', headers=auth, json={}).status_code == 409
    denied = client.post(path + '/deny', headers=auth, json={'note': '订单不属于该用户'})
    assert denied.status_code == 200
    assert denied.json()['status'] == 'DENIED'
    assert denied.json()['decisionNote'] == '订单不属于该用户'
    assert client.post(path + '/deny', headers=auth, json={'note': '重复'}).status_code == 409
    assert client.post('/api/support/refund-approvals/missing/deny', headers=auth, json={'note': 'x'}).status_code == 404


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




def test_refund_approvals_auth_pagination_and_session_scope(client):
    owner = signup(client, 'refund-owner')
    outsider = signup(client, 'refund-outsider')
    session = client.post('/api/customer/user/sessions', headers=headers(owner)).json()
    path = f"/api/customer/user/sessions/{session['sessionId']}/refund-approvals"

    assert client.get(path).status_code == 401
    for params in ({'page': 0}, {'page': -1}, {'size': 0}, {'size': 51}):
        invalid = client.get(path, headers=headers(outsider), params=params)
        assert invalid.status_code == 400
        assert invalid.json()['message'] == 'invalid pagination'
    assert client.get(path, headers=headers(outsider)).status_code == 404

    response = client.get(path, headers=headers(owner))
    assert response.status_code == 200
    assert response.headers['cache-control'] == 'no-store'
    assert response.json() == {'total': 0, 'items': []}
    assert client.get(path, headers=headers(owner), params={'page': 1, 'size': 50}).status_code == 200


def test_refund_form_multiturn_collects_and_creates_pending_approval(client, monkeypatch):
    timestamp = 1_900_000_000_000
    monkeypatch.setattr(customer, 'now_ms', lambda: timestamp)
    owner = signup(client, 'refund-form-owner')
    seed_order(owner['userId'], '20260613001')
    session_id = client.post('/api/customer/user/sessions', headers=headers(owner)).json()['sessionId']

    first = submit_refund(client, session_id, '我要退款', owner)
    assert first.status_code == 200
    assert first.json() == {'sessionId': session_id, 'complete': False,
                            'nextPrompt': '请提供需要退款的订单号。', 'collected': {}}

    # 追问订单号期间仍未给出订单号：不推进，继续追问订单号。
    retry = submit_refund(client, session_id, '我找不到订单号', owner)
    assert retry.status_code == 200
    assert retry.json() == {'sessionId': session_id, 'complete': False,
                            'nextPrompt': '请提供需要退款的订单号。', 'collected': {}}

    second = submit_refund(client, session_id, '订单号是 20260613001，谢谢', owner)
    assert second.status_code == 200
    assert second.json() == {
        'sessionId': session_id, 'complete': False,
        'nextPrompt': '请简要说明退款原因（如：质量问题 / 七天无理由 / 拍错了）。',
        'collected': {'orderId': '20260613001'},
    }

    third = submit_refund(client, session_id, '  质量问题  ', owner)
    assert third.status_code == 200
    completed = third.json()
    approval_id = completed['approvalId']
    assert completed == {
        'sessionId': session_id, 'complete': True,
        'collected': {'orderId': '20260613001', 'reason': '质量问题'},
        'approvalId': approval_id,
        'message': f'信息已收齐，已生成待人工审批退款单 {approval_id}。审批通过不代表退款到账，请以办理进度为准。',
    }
    assert approval_id.startswith('AP-')

    with SessionLocal() as db:
        approval = db.get(ApprovalRequest, approval_id)
        assert approval.type == 'REFUND'
        assert approval.session_id == session_id
        assert approval.order_id == '20260613001'
        assert approval.amount is None
        assert approval.reason == '质量问题'
        assert approval.refund_no is None
        assert approval.created_at_ms == timestamp
        assert approval.status == 'PENDING'
        assert approval.decided_at_ms == 0
        assert approval.execution_status == 'NOT_APPLICABLE'
        assert db.get(SlotFillingProgress, f'{session_id}:refund') is None

    catalog = client.get(f'/api/customer/user/sessions/{session_id}/refund-approvals', headers=headers(owner))
    assert catalog.status_code == 200
    assert catalog.json() == {'total': 1, 'items': [{
        'id': approval_id, 'orderId': '20260613001', 'amount': None, 'approvalStatus': 'PENDING',
        'executionStatus': 'NOT_APPLICABLE', 'createdAtMs': timestamp, 'decidedAtMs': 0,
    }]}

    # 完成后进度已清理：再次提交从订单号重新开始收集。
    restarted = submit_refund(client, session_id, '我还要退款', owner)
    assert restarted.json() == {'sessionId': session_id, 'complete': False,
                               'nextPrompt': '请提供需要退款的订单号。', 'collected': {}}


def test_refund_form_extracts_order_id_from_first_turn_and_supports_gmloc(client):
    numeric = submit_refund(client, 'refund-first-numeric', '订单 20260613001 我要退款')
    assert numeric.status_code == 200
    assert numeric.json()['complete'] is False
    assert numeric.json()['collected'] == {'orderId': '20260613001'}
    assert numeric.json()['nextPrompt'].startswith('请简要说明退款原因')
    completed = submit_refund(client, 'refund-first-numeric', '七天无理由')
    assert completed.json()['complete'] is True
    assert completed.json()['collected'] == {'orderId': '20260613001', 'reason': '七天无理由'}

    gmloc = submit_refund(client, 'refund-gmloc', 'GMLOC20260613 要退款')
    assert gmloc.status_code == 200
    assert gmloc.json()['complete'] is False
    assert gmloc.json()['collected'] == {'orderId': 'GMLOC20260613'}

    # 少于 6 位数字不视为订单号。
    short_number = submit_refund(client, 'refund-short-number', '订单 12345 退款')
    assert short_number.status_code == 200
    assert short_number.json()['collected'] == {}


def test_refund_form_generates_session_id_when_missing_or_blank(client):
    for payload in ({'message': '我要退款'}, {'sessionId': '', 'message': '我要退款'},
                    {'sessionId': '   ', 'message': '我要退款'}):
        response = client.post('/api/customer/forms/refund', json=payload)
        assert response.status_code == 200
        generated = response.json()['sessionId']
        assert re.fullmatch(r'refund-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}', generated)
        assert response.json()['complete'] is False


def test_refund_form_keeps_progress_per_session(client):
    first = submit_refund(client, 'refund-isolated-a', '我要退款')
    second = submit_refund(client, 'refund-isolated-b', '订单 20260613001 退款')
    assert first.json()['collected'] == {}
    assert second.json()['collected'] == {'orderId': '20260613001'}

    resumed = submit_refund(client, 'refund-isolated-a', '20260613002')
    assert resumed.json()['collected'] == {'orderId': '20260613002'}
    assert resumed.json()['nextPrompt'].startswith('请简要说明退款原因')


def test_refund_form_validation_rejects_blank_and_oversized_input(client):
    for payload in ({'message': ''}, {'message': '   '}, {}):
        response = client.post('/api/customer/forms/refund', json=payload)
        assert response.status_code == 400
        assert response.json()['message'] == 'message 不能为空'
    oversized = client.post('/api/customer/forms/refund',
                            json={'sessionId': 'refund-oversized', 'message': '退' * 4001})
    assert oversized.status_code in (400, 422)
    oversized_session = client.post('/api/customer/forms/refund',
                                    json={'sessionId': 's' * 129, 'message': '我要退款'})
    assert oversized_session.status_code in (400, 422)
    with SessionLocal() as db:
        assert db.get(SlotFillingProgress, 'refund-oversized:refund') is None


def test_refund_approval_catalog_filters_owner_session_and_pages(client):
    owner = signup(client, 'refund-catalog-owner')
    outsider = signup(client, 'refund-catalog-outsider')
    owner_session = client.post('/api/customer/user/sessions', headers=headers(owner)).json()['sessionId']
    outsider_session = client.post('/api/customer/user/sessions', headers=headers(outsider)).json()['sessionId']
    seed_order(owner['userId'], '20260613001')
    seed_order(owner['userId'], '20260613002', amount='39.50')
    seed_order(outsider['userId'], '20260613003')

    with SessionLocal() as db:
        db.add_all([
            ApprovalRequest(id='AP-a', type='REFUND', session_id=owner_session, order_id='20260613001',
                            reason='质量问题', created_at_ms=1000, status='PENDING', decided_at_ms=0,
                            execution_status='NOT_APPLICABLE', execution_attempts=0),
            ApprovalRequest(id='AP-b', type='REFUND', session_id=owner_session, order_id='20260613002',
                            amount='39.50', reason='拍错了', created_at_ms=2000, status='APPROVED',
                            operator='agent-1', decided_at_ms=2500, execution_status='NOT_APPLICABLE',
                            execution_attempts=0),
            ApprovalRequest(id='AP-c', type='REFUND', session_id=owner_session, order_id='20260613002',
                            reason='同毫秒按 id 倒序', created_at_ms=2000, status='PENDING', decided_at_ms=0,
                            execution_status='NOT_APPLICABLE', execution_attempts=0),
            # 他人订单、不存在的订单、非 REFUND 类型、其他会话的审批单都不可见。
            ApprovalRequest(id='AP-outsider-order', type='REFUND', session_id=owner_session,
                            order_id='20260613003', reason='他人订单', created_at_ms=3000, status='PENDING',
                            decided_at_ms=0, execution_status='NOT_APPLICABLE', execution_attempts=0),
            ApprovalRequest(id='AP-missing-order', type='REFUND', session_id=owner_session,
                            order_id='20260613999', reason='订单不存在', created_at_ms=3000, status='PENDING',
                            decided_at_ms=0, execution_status='NOT_APPLICABLE', execution_attempts=0),
            ApprovalRequest(id='AP-transfer', type='TRANSFER_HUMAN', session_id=owner_session,
                            order_id='20260613001', reason='转人工', created_at_ms=3000, status='PENDING',
                            decided_at_ms=0, execution_status='NOT_APPLICABLE', execution_attempts=0),
            ApprovalRequest(id='AP-other-session', type='REFUND', session_id='refund-other-session',
                            order_id='20260613001', reason='其他会话', created_at_ms=3000, status='PENDING',
                            decided_at_ms=0, execution_status='NOT_APPLICABLE', execution_attempts=0),
            ApprovalRequest(id='AP-outsider-session', type='REFUND', session_id=outsider_session,
                            order_id='20260613003', reason='他人会话', created_at_ms=3000, status='PENDING',
                            decided_at_ms=0, execution_status='NOT_APPLICABLE', execution_attempts=0),
        ])
        db.commit()

    path = f'/api/customer/user/sessions/{owner_session}/refund-approvals'
    first_page = client.get(path, headers=headers(owner), params={'page': 1, 'size': 2})
    assert first_page.status_code == 200
    assert first_page.headers['cache-control'] == 'no-store'
    assert first_page.json() == {'total': 3, 'items': [
        {'id': 'AP-c', 'orderId': '20260613002', 'amount': None, 'approvalStatus': 'PENDING',
         'executionStatus': 'NOT_APPLICABLE', 'createdAtMs': 2000, 'decidedAtMs': 0},
        {'id': 'AP-b', 'orderId': '20260613002', 'amount': '39.50', 'approvalStatus': 'APPROVED',
         'executionStatus': 'NOT_APPLICABLE', 'createdAtMs': 2000, 'decidedAtMs': 2500},
    ]}
    second_page = client.get(path, headers=headers(owner), params={'page': 2, 'size': 2})
    assert second_page.status_code == 200
    assert second_page.json() == {'total': 3, 'items': [
        {'id': 'AP-a', 'orderId': '20260613001', 'amount': None, 'approvalStatus': 'PENDING',
         'executionStatus': 'NOT_APPLICABLE', 'createdAtMs': 1000, 'decidedAtMs': 0},
    ]}
    assert client.get(path, headers=headers(owner), params={'page': 3, 'size': 2}).json() == {'total': 3, 'items': []}
    outsider_path = f'/api/customer/user/sessions/{outsider_session}/refund-approvals'
    assert client.get(outsider_path, headers=headers(owner)).status_code == 404


def test_quota_requires_auth_and_returns_unlimited_snapshot(client):
    path = '/api/customer/user/quota'
    assert client.get(path).status_code == 401
    user = signup(client, 'quota-user')
    response = client.get(path, headers=headers(user))
    assert response.status_code == 200
    assert response.json() == {
        'levelCode': None,
        'windowSeconds': 0,
        'tokenUsed': 0,
        'tokenLimit': 0,
        'tokenRemaining': -1,
        'requestUsed': 0,
        'requestLimit': 0,
        'requestRemaining': -1,
        'limited': False,
    }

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


def test_support_hold_resume_transfer_events_and_overview(client):
    user = signup(client, 'support-transitions')
    session = client.post('/api/customer/user/sessions', headers=headers(user)).json()
    ticket_id = session['ticketId']
    path = f'/api/support/tickets/{ticket_id}'
    auth = {'X-Support-Token': os.environ['SUPPORT_TOKEN']}
    assert client.get('/api/support/overview').status_code == 401
    assert client.post(path + '/hold').status_code == 401
    assert client.post(path + '/hold', headers=auth).status_code == 409
    assert client.post('/api/support/tickets/missing/hold', headers=auth).status_code == 404
    assert client.post(f'/api/customer/user/tickets/{ticket_id}/handoff', headers=headers(user), json={'reason': '咨询'}).status_code == 200
    assert client.get('/api/support/overview', headers=auth).json()['waiting'] == 1
    with client.websocket_connect('/ws/user?token=' + user['token']) as ws:
        assert client.post(path + '/claim', headers=auth).json()['status'] == 'PROCESSING'
        assert ws.receive_json()['data']['eventType'] == 'CLAIM'
        assert client.post(path + '/hold', headers=auth).json()['status'] == 'ON_HOLD'
        event = ws.receive_json()['data']
        assert (event['eventType'], event['fromStatus'], event['toStatus']) == ('HOLD', 'PROCESSING', 'ON_HOLD')
        assert client.get('/api/support/overview', headers=auth).json()['onHold'] == 1
        assert client.get('/api/support/tickets', headers=auth).json()[0]['status'] == 'ON_HOLD'
        assert client.post(path + '/hold', headers=auth).status_code == 409
        assert client.post(path + '/reply', headers=auth, json={'content': '回复'}).status_code == 200
        assert ws.receive_json()['data']['content'] == '回复'
        assert client.post(path + '/resume', headers=auth).json()['status'] == 'PROCESSING'
        assert ws.receive_json()['data']['eventType'] == 'RESUME'
        returned = client.post(path + '/transfer', headers=auth)
        assert returned.json()['status'] == 'WAITING_AGENT'
        assert returned.json()['assignee'] is None
        assert ws.receive_json()['data']['eventType'] == 'TRANSFER'
        assert client.post(path + '/transfer', headers=auth).status_code == 409
    detail = client.get(path, headers=auth).json()
    assert [event['eventType'] for event in detail['events']] == ['CREATE', 'REQUEST_HANDOFF', 'CLAIM', 'HOLD', 'RESUME', 'TRANSFER']
    assert client.get('/api/support/overview', headers=auth).json()['waiting'] == 1


def test_support_messages_default_to_latest_and_page_older(client):
    user = signup(client, 'support-message-pages')
    session = client.post('/api/customer/user/sessions', headers=headers(user)).json()
    with SessionLocal() as db:
        db.add_all([Message(message_id=f'page-{i}', session_id=session['sessionId'], ticket_id=session['ticketId'],
                            sender_type='USER', sender_id=user['userId'], content=f'消息{i}', created_at_ms=i)
                    for i in range(205)])
        db.commit()
    path = f"/api/support/tickets/{session['ticketId']}/messages"
    auth = {'X-Support-Token': os.environ['SUPPORT_TOKEN']}
    latest = client.get(path, headers=auth).json()
    assert len(latest) == 50 and latest[0]['content'] == '消息155' and latest[-1]['content'] == '消息204'
    previous = client.get(path, headers=auth, params={'beforeId': latest[0]['id'], 'limit': 50}).json()
    assert len(previous) == 50 and previous[0]['content'] == '消息105' and previous[-1]['content'] == '消息154'
    assert client.get(path, headers=auth, params={'beforeId': 0}).status_code == 422
    assert client.get(path, headers=auth, params={'limit': 201}).status_code == 422


def test_support_reply_receipt_and_idempotent_retry(client):
    user = signup(client, 'support-reply-receipt')
    session = client.post('/api/customer/user/sessions', headers=headers(user)).json()
    ticket_id = session['ticketId']
    path = f'/api/support/tickets/{ticket_id}'
    auth = {'X-Support-Token': os.environ['SUPPORT_TOKEN']}
    assert client.post(f'/api/customer/user/tickets/{ticket_id}/handoff', headers=headers(user), json={}).status_code == 200
    assert client.post(path + '/claim', headers=auth).status_code == 200
    receipt_path = path + '/receipts/reply-123'
    assert client.get(receipt_path).status_code == 401
    assert client.get(receipt_path, headers=auth).json() == {'clientMsgId': 'reply-123', 'message': None}
    payload = {'clientMsgId': 'reply-123', 'content': '您好，请提供订单号'}
    first = client.post(path + '/reply', headers=auth, json=payload)
    assert first.status_code == 200
    assert first.json()['clientMsgId'] == 'reply-123'
    assert client.post(path + '/reply', headers=auth, json=payload).json() == first.json()
    assert client.get(receipt_path, headers=auth).json()['message'] == first.json()
    assert client.post(path + '/reply', headers=auth, json={'clientMsgId': 'reply-123', 'content': '不同内容'}).status_code == 409
    assert client.post(path + '/reply', headers=auth, json={'clientMsgId': ' ', 'content': '内容'}).status_code == 400
    assert client.post(path + '/resolve', headers=auth).status_code == 200
    assert client.post(path + '/reply', headers=auth, json=payload).json() == first.json()
    assert client.post(path + '/reply', headers=auth, json={'clientMsgId': 'reply-new', 'content': '新回复'}).status_code == 409
    assert len(client.get(path + '/messages', headers=auth).json()) == 1


def test_support_reply_rejects_user_message_identifier_collision(client):
    user = signup(client, 'support-reply-collision')
    session = client.post('/api/customer/user/sessions', headers=headers(user)).json()
    chat_exchange(client, user, session['sessionId'], 'shared-message-id')
    ticket_id = session['ticketId']
    auth = {'X-Support-Token': os.environ['SUPPORT_TOKEN']}
    assert client.post(f'/api/customer/user/tickets/{ticket_id}/handoff', headers=headers(user), json={}).status_code == 200
    assert client.post(f'/api/support/tickets/{ticket_id}/claim', headers=auth).status_code == 200
    path = f'/api/support/tickets/{ticket_id}'
    assert client.get(path + '/receipts/shared-message-id', headers=auth).json()['message'] is None
    assert client.post(path + '/reply', headers=auth, json={'clientMsgId': 'shared-message-id', 'content': '你好'}).status_code == 409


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


def test_csat_invite_on_confirm_submit_and_scope(client):
    owner = signup(client, 'csat-confirm-owner')
    outsider = signup(client, 'csat-confirm-outsider')
    session = client.post('/api/customer/user/sessions', headers=headers(owner)).json()
    session_id = session['sessionId']
    ticket_id = session['ticketId']
    path = f'/api/customer/csat/{session_id}'

    assert client.get(path).status_code == 401
    assert client.get(path, headers=headers(owner)).status_code == 404
    assert client.get(path, headers=headers(outsider)).status_code == 404

    assert client.post(f'/api/customer/user/tickets/{ticket_id}/handoff', headers=headers(owner),
                       json={'reason': '需要人工'}).status_code == 200
    assert client.get(path, headers=headers(owner)).status_code == 404

    support_headers = {'X-Support-Token': os.environ['SUPPORT_TOKEN']}
    assert client.post(f'/api/support/tickets/{ticket_id}/claim', headers=support_headers).status_code == 200
    assert client.post(f'/api/support/tickets/{ticket_id}/resolve', headers=support_headers).status_code == 200
    # 人工结案只到 WAITING_CONFIRM，用户确认后进入 RESOLVED 才发邀请。
    assert client.get(path, headers=headers(owner)).status_code == 404

    assert client.post(f'/api/customer/user/tickets/{ticket_id}/confirm', headers=headers(owner)).status_code == 200
    invited = client.get(path, headers=headers(owner))
    assert invited.status_code == 200
    invited_body = invited.json()
    assert invited_body['sessionId'] == session_id
    assert invited_body['scopeId'] == 'default'
    assert invited_body['score'] is None
    assert invited_body['comment'] is None
    assert invited_body['invitedAtMs'] > 0
    assert invited_body['submittedAtMs'] == 0
    assert invited_body['answered'] is False
    assert invited_body['satisfied'] is False
    assert client.get(path, headers=headers(outsider)).status_code == 404

    high = client.post(path, headers=headers(owner), params={'score': 5, 'comment': '非常满意'})
    assert high.status_code == 200
    high_body = high.json()
    assert high_body['score'] == 5
    assert high_body['comment'] == '非常满意'
    assert high_body['invitedAtMs'] == invited_body['invitedAtMs']
    assert high_body['submittedAtMs'] >= invited_body['invitedAtMs']
    assert high_body['answered'] is True
    assert high_body['satisfied'] is True

    mid = client.post(path, headers=headers(owner), params={'score': 3, 'comment': '一般'})
    assert mid.status_code == 200
    assert mid.json()['score'] == 3
    assert mid.json()['answered'] is True
    assert mid.json()['satisfied'] is False
    assert mid.json()['invitedAtMs'] == invited_body['invitedAtMs']

    boundary = client.post(path, headers=headers(owner), params={'score': 4})
    assert boundary.status_code == 200
    assert boundary.json()['satisfied'] is True
    assert client.get(path, headers=headers(owner)).json() == boundary.json()
    assert client.post(path, headers=headers(outsider), params={'score': 5}).status_code == 404


def test_csat_direct_submit_and_validation(client):
    owner = signup(client, 'csat-direct-owner')
    outsider = signup(client, 'csat-direct-outsider')
    session = client.post('/api/customer/user/sessions', headers=headers(owner)).json()
    path = f"/api/customer/csat/{session['sessionId']}"

    submitted = client.post(path, headers=headers(owner), params={'score': 2, 'comment': '还没解决'})
    assert submitted.status_code == 200
    body = submitted.json()
    assert body['score'] == 2
    assert body['comment'] == '还没解决'
    assert body['invitedAtMs'] > 0
    assert body['submittedAtMs'] >= body['invitedAtMs']
    assert body['answered'] is True
    assert body['satisfied'] is False

    for bad_score in (0, 6):
        response = client.post(path, headers=headers(owner), params={'score': bad_score})
        assert response.status_code == 400
        assert response.json()['message'] == '评分必须为 1-5'
    assert client.post(path, headers=headers(owner)).status_code == 422
    assert client.get(path, headers=headers(owner)).json() == body
    assert client.get(path, headers=headers(outsider)).status_code == 404
    assert client.post(path, headers=headers(outsider), params={'score': 5}).status_code == 404


def test_csat_close_reopen_is_idempotent_and_force_close_invites(client):
    owner = signup(client, 'csat-close-owner')
    first = client.post('/api/customer/user/sessions', headers=headers(owner)).json()
    first_path = f"/api/customer/csat/{first['sessionId']}"

    assert client.post(f"/api/customer/user/tickets/{first['ticketId']}/close", headers=headers(owner)).status_code == 200
    invited = client.get(first_path, headers=headers(owner))
    assert invited.status_code == 200
    assert invited.json()['answered'] is False

    scored = client.post(first_path, headers=headers(owner), params={'score': 5}).json()
    assert client.post(f"/api/customer/user/tickets/{first['ticketId']}/reopen", headers=headers(owner),
                       json={'reason': '继续咨询'}).status_code == 200
    after_reopen = client.get(first_path, headers=headers(owner)).json()
    assert after_reopen['score'] == 5
    assert after_reopen['invitedAtMs'] == scored['invitedAtMs']

    assert client.post(f"/api/customer/user/tickets/{first['ticketId']}/close", headers=headers(owner)).status_code == 200
    after_reclose = client.get(first_path, headers=headers(owner)).json()
    assert after_reclose['score'] == 5
    assert after_reclose['invitedAtMs'] == scored['invitedAtMs']
    assert after_reclose['submittedAtMs'] == scored['submittedAtMs']

    second = client.post('/api/customer/user/sessions', headers=headers(owner)).json()
    second_path = f"/api/customer/csat/{second['sessionId']}"
    assert client.post(f"/api/customer/user/tickets/{second['ticketId']}/handoff", headers=headers(owner),
                       json={'reason': '需要人工'}).status_code == 200
    assert client.get(second_path, headers=headers(owner)).status_code == 404
    assert client.post(f"/api/customer/user/tickets/{second['ticketId']}/close", headers=headers(owner),
                       json={'force': True}).status_code == 200
    forced = client.get(second_path, headers=headers(owner))
    assert forced.status_code == 200
    assert forced.json()['scopeId'] == 'default'
    assert forced.json()['answered'] is False


def test_csat_summary_aggregates_scopes_and_window(client, monkeypatch):
    client.headers.update({'X-Support-Token': os.environ['SUPPORT_TOKEN']})
    now = 2_000_000_000_000
    day = 24 * 60 * 60 * 1000
    monkeypatch.setattr(customer, 'now_ms', lambda: now)

    empty = client.get('/api/customer/csat/summary')
    assert empty.status_code == 200
    assert empty.json() == {
        'invited': 0,
        'answered': 0,
        'satisfied': 0,
        'totalScore': 0,
        'csat': 0.0,
        'responseRate': 0.0,
        'averageScore': 0.0,
    }

    with SessionLocal() as db:
        db.add_all([
            CsatSurvey(session_id='csat-summary-unanswered', scope_id='default', score=None,
                       invited_at_ms=now - 1_000, submitted_at_ms=0),
            CsatSurvey(session_id='csat-summary-high', scope_id='default', score=5,
                       invited_at_ms=now - 2 * day, submitted_at_ms=now - day),
            CsatSurvey(session_id='csat-summary-mid', scope_id='default', score=3,
                       invited_at_ms=now - 3 * day, submitted_at_ms=now - day),
            CsatSurvey(session_id='csat-summary-too-old', scope_id='default', score=4,
                       invited_at_ms=now - 7 * day - 1, submitted_at_ms=now - day),
            CsatSurvey(session_id='csat-summary-end-boundary', scope_id='default', score=1,
                       invited_at_ms=now, submitted_at_ms=now),
            CsatSurvey(session_id='csat-summary-other', scope_id='other', score=5,
                       invited_at_ms=now - day, submitted_at_ms=now - day),
            CsatSurvey(session_id='csat-summary-no-answer', scope_id='unanswered', score=None,
                       invited_at_ms=now - day, submitted_at_ms=0),
        ])
        db.commit()

    default_summary = client.get(
        '/api/customer/csat/summary',
        params={'scopeId': 'default', 'windowStartMs': now - 7 * day, 'windowEndMs': now},
    )
    assert default_summary.status_code == 200
    assert default_summary.json() == {
        'invited': 3,
        'answered': 2,
        'satisfied': 1,
        'totalScore': 8,
        'csat': 0.5,
        'responseRate': 2 / 3,
        'averageScore': 4.0,
    }

    # 缺少分区或只有空白时，都按 default 分区汇总。
    whitespace_scope = client.get(
        '/api/customer/csat/summary',
        params={'scopeId': '   ', 'windowStartMs': now - 7 * day, 'windowEndMs': now},
    )
    assert whitespace_scope.status_code == 200
    assert whitespace_scope.json() == default_summary.json()

    other_summary = client.get(
        '/api/customer/csat/summary',
        params={'scopeId': 'other', 'windowStartMs': now - 7 * day, 'windowEndMs': now},
    )
    assert other_summary.status_code == 200
    assert other_summary.json() == {
        'invited': 1,
        'answered': 1,
        'satisfied': 1,
        'totalScore': 5,
        'csat': 1.0,
        'responseRate': 1.0,
        'averageScore': 5.0,
    }

    # 左闭右开边界：startMs 包含，endMs 排除。
    bounded = client.get(
        '/api/customer/csat/summary',
        params={'scopeId': 'default', 'windowStartMs': now - 3 * day, 'windowEndMs': now - day},
    )
    assert bounded.status_code == 200
    assert bounded.json()['invited'] == 2
    assert bounded.json()['answered'] == 2
    assert bounded.json()['csat'] == 0.5
    assert bounded.json()['responseRate'] == 1.0

    unanswered = client.get(
        '/api/customer/csat/summary',
        params={'scopeId': 'unanswered', 'windowStartMs': now - 7 * day, 'windowEndMs': now},
    )
    assert unanswered.status_code == 200
    assert unanswered.json() == {
        'invited': 1,
        'answered': 0,
        'satisfied': 0,
        'totalScore': 0,
        'csat': 0.0,
        'responseRate': 0.0,
        'averageScore': 0.0,
    }


def test_csat_summary_uses_default_seven_day_window_and_end_overrides_start(client, monkeypatch):
    client.headers.update({'X-Support-Token': os.environ['SUPPORT_TOKEN']})
    now = 2_000_000_000_000
    day = 24 * 60 * 60 * 1000
    monkeypatch.setattr(customer, 'now_ms', lambda: now)

    with SessionLocal() as db:
        db.add_all([
            CsatSurvey(session_id='csat-window-at-start', scope_id='default', score=4,
                       invited_at_ms=now - 7 * day, submitted_at_ms=now),
            CsatSurvey(session_id='csat-window-earlier', scope_id='default', score=3,
                       invited_at_ms=now - 10 * day, submitted_at_ms=now),
            CsatSurvey(session_id='csat-window-too-old', scope_id='default', score=1,
                       invited_at_ms=now - 16 * day, submitted_at_ms=now),
            CsatSurvey(session_id='csat-window-at-end', scope_id='default', score=2,
                       invited_at_ms=now, submitted_at_ms=now),
        ])
        db.commit()

    default = client.get('/api/customer/csat/summary', params={'scopeId': 'default'})
    assert default.status_code == 200
    assert default.json() == {
        'invited': 1,
        'answered': 1,
        'satisfied': 1,
        'totalScore': 4,
        'csat': 1.0,
        'responseRate': 1.0,
        'averageScore': 4.0,
    }

    # 只传 windowEndMs 时，默认窗口仍以该结束时间向前推 7 天。
    shifted_end = client.get(
        '/api/customer/csat/summary',
        params={'scopeId': 'default', 'windowEndMs': now - 7 * day + 1},
    )
    assert shifted_end.status_code == 200
    assert shifted_end.json()['invited'] == 2
    assert shifted_end.json()['answered'] == 2
    assert shifted_end.json()['satisfied'] == 1
    assert shifted_end.json()['totalScore'] == 7
    assert shifted_end.json()['averageScore'] == 3.5


def test_feedback_upsert_and_session_scope(client):
    owner = signup(client, 'feedback-owner')
    outsider = signup(client, 'feedback-outsider')
    session = client.post('/api/customer/user/sessions', headers=headers(owner)).json()
    other_session = client.post('/api/customer/user/sessions', headers=headers(outsider)).json()
    _, bot_message_id = chat_exchange(client, owner, session['sessionId'], 'feedback-msg-1')
    _, outsider_message_id = chat_exchange(client, outsider, other_session['sessionId'], 'feedback-msg-2')

    path = '/api/customer/feedback'
    # 未登录、非本人会话、跨会话/跨用户消息均被拒绝
    assert client.post(path, json={'sessionId': session['sessionId'], 'messageId': bot_message_id, 'type': 'UP'}).status_code == 401
    assert client.post(path, headers=headers(outsider),
                       json={'sessionId': session['sessionId'], 'messageId': bot_message_id, 'type': 'UP'}).status_code == 404
    assert client.post(path, headers=headers(owner),
                       json={'sessionId': session['sessionId'], 'messageId': 'MSG-not-exists', 'type': 'UP'}).status_code == 404
    assert client.post(path, headers=headers(owner),
                       json={'sessionId': session['sessionId'], 'messageId': outsider_message_id, 'type': 'UP'}).status_code == 404

    up = client.post(path, headers=headers(owner),
                     json={'sessionId': session['sessionId'], 'messageId': bot_message_id, 'type': 'UP', 'comment': '答得清楚'})
    assert up.status_code == 200
    assert up.json()['messageId'] == bot_message_id
    assert up.json()['sessionId'] == session['sessionId']
    assert up.json()['type'] == 'UP'
    assert up.json()['comment'] == '答得清楚'
    assert up.json()['createdAtMs'] > 0

    # 同一 messageId 重复提交按最新一次覆盖（允许改主意）
    down = client.post(path, headers=headers(owner),
                       json={'sessionId': session['sessionId'], 'messageId': bot_message_id, 'type': 'DOWN'})
    assert down.status_code == 200
    assert down.json()['type'] == 'DOWN'
    assert down.json()['comment'] is None
    assert down.json()['createdAtMs'] >= up.json()['createdAtMs']

    listed = client.get(path, headers=headers(owner), params={'sessionId': session['sessionId']})
    assert listed.status_code == 200
    assert listed.json() == [down.json()]
    assert client.get(path, headers=headers(outsider), params={'sessionId': session['sessionId']}).status_code == 404

    detail = client.get(path + '/' + bot_message_id, headers=headers(owner))
    assert detail.status_code == 200
    assert detail.json() == down.json()
    assert client.get(path + '/' + bot_message_id, headers=headers(outsider)).status_code == 404
    assert client.get(path + '/MSG-not-exists', headers=headers(owner)).status_code == 404


def test_feedback_validation_rejects_bad_payload(client):
    user = signup(client, 'feedback-validation')
    session = client.post('/api/customer/user/sessions', headers=headers(user)).json()
    _, bot_message_id = chat_exchange(client, user, session['sessionId'], 'feedback-msg-3')
    path = '/api/customer/feedback'
    base = {'sessionId': session['sessionId'], 'messageId': bot_message_id}

    assert client.post(path, headers=headers(user), json={**base, 'type': 'SIDEWAYS'}).status_code == 400
    assert client.post(path, headers=headers(user), json={**base, 'type': 'UP', 'sessionId': '   '}).status_code == 400
    assert client.post(path, headers=headers(user), json={**base, 'type': 'UP', 'comment': 'x' * 501}).status_code in (400, 422)
    assert client.post(path, headers=headers(user), json={**base, 'type': 'UP', 'comment': 'x' * 500}).status_code == 200


def test_answer_sources_scope_and_empty_retention(client):
    owner = signup(client, 'source-owner')
    outsider = signup(client, 'source-outsider')
    session = client.post('/api/customer/user/sessions', headers=headers(owner)).json()
    user_message_id, bot_message_id = chat_exchange(client, owner, session['sessionId'], 'source-msg-1')
    session_id = session['sessionId']
    base = f'/api/customer/user/sessions/{session_id}/messages/{bot_message_id}/sources'

    assert client.get(base).status_code == 401
    assert client.get(base + '/0').status_code == 401

    listed = client.get(base, headers=headers(owner))
    assert listed.status_code == 200
    assert listed.json() == []
    assert listed.headers['cache-control'] == 'no-store'

    # 非本人会话、用户消息、跨会话消息和不存在的消息都不能成为来源读取入口。
    assert client.get(base, headers=headers(outsider)).status_code == 404
    assert client.get(base, headers=headers(outsider)).headers['cache-control'] == 'no-store'
    user_source_path = f'/api/customer/user/sessions/{session_id}/messages/{user_message_id}/sources'
    assert client.get(user_source_path, headers=headers(owner)).status_code == 404
    wrong_message = f'/api/customer/user/sessions/{session_id}/messages/MSG-not-exists/sources'
    assert client.get(wrong_message, headers=headers(owner)).status_code == 404

    # 当前没有留存证据；任何预览索引都按 Java 契约返回不可访问。
    for index in (0, -1):
        preview = client.get(f'{base}/{index}', headers=headers(owner))
        assert preview.status_code == 404
        assert preview.headers['cache-control'] == 'no-store'
        assert preview.json()['message'] == '资料来源不存在'

def test_attachment_upload_text_ownership_and_storage(client):
    owner = signup(client, 'attachment-owner')
    outsider = signup(client, 'attachment-outsider')
    session = client.post('/api/customer/user/sessions', headers=headers(owner)).json()
    path = '/api/customer/attachment'

    assert client.post(path, files={'file': ('note.txt', b'hello', 'text/plain')}).status_code == 401
    denied = client.post(
        path, headers=headers(outsider), data={'sessionId': session['sessionId']},
        files={'file': ('note.txt', b'hello', 'text/plain')},
    )
    assert denied.status_code == 404

    uploaded = client.post(
        path, headers=headers(owner), data={'sessionId': session['sessionId']},
        files={'file': ('note.txt', b'hello attachment', 'text/plain')},
    )
    assert uploaded.status_code == 200
    body = uploaded.json()
    assert body['fileName'] == 'note.txt'
    assert body['content'] == 'hello attachment'
    assert body['parseStatus'] == 'SUCCESS'
    assert body['errorMessage'] is None
    assert len(body['id']) == 32

    with SessionLocal() as db:
        record = db.get(ChatAttachment, body['id'])
        assert record is not None
        assert record.session_id == session['sessionId']
        assert record.uploader_id == owner['userId']
        assert record.channel == 'user_chat'
        assert record.file_size == len(b'hello attachment')
        assert 'note.txt' not in record.storage_path
        assert (TEST_ATTACHMENT_DIR / record.storage_path).read_bytes() == b'hello attachment'

    # sessionId 可省略；HTML 由标准库剥离标签并保留可读文本。
    no_session = client.post(
        path, headers=headers(owner),
        files={'file': ('note.html', b'<h1>Title</h1><p>Hello <b>world</b></p>', 'text/html')},
    )
    assert no_session.status_code == 200
    assert no_session.json()['content'] == 'Title\nHello world'

    # 原始文件名中的目录片段不会参与落盘路径。
    traversal = client.post(
        path, headers=headers(owner), data={'sessionId': session['sessionId']},
        files={'file': ('../../escape.txt', b'safe', 'text/plain')},
    )
    assert traversal.status_code == 200
    with SessionLocal() as db:
        record = db.get(ChatAttachment, traversal.json()['id'])
        assert record is not None
        assert 'escape' not in record.storage_path
        assert (TEST_ATTACHMENT_DIR / record.storage_path).read_bytes() == b'safe'


def test_attachment_upload_rejects_invalid_files(client, monkeypatch):
    user = signup(client, 'attachment-validation')
    session = client.post('/api/customer/user/sessions', headers=headers(user)).json()
    path = '/api/customer/attachment'
    data = {'sessionId': session['sessionId']}

    assert client.post(
        path, headers=headers(user), data={'sessionId': 'S-missing'},
        files={'file': ('note.txt', b'hello', 'text/plain')},
    ).status_code == 404

    empty = client.post(path, headers=headers(user), data=data,
                        files={'file': ('empty.txt', b'', 'text/plain')})
    assert empty.status_code == 400
    assert empty.json()['message'] == 'empty file'

    unsupported = client.post(path, headers=headers(user), data=data,
                              files={'file': ('virus.exe', b'MZ', 'application/octet-stream')})
    assert unsupported.status_code == 400
    assert 'unsupported file type' in unsupported.json()['message']

    monkeypatch.setattr(attachments, 'MAX_FILE_SIZE_BYTES', 4)
    oversized = client.post(path, headers=headers(user), data=data,
                            files={'file': ('big.txt', b'12345', 'text/plain')})
    assert oversized.status_code == 400
    assert 'file too large' in oversized.json()['message']

    with SessionLocal() as db:
        assert db.query(ChatAttachment).count() == 0


def test_attachment_upload_parse_failure_and_truncation(client):
    user = signup(client, 'attachment-parse')
    session = client.post('/api/customer/user/sessions', headers=headers(user)).json()
    path = '/api/customer/attachment'
    data = {'sessionId': session['sessionId']}

    failed = client.post(
        path, headers=headers(user), data=data,
        files={'file': ('broken.xlsx', b'not a real workbook', 'application/octet-stream')},
    )
    assert failed.status_code == 200
    body = failed.json()
    assert body['parseStatus'] == 'FAILED'
    assert body['content'] == ''
    assert body['errorMessage'] == 'xlsx 文件无法读取'

    with SessionLocal() as db:
        record = db.get(ChatAttachment, body['id'])
        assert record is not None
        assert record.parse_status == 'FAILED'
        assert record.parsed_text is None
        assert (TEST_ATTACHMENT_DIR / record.storage_path).read_bytes() == b'not a real workbook'

    long_text = 'A' * (attachments.MAX_PARSED_CHARS + 5)
    truncated = client.post(
        path, headers=headers(user), data=data,
        files={'file': ('long.txt', long_text.encode(), 'text/plain')},
    )
    assert truncated.status_code == 200
    result = truncated.json()
    assert result['parseStatus'] == 'SUCCESS'
    assert result['content'] == 'A' * attachments.MAX_PARSED_CHARS + attachments.TRUNCATED_SUFFIX
    with SessionLocal() as db:
        record = db.get(ChatAttachment, result['id'])
        assert record is not None
        assert record.parsed_text == result['content']

def test_avatar_upload_updates_profile_and_is_publicly_served(client):
    owner = signup(client, 'avatar-owner')
    other = signup(client, 'avatar-other')
    path = '/api/customer/auth/avatar'
    payload = b'\x89PNG\r\n\x1a\navatar-payload'

    assert client.get('/api/customer/auth/me', headers=headers(owner)).json()['avatarUrl'] is None
    assert client.post(path, files={'file': ('avatar.png', payload, 'image/png')}).status_code == 401

    uploaded = client.post(
        path, headers=headers(owner),
        files={'file': ('../../avatar.PNG', payload, 'image/png')},
    )
    assert uploaded.status_code == 200
    url = uploaded.json()['avatarUrl']
    assert re.fullmatch(r'/api/avatars/\d{6}/[0-9a-f]{32}\.png', url)
    assert re.fullmatch(r'[0-9a-f]{32}\.png', url.rsplit('/', 1)[-1])

    with SessionLocal() as db:
        owner_row = db.get(User, owner['userId'])
        assert owner_row is not None
        assert owner_row.avatar_url == url
        assert db.get(User, other['userId']).avatar_url is None

    me = client.get('/api/customer/auth/me', headers=headers(owner))
    assert me.status_code == 200
    assert me.json()['avatarUrl'] == url

    key = url.removeprefix('/api/avatars/')
    assert (TEST_AVATAR_DIR / key).read_bytes() == payload
    served = client.get(url)
    assert served.status_code == 200
    assert served.content == payload
    assert served.headers['content-type'].startswith('image/png')
    assert served.headers['cache-control'] == 'public, max-age=604800'

    other_upload = client.post(
        path, headers=headers(other),
        files={'file': ('other.gif', b'GIF89a-other', 'image/gif')},
    )
    assert other_upload.status_code == 200
    assert client.get('/api/customer/auth/me', headers=headers(owner)).json()['avatarUrl'] == url
    assert client.get('/api/customer/auth/me', headers=headers(other)).json()['avatarUrl'] == other_upload.json()['avatarUrl']


def test_avatar_upload_rejects_invalid_files_without_storing(client, monkeypatch):
    user = signup(client, 'avatar-validation')
    path = '/api/customer/auth/avatar'
    before = {item for item in TEST_AVATAR_DIR.rglob('*') if item.is_file()} if TEST_AVATAR_DIR.exists() else set()

    missing_extension = client.post(
        path, headers=headers(user), files={'file': ('avatar', b'x', 'image/png')},
    )
    assert missing_extension.status_code == 400
    assert missing_extension.json()['message'] == '文件名缺少扩展名'

    unsupported = client.post(
        path, headers=headers(user), files={'file': ('avatar.bmp', b'x', 'image/bmp')},
    )
    assert unsupported.status_code == 400
    assert unsupported.json()['message'] == '仅支持 png/jpg/jpeg/gif 格式头像'

    empty = client.post(
        path, headers=headers(user), files={'file': ('empty.png', b'', 'image/png')},
    )
    assert empty.status_code == 400
    assert empty.json()['message'] == '头像文件为空'

    monkeypatch.setattr(avatars, 'MAX_AVATAR_SIZE_BYTES', 4)
    oversized = client.post(
        path, headers=headers(user), files={'file': ('big.jpg', b'12345', 'image/jpeg')},
    )
    assert oversized.status_code == 413
    assert oversized.json()['message'] == '头像文件超过大小限制（4 bytes）'

    after = {item for item in TEST_AVATAR_DIR.rglob('*') if item.is_file()} if TEST_AVATAR_DIR.exists() else set()
    assert after == before
    with SessionLocal() as db:
        assert db.get(User, user['userId']).avatar_url is None


def test_avatar_resource_rejects_traversal_and_missing_files(client):
    assert client.get('/api/avatars/not-an-image').status_code == 400
    assert client.get('/api/avatars/209901/' + '0' * 32 + '.png').status_code == 404
    for unsafe in ('../escape.png', '..\\escape.png', '/absolute.png'):
        with pytest.raises(avatars.AvatarValidationError):
            avatars.resolve_avatar_path(unsafe)


def test_customer_return_exchange_intake_is_owned_idempotent_and_visible_to_admin(client):
    owner = signup(client, 'intake-owner')
    other = signup(client, 'intake-other')
    order_id = client.get('/api/customer/user/orders', headers=headers(owner)).json()[0]['orderId']
    url = f'/api/customer/user/orders/{order_id}/after-sales'
    payload = {'requestId': str(uuid4()), 'type': 'EXCHANGE', 'reason': ' 尺码不合适 ', 'newSpec': ' 大号 '}
    assert client.post(url, json=payload).status_code == 401
    assert client.post(url, json=payload, headers=headers(other)).status_code == 404
    assert client.get(url, headers=headers(other)).status_code == 404
    assert client.post(url, json={**payload, 'newSpec': '  '}, headers=headers(owner)).status_code == 400
    created = client.post(url, json=payload, headers=headers(owner))
    assert created.status_code == 200
    assert created.json()['status'] == 'PENDING'
    assert created.json()['newSpec'] == '大号'
    assert client.post(url, json=payload, headers=headers(owner)).json() == created.json()
    assert client.post(url, json={**payload, 'reason': '不同原因'}, headers=headers(owner)).status_code == 409
    listed = client.get(url, headers=headers(owner)).json()
    assert len(listed) == 1 and listed[0]['requestNo'] == created.json()['requestNo']
    with SessionLocal() as db:
        account = AdminAccount(id='ADM-intake', username='intake-admin', password_hash='unused',
                               nickname='坐席', role='ADMIN', enabled=True, session_epoch=0)
        db.add(account)
        db.commit()
        token = admin_security.issue_admin_token(account)
    admin_headers = {'Authorization': token}
    requests = client.get('/api/ticket/after-sales/requests', headers=admin_headers).json()['data']['items']
    assert any(row['refundNo'] == created.json()['requestNo'] for row in requests)
    request_no = created.json()['requestNo']
    assert client.post(f'/api/ticket/after-sales/requests/{request_no}/approve', headers=admin_headers, json={'note': '同意'}).status_code == 200
    assert client.get(url, headers=headers(owner)).json()[0]['status'] == 'APPROVED'
    returned = client.post(url, headers=headers(owner), json={'requestId': str(uuid4()), 'type': 'RETURN', 'reason': '不需要了'})
    assert returned.status_code == 200 and returned.json()['type'] == 'RETURN'


def test_customer_invoice_request_is_owned_idempotent_and_admin_can_issue_or_reject(client):
    owner = signup(client, 'invoice-owner')
    other = signup(client, 'invoice-other')
    order_id = client.get('/api/customer/user/orders', headers=headers(owner)).json()[0]['orderId']
    url = f'/api/customer/user/orders/{order_id}/invoices'
    payload = {'requestId': str(uuid4()), 'invoiceTitle': ' 示例公司 '}
    assert client.post(url, json=payload).status_code == 401
    assert client.get(url, headers=headers(other)).status_code == 404
    assert client.post(url, json=payload, headers=headers(other)).status_code == 404
    assert client.post(url, json={**payload, 'invoiceTitle': '  '}, headers=headers(owner)).status_code == 400
    response = client.post(url, json=payload, headers=headers(owner))
    assert response.status_code == 200
    invoice = response.json()
    assert invoice['invoiceTitle'] == '示例公司' and invoice['status'] == 'PENDING'
    assert client.post(url, json=payload, headers=headers(owner)).json() == invoice
    assert client.post(url, json={**payload, 'invoiceTitle': '另一抬头'}, headers=headers(owner)).status_code == 409
    assert client.get(url, headers=headers(owner)).json() == [invoice]
    with SessionLocal() as db:
        account = AdminAccount(id='ADM-invoice', username='invoice-admin', password_hash='unused',
                               nickname='主管', role='ADMIN', enabled=True, session_epoch=0)
        db.add(account)
        db.commit()
        token = admin_security.issue_admin_token(account)
    admin_headers = {'Authorization': token}
    listed = client.get('/api/ticket/after-sales/invoices', headers=admin_headers).json()['data']['items']
    assert any(row['id'] == invoice['id'] for row in listed)
    issue = client.post(f"/api/ticket/after-sales/invoices/{invoice['id']}/issue", headers=admin_headers,
                        json={'invoiceNo': 'TEST-INVOICE-001'})
    assert issue.status_code == 200
    updated = client.get(url, headers=headers(owner)).json()[0]
    assert updated['status'] == 'ISSUED' and updated['invoiceNo'] == 'TEST-INVOICE-001'
    assert client.post(url, json=payload, headers=headers(owner)).json() == updated
    rejected = client.post(url, json={'requestId': str(uuid4()), 'invoiceTitle': '个人'}, headers=headers(owner)).json()
    response = client.post(f"/api/ticket/after-sales/invoices/{rejected['id']}/reject", headers=admin_headers,
                           json={'note': '抬头需重新核对'})
    assert response.status_code == 200
    assert client.get(url, headers=headers(owner)).json()[0]['status'] == 'REJECTED'
    assert client.post(f"/api/ticket/after-sales/invoices/{rejected['id']}/issue", headers=admin_headers,
                       json={'invoiceNo': 'SHOULD-NOT-WORK'}).status_code == 409


def test_agent_progress_tool_reads_only_owned_order_and_session(client, monkeypatch):
    import json
    from app import agent_tools
    owner = signup(client, 'progress-owner')
    other = signup(client, 'progress-other')
    order_id = client.get('/api/customer/user/orders', headers=headers(owner)).json()[0]['orderId']
    owner_session = client.post('/api/customer/user/sessions', headers=headers(owner)).json()['sessionId']
    other_session = client.post('/api/customer/user/sessions', headers=headers(other)).json()['sessionId']
    with SessionLocal() as db:
        db.add_all([
            AfterSalesRequest(refund_no='AS-progress', order_id=order_id, type='RETURN', status='PENDING',
                              reason='private reason', created_at_ms=1, handled_at_ms=0),
            InvoiceRequest(order_id=order_id, invoice_title='private title', status='ISSUED',
                           invoice_no='private number', created_at_ms=2, handled_at_ms=3),
            ApprovalRequest(id='AP-own', type='REFUND', session_id=owner_session, order_id=order_id,
                            amount='10', status='APPROVED', execution_status='NOT_APPLICABLE', created_at_ms=3),
            ApprovalRequest(id='AP-other', type='REFUND', session_id=other_session, order_id=order_id,
                            amount='9', status='PENDING', created_at_ms=4),
        ])
        db.commit()
    tool = agent_tools.customer_progress_tool(owner['userId'])
    result = json.loads(tool.invoke({'order_id': order_id}))
    assert result['afterSales'][0]['requestNo'] == 'AS-progress'
    assert result['invoices'][0]['status'] == 'ISSUED'
    assert [row['id'] for row in result['refundApprovals']] == ['AP-own']
    assert '不代表退款到账' in result['note']
    assert 'private' not in json.dumps(result)
    assert 'error' in json.loads(agent_tools.customer_progress_tool(other['userId']).invoke({'order_id': order_id}))
    monkeypatch.setattr(agent_tools, 'SessionLocal', lambda: (_ for _ in ()).throw(SQLAlchemyError('secret SQL')))
    failure = tool.invoke({'order_id': order_id})
    assert '暂时不可用' in failure and 'secret SQL' not in failure


def test_agent_queries_exact_owned_order_beyond_list_limit(client, monkeypatch):
    import json
    from app import agent_tools
    owner = signup(client, 'lookup-owner')
    other = signup(client, 'lookup-other')
    with SessionLocal() as db:
        for i in range(25):
            db.add(Order(id=f'lookup-{i:02}', user_id=owner['userId'], product_name=f'product-{i}',
                         amount='19.90', status='SHIPPED', created_at_ms=i))
        db.commit()
    tool = agent_tools.customer_order_tool(owner['userId'])
    result = json.loads(tool.invoke({'order_id': 'lookup-24'}))
    assert result == {'orderId': 'lookup-24', 'productName': 'product-24', 'amount': '19.90',
                      'status': '已发货', 'createdAtMs': 24}
    denied = json.loads(agent_tools.customer_order_tool(other['userId']).invoke({'order_id': 'lookup-24'}))
    assert denied == json.loads(tool.invoke({'order_id': 'missing'}))
    assert 'error' in json.loads(tool.invoke({'order_id': 'x' * 41}))
    assert 'error' in json.loads(tool.invoke({'order_id': 'x\ud800'}))
    monkeypatch.setattr(agent_tools, 'SessionLocal', lambda: (_ for _ in ()).throw(SQLAlchemyError('secret SQL')))
    failure = tool.invoke({'order_id': 'lookup-24'})
    assert '暂时不可用' in failure and 'secret SQL' not in failure


def test_recorded_logistics_visible_only_to_owner_and_authorized_agent(client, monkeypatch):
    import json
    from app import agent_tools
    owner = signup(client, 'logistics-owner')
    other = signup(client, 'logistics-other')
    order_id = client.get('/api/customer/user/orders', headers=headers(owner)).json()[0]['orderId']
    url = f'/api/customer/user/orders/{order_id}'
    tool = agent_tools.customer_logistics_tool(owner['userId'])
    assert client.get(url, headers=headers(owner)).json()['logisticsTrace'] is None
    assert json.loads(tool.invoke({'order_id': order_id}))['logisticsTrace'] is None
    with SessionLocal() as db:
        db.get(Order, order_id).logistics_trace = '已揽收 → 运输中'
        account = AdminAccount(id='ADM-logistics', username='logistics-agent', password_hash='unused',
                               nickname='坐席', role='AGENT', enabled=True, session_epoch=0)
        db.add(account)
        db.commit()
        admin_token = admin_security.issue_admin_token(account)
    assert client.get(url, headers=headers(owner)).json()['logisticsTrace'] == '已揽收 → 运输中'
    assert client.get(url, headers=headers(other)).status_code == 404
    assert client.get(f'/api/ticket/orders/{order_id}', headers={'Authorization': admin_token}).json()['data']['logisticsTrace'] == '已揽收 → 运输中'
    assert json.loads(tool.invoke({'order_id': order_id}))['logisticsTrace'] == '已揽收 → 运输中'
    denied = json.loads(agent_tools.customer_logistics_tool(other['userId']).invoke({'order_id': order_id}))
    assert denied == json.loads(tool.invoke({'order_id': 'missing'}))
    assert 'error' in json.loads(tool.invoke({'order_id': 'x' * 41}))
    assert 'error' in json.loads(tool.invoke({'order_id': 'x\ud800'}))
    monkeypatch.setattr(agent_tools, 'SessionLocal', lambda: (_ for _ in ()).throw(SQLAlchemyError('secret SQL')))
    failure = tool.invoke({'order_id': order_id})
    assert '暂时不可用' in failure and 'secret SQL' not in failure


def test_agent_price_protection_tool_only_reports_owned_order_facts(client, monkeypatch):
    import json
    from app import agent_tools
    owner = signup(client, 'price-owner')
    other = signup(client, 'price-other')
    order = client.get('/api/customer/user/orders', headers=headers(owner)).json()[0]
    tool = agent_tools.customer_price_protection_tool(owner['userId'])
    result = json.loads(tool.invoke({'order_id': order['orderId']}))
    assert result['orderId'] == order['orderId']
    with SessionLocal() as db:
        assert result['orderAmount'] == db.get(Order, order['orderId']).amount
    assert '尚未确认' in result['note'] and '未计算或发放补差' in result['note']
    denied = json.loads(agent_tools.customer_price_protection_tool(other['userId']).invoke({'order_id': order['orderId']}))
    assert denied == json.loads(tool.invoke({'order_id': 'missing-order'}))
    assert 'error' in json.loads(tool.invoke({'order_id': 'x' * 41}))
    assert 'error' in json.loads(tool.invoke({'order_id': 'x\ud800'}))
    monkeypatch.setattr(agent_tools, 'SessionLocal', lambda: (_ for _ in ()).throw(SQLAlchemyError('secret SQL')))
    failure = tool.invoke({'order_id': order['orderId']})
    assert '暂时不可用' in failure and 'secret SQL' not in failure


def test_deep_agent_registers_authenticated_progress_tool(client, monkeypatch):
    from types import SimpleNamespace
    captured = {}
    monkeypatch.setattr(agent, 'settings', SimpleNamespace(model_base_url='https://example.invalid/v1',
                                                            model='test-model', model_api_key='test-only-key'))
    monkeypatch.setattr(agent, 'ChatOpenAI', lambda **kwargs: object())

    class FakeAgent:
        async def ainvoke(self, data, config):
            captured['history'] = data['messages']
            return {'messages': [SimpleNamespace(type='ai', tool_calls=[], text='测试答复')]}

    def fake_create(**kwargs):
        captured['tools'] = kwargs['tools']
        captured['system_prompt'] = kwargs['system_prompt']
        return FakeAgent()

    monkeypatch.setattr(agent, 'create_deep_agent', fake_create)
    result = asyncio.run(ORIGINAL_AGENT_ANSWER('U-authenticated', [{'role': 'user', 'content': '进度如何'}]))
    assert result == '测试答复'
    assert 'query_order_after_sales' in [item.name for item in captured['tools']]
    assert 'check_price_protection' in [item.name for item in captured['tools']]
    assert 'query_order_logistics' in [item.name for item in captured['tools']]
    assert 'query_my_order' in [item.name for item in captured['tools']]
    assert 'query_complaint' in [item.name for item in captured['tools']]
    assert {'query_product', 'recommend_products', 'check_product_stock', 'query_product_promotions'} <= {item.name for item in captured['tools']}
    assert {'query_my_points', 'query_my_member_level'} <= {item.name for item in captured['tools']}
    assert 'search_faq' in [item.name for item in captured['tools']]
    assert '订单、商品和知识库均为演示数据' in captured['system_prompt']
    assert 'file_complaint' not in [item.name for item in captured['tools']]
    assert captured['history'][0]['content'] == '进度如何'
    from app.models import PromptVersionRecord
    from app.prompt_versions import fingerprint
    with SessionLocal() as db:
        records = db.query(PromptVersionRecord).all()
    assert len(records) == 1
    assert records[0].fingerprint == fingerprint(agent.SYSTEM_PROMPT)
    assert records[0].content == captured['system_prompt'] == agent.SYSTEM_PROMPT


def test_prompt_version_runtime_registry_and_admin_api(client):
    from app import prompt_versions
    from app.models import PromptVersionRecord
    with SessionLocal() as db:
        admin_account = AdminAccount(id='ADM-prompt', username='prompt-admin', password_hash='unused',
                                     nickname='管理员', role='ADMIN', enabled=True, session_epoch=0)
        agent_account = AdminAccount(id='AGT-prompt', username='prompt-agent', password_hash='unused',
                                     nickname='坐席', role='AGENT', enabled=True, session_epoch=0)
        db.add_all([admin_account, agent_account])
        db.commit()
        auth = {'Authorization': admin_security.issue_admin_token(admin_account)}
        agent_auth = {'Authorization': admin_security.issue_admin_token(agent_account)}
    path = '/api/ops/prompt-version'
    assert client.get(f'{path}/list').status_code == 401
    assert client.get(f'{path}/list', headers=agent_auth).status_code == 403
    assert client.get(f'{path}/list', headers=auth).json()['data'] == []
    prompt_versions.record_prompt_version('旧提示词内容')
    prompt_versions.record_prompt_version('旧提示词内容')
    prompt_versions.record_prompt_version(agent.SYSTEM_PROMPT)
    listed = client.get(f'{path}/list', headers=auth).json()['data']
    assert len(listed) == 2
    assert listed[0]['fingerprint'] == prompt_versions.fingerprint(agent.SYSTEM_PROMPT)
    assert listed[0]['content'] == agent.SYSTEM_PROMPT and listed[0]['length'] == len(agent.SYSTEM_PROMPT)
    old = listed[1]
    assert old['fingerprint'] == prompt_versions.fingerprint('旧提示词内容')
    assert old['length'] == len('旧提示词内容') and old['capturedAtMs'] > 0
    single = client.get(f"{path}/{old['fingerprint']}", headers=auth).json()['data']
    assert single == old
    assert client.post(f'{path}/list', headers=auth).status_code == 405
    assert client.get(f'{path}/0000000000000000', headers=auth).status_code == 404
    assert client.get(f'{path}/not-a-fingerprint', headers=auth).status_code == 404
    assert client.get(f'{path}/list', params={'limit': 1}, headers=auth).json()['data'] == [listed[0]]
    assert client.get(f'{path}/list', params={'limit': 0}, headers=auth).status_code == 422
    menu = client.get('/api/menu/routes', headers=auth).json()['data']
    assert any(child['path'] == '/ops/prompt-version' for group in menu for child in group['children'])
    menu = client.get('/api/menu/routes', headers=agent_auth).json()['data']
    assert all(child['path'] != '/ops/prompt-version' for group in menu for child in group['children'])
    with SessionLocal() as db:
        assert db.query(PromptVersionRecord).count() == 2


def test_admin_order_directory_read_only_filters_and_permissions(client):
    first = signup(client, 'orders-first')
    other = signup(client, 'orders-second')
    first_order = client.get('/api/customer/user/orders', headers=headers(first)).json()[0]['orderId']
    assert client.get('/api/ticket/orders/page').status_code == 401
    assert client.get('/api/ticket/orders/page', headers=headers(first)).status_code == 401
    with SessionLocal() as db:
        account = AdminAccount(id='ADM-orders', username='orders-agent', password_hash='unused',
                               nickname='坐席', role='AGENT', enabled=True, session_epoch=0)
        db.add(account)
        db.commit()
        token = admin_security.issue_admin_token(account)
    auth = {'Authorization': token}
    permissions = client.get('/api/auth/permissions', headers=auth).json()['data']
    assert 'user-order:view' in permissions and 'user-order:edit' not in permissions
    menu = client.get('/api/menu/routes', headers=auth).json()['data']
    assert any(child['path'] == '/ticket/user-order' for child in menu[0]['children'])
    result = client.get('/api/ticket/orders/page', headers=auth, params={'username': 'first', 'status': '已发货'}).json()['data']
    assert result['total'] == 1 and result['items'][0]['orderId'] == first_order
    assert result['items'][0]['username'] == 'orders-first'
    assert result['items'][0]['receiverAddr'] is None
    assert client.get('/api/ticket/orders/page', headers=auth, params={'username': '%'}).json()['data']['total'] == 0
    assert client.get('/api/ticket/orders/page', headers=auth, params={'userId': other['userId']}).json()['data']['total'] == 1
    assert client.get('/api/ticket/orders/page', headers=auth, params={'orderId': first_order[:-1]}).json()['data']['total'] == 0
    assert client.get('/api/ticket/orders/page', headers=auth, params={'pageNum': 0}).status_code == 422
    detail = client.get(f'/api/ticket/orders/{first_order}', headers=auth).json()['data']
    assert detail['orderId'] == first_order and detail['logisticsTrace'] is None
    assert client.get('/api/ticket/orders/not-found', headers=auth).status_code == 404
    assert client.post(f'/api/ticket/orders/{first_order}/cancel', headers=auth, json={'reason': 'test'}).status_code == 403


def test_admin_demo_order_actions_follow_status_and_are_audited(client):
    from sqlalchemy import select
    customer_login = signup(client, 'order-action-customer')
    shipped_id = client.get('/api/customer/user/orders', headers=headers(customer_login)).json()[0]['orderId']
    seed_order(customer_login['userId'], 'ORDER-PENDING')
    with SessionLocal() as db:
        db.get(Order, 'ORDER-PENDING').status = 'PENDING_SHIPMENT'
        account = AdminAccount(id='ADM-order-edit', username='order-editor', password_hash='unused',
                               nickname='主管', role='ADMIN', enabled=True, session_epoch=0)
        db.add(account)
        db.commit()
        token = admin_security.issue_admin_token(account)
    auth = {'Authorization': token}
    assert 'user-order:edit' in client.get('/api/auth/permissions', headers=auth).json()['data']
    change = f'/api/ticket/orders/{shipped_id}/modify-address'
    assert client.post(change, headers=auth, json={'newAddress': '  '}).status_code == 400
    assert client.post(change, headers=auth, json={'newAddress': ' 示例地址 '}).status_code == 200
    assert client.post(change, headers=auth, json={'newAddress': '示例地址'}).status_code == 200
    assert client.get(f'/api/customer/user/orders/{shipped_id}', headers=headers(customer_login)).json()['receiverAddr'] == '示例地址'
    assert client.post(f'/api/ticket/orders/{shipped_id}/cancel', headers=auth, json={'reason': '已发货'}).status_code == 409
    assert client.post('/api/ticket/orders/ORDER-PENDING/cancel', headers=auth, json={'reason': '测试取消'}).status_code == 200
    assert client.get('/api/customer/user/orders/ORDER-PENDING', headers=headers(customer_login)).json()['status'] == '已取消'
    assert client.post('/api/ticket/orders/ORDER-PENDING/cancel', headers=auth, json={'reason': '测试取消'}).status_code == 409
    assert client.post('/api/ticket/orders/ORDER-PENDING/modify-address', headers=auth,
                       json={'newAddress': '新地址'}).status_code == 409
    assert client.post('/api/ticket/orders/missing/cancel', headers=auth, json={}).status_code == 404
    with SessionLocal() as db:
        rows = db.scalars(select(OrderActionAudit).order_by(OrderActionAudit.id)).all()
        assert [(row.order_id, row.admin_id, row.action, row.note) for row in rows] == [
            (shipped_id, 'ADM-order-edit', 'MODIFY_ADDRESS', None),
            ('ORDER-PENDING', 'ADM-order-edit', 'CANCEL', '测试取消')]
        assert db.get(Order, 'ORDER-PENDING').status == 'CANCELLED'


def test_admin_order_mutation_rolls_back_if_audit_cannot_be_recorded(client, monkeypatch):
    from app import admin_orders
    login = signup(client, 'order-rollback-customer')
    order_id = client.get('/api/customer/user/orders', headers=headers(login)).json()[0]['orderId']
    with SessionLocal() as db:
        account = AdminAccount(id='ADM-order-rollback', username='order-rollback', password_hash='unused',
                               nickname='主管', role='ADMIN', enabled=True, session_epoch=0)
        db.add(account)
        db.commit()
        token = admin_security.issue_admin_token(account)
    def fail_time():
        raise RuntimeError('simulated audit failure')
    monkeypatch.setattr(admin_orders, 'now_ms', fail_time)
    with pytest.raises(RuntimeError, match='simulated audit failure'):
        client.post(f'/api/ticket/orders/{order_id}/modify-address', headers={'Authorization': token},
                    json={'newAddress': '不能保存的地址'})
    with SessionLocal() as db:
        assert db.get(Order, order_id).receiver_addr is None


def test_admin_csat_dashboard_requires_permission_and_limits_local_scope(client):
    owner = signup(client, 'csat-dashboard-customer')
    with SessionLocal() as db:
        db.add_all([
            CsatSurvey(session_id='csat-board-rated', scope_id='default', score=5, comment='服务很好',
                       invited_at_ms=100, submitted_at_ms=120),
            CsatSurvey(session_id='csat-board-pending', scope_id='default', score=None, comment=None,
                       invited_at_ms=150, submitted_at_ms=0),
            CsatSurvey(session_id='csat-board-private', scope_id='other', score=1, comment='跨分区留言',
                       invited_at_ms=160, submitted_at_ms=170),
            AdminAccount(id='ADM-csat', username='csat-admin', password_hash='unused', nickname='主管', role='ADMIN', enabled=True, session_epoch=0),
            AdminAccount(id='AGENT-csat', username='csat-agent', password_hash='unused', nickname='坐席', role='AGENT', enabled=True, session_epoch=0),
        ])
        db.commit()
        admin_token = admin_security.issue_admin_token(db.get(AdminAccount, 'ADM-csat'))
        agent_token = admin_security.issue_admin_token(db.get(AdminAccount, 'AGENT-csat'))
    admin_auth = {'Authorization': admin_token}
    agent_auth = {'Authorization': agent_token}
    params = {'windowStartMs': 100, 'windowEndMs': 200}
    assert client.get('/api/customer/csat/summary').status_code == 401
    assert client.get('/api/customer/csat/summary', headers=headers(owner)).status_code == 401
    assert client.get('/api/ops/csat/list').status_code == 401
    assert client.get('/api/ops/csat/list', headers=headers(owner)).status_code == 401
    assert client.get('/api/ops/csat/list', headers=agent_auth).status_code == 403
    assert client.get('/api/ops/csat/summary', headers=admin_auth, params={**params, 'scopeId': 'other'}).status_code == 403
    assert client.get('/api/ops/csat/list', headers=admin_auth, params={**params, 'scopeId': 'other'}).status_code == 403
    assert client.get('/api/ops/csat/summary', headers=admin_auth, params={'windowStartMs': 200, 'windowEndMs': 100}).status_code == 400
    summary = client.get('/api/ops/csat/summary', headers=admin_auth, params=params).json()['data']
    assert summary['invited'] == 2 and summary['answered'] == 1
    assert summary['responseRate'] == 0.5 and summary['csat'] == 1
    rows = client.get('/api/ops/csat/list', headers=admin_auth, params=params).json()['data']
    assert {row['sessionId'] for row in rows} == {'csat-board-rated', 'csat-board-pending'}
    assert next(row for row in rows if row['answered'])['comment'] == '服务很好'
    menu = client.get('/api/menu/routes', headers=admin_auth).json()['data']
    assert any(item['path'] == '/ops/csat' for item in menu[0]['children'])
    menu = client.get('/api/menu/routes', headers=agent_auth).json()['data']
    assert all(item['path'] != '/ops/csat' for item in menu[0]['children'])


def test_admin_call_stats_exposes_only_recorded_model_invocations(client):
    owner = signup(client, 'call-stats-customer')
    session = client.post('/api/customer/user/sessions', headers=headers(owner)).json()
    long_answer = '您的订单已发货，请留意物流。' * 12
    with SessionLocal() as db:
        db.add_all([
            Message(message_id='MSG-call-question', session_id=session['sessionId'], ticket_id=session['ticketId'],
                    sender_type='USER', sender_id=owner['userId'], content='我的订单到哪里了？', created_at_ms=1000),
            Message(message_id='MSG-call-answer', session_id=session['sessionId'], ticket_id=session['ticketId'],
                    sender_type='BOT', content=long_answer, created_at_ms=1200),
            ModelCallObservation(id='OBS-done', session_id=session['sessionId'], message_id='MSG-call-question',
                                 model_name='test-model', started_at_ms=1100, finished_at_ms=1700,
                                 status='SUCCEEDED', input_tokens=30, output_tokens=12, total_tokens=42),
            ModelCallObservation(id='OBS-running', session_id=session['sessionId'], message_id='MSG-call-question',
                                 model_name='test-model', started_at_ms=1800, finished_at_ms=None,
                                 status='STARTED', input_tokens=None, output_tokens=None, total_tokens=None),
            AdminAccount(id='ADM-call', username='call-admin', password_hash='unused', nickname='主管', role='ADMIN',
                         enabled=True, session_epoch=0),
            AdminAccount(id='AGENT-call', username='call-agent', password_hash='unused', nickname='坐席', role='AGENT',
                         enabled=True, session_epoch=0),
        ])
        db.commit()
        admin_auth = {'Authorization': admin_security.issue_admin_token(db.get(AdminAccount, 'ADM-call'))}
        agent_auth = {'Authorization': admin_security.issue_admin_token(db.get(AdminAccount, 'AGENT-call'))}

    assert client.get('/api/agent-call-stats/page').status_code == 401
    assert client.get('/api/agent-call-stats/page', headers=headers(owner)).status_code == 401
    assert client.get('/api/agent-call-stats/page', headers=agent_auth).status_code == 403
    page = client.get('/api/agent-call-stats/page', headers=admin_auth,
                      params={'source': 'APP', 'pageNum': 1, 'pageSize': 10}).json()['data']
    assert page['total'] == 2
    newest, finished = page['rows']
    assert newest['id'] == 'OBS-running' and newest['durationMs'] is None
    assert finished['id'] == 'OBS-done' and finished['durationMs'] == 600
    assert finished['username'] == 'call-stats-customer' and finished['agentCode'] == 'customer-service'
    assert finished['sessionType'] == 'CHAT' and finished['question'] == '我的订单到哪里了？'
    assert 0 < len(finished['answerPreview']) <= 120 and finished['totalTokens'] == 42
    assert finished['modelCostStatus'] == 'UNAVAILABLE' and finished['toolMs'] == 0
    empty = {'headers': admin_auth, 'params': {'source': 'APP'}}
    assert client.get('/api/agent-call-stats/page', headers=admin_auth,
                      params={'source': 'ADMIN'}).json()['data']['total'] == 0
    assert client.get('/api/agent-call-stats/page', headers=admin_auth,
                      params={'source': 'APP', 'traceId': 'trace-1'}).json()['data']['total'] == 0
    assert client.get('/api/agent-call-stats/page', headers=admin_auth,
                      params={'source': 'APP', 'sessionId': 'missing'}).json()['data']['total'] == 0
    assert client.get('/api/agent-call-stats/page', headers=admin_auth,
                      params={'source': 'APP', 'startTime': '2026-01-01'}).status_code == 400
    assert client.get('/api/agent-call-stats/page', headers=admin_auth,
                      params={'source': 'admin'}).status_code == 400
    assert client.get('/api/agent-call-stats/page', headers=admin_auth,
                      params={'source': 'APP', 'pageNum': 0}).status_code == 422

    summary = client.get('/api/agent-call-stats/summary', headers=admin_auth,
                         params=empty['params']).json()['data']
    assert summary['totalCalls'] == 2 and summary['avgDurationMs'] == 600
    assert summary['maxDurationMs'] == 600 and summary['totalTokens'] == 42
    assert summary['avgTotalTokens'] == 21 and summary['inputTokens'] == 30 and summary['cacheHitRate'] == 0

    trend = client.get('/api/agent-call-stats/trend', headers=admin_auth,
                       params={'source': 'APP', 'granularity': 'day'}).json()['data']
    assert len(trend) == 1 and trend[0]['count'] == 2 and trend[0]['avgDurationMs'] == 600
    assert trend[0]['totalTokens'] == 42 and re.fullmatch(r'\d{4}-\d{2}-\d{2}', trend[0]['bucket'])
    hourly = client.get('/api/agent-call-stats/trend', headers=admin_auth,
                        params={'source': 'APP', 'granularity': 'hour'}).json()['data'][0]['bucket']
    assert re.fullmatch(r'\d{4}-\d{2}-\d{2} \d{2}:00', hourly)

    detail = client.get('/api/agent-call-stats/OBS-done', headers=admin_auth,
                        params={'source': 'APP'}).json()['data']
    assert detail['answer'] == long_answer and detail['segments'][0]['success'] is True
    assert detail['segments'][0]['costStatus'] == 'UNPRICED' and detail['segments'][0]['durationMs'] == 600
    assert detail['versionBinding']['modelVersion'] == ''
    assert client.get('/api/agent-call-stats/OBS-missing', headers=admin_auth,
                      params={'source': 'APP'}).status_code == 404
    assert client.get('/api/agent-call-stats/OBS-done', headers=admin_auth,
                      params={'source': 'ADMIN'}).status_code == 404
    running = client.get('/api/agent-call-stats/OBS-running', headers=admin_auth,
                         params={'source': 'APP'}).json()['data']
    assert running['segments'][0]['success'] is False and running['segments'][0]['errorMsg'] == '调用尚未结束'

    manifest = client.get('/api/agent-call-stats/OBS-done/replay-manifest', headers=admin_auth,
                          params={'source': 'APP'}).json()['data']
    assert manifest['executable'] is False and manifest['supportedModes'] == []
    assert manifest['captureWarnings'] and manifest['recordedAnswer'] == long_answer
    assert manifest['replaySnapshot'] == {'schemaVersion': 1, 'modelCalls': [], 'ragRetrievals': [], 'toolCalls': []}

    assert client.delete('/api/agent-call-stats/OBS-done', headers=admin_auth,
                         params={'source': 'APP'}).status_code == 403
    assert client.delete('/api/agent-call-stats/OBS-done', headers=admin_auth,
                         params={'source': 'ADMIN'}).json()['data'] is False
    assert client.delete('/api/agent-call-stats/OBS-done', headers=agent_auth).status_code == 403
    with SessionLocal() as db:
        assert db.get(ModelCallObservation, 'OBS-done') is not None

    menu = client.get('/api/menu/routes', headers=admin_auth).json()['data']
    assert any(child['path'] == '/system/agent-call-stats' for group in menu for child in group['children'])
    menu = client.get('/api/menu/routes', headers=agent_auth).json()['data']
    assert all(child['path'] != '/system/agent-call-stats' for group in menu for child in group['children'])


def test_admin_operation_log_aggregates_audited_admin_actions(client):
    owner = signup(client, 'operation-log-customer')
    order_id = client.get('/api/customer/user/orders', headers=headers(owner)).json()[0]['orderId']
    session = client.post('/api/customer/user/sessions', headers=headers(owner)).json()
    with SessionLocal() as db:
        db.add_all([
            OrderActionAudit(order_id=order_id, admin_id='ADM-log', action='MODIFY_ADDRESS', note=None,
                             created_at_ms=3000),
            TicketEvent(ticket_id=session['ticketId'], event_type='CLAIM', from_status='WAITING_AGENT',
                        to_status='PROCESSING', actor_type='AGENT', actor_id='ADM-log', created_at_ms=2000),
            TicketEvent(ticket_id=session['ticketId'], event_type='REQUEST_HANDOFF', from_status='AI_SERVING',
                        to_status='WAITING_AGENT', actor_type='USER', actor_id=owner['userId'], created_at_ms=2500),
            ApprovalRequest(id='AP-LOG', type='REFUND', session_id=session['sessionId'], order_id=order_id,
                            status='APPROVED', operator='ADM-log', created_at_ms=1000, decided_at_ms=4000,
                            execution_status='NOT_APPLICABLE', execution_attempts=0),
            AfterSalesRequest(refund_no='RF-LOG', order_id=order_id, type='RETURN', status='COMPLETED',
                              operator='ADM-log', created_at_ms=1100, handled_at_ms=3500),
            InvoiceRequest(order_id=order_id, status='ISSUED', operator='ADM-log', created_at_ms=500,
                           handled_at_ms=3600),
            AdminAccount(id='ADM-log', username='log-admin', password_hash='unused', nickname='主管', role='ADMIN',
                         enabled=True, session_epoch=0),
            AdminAccount(id='AGENT-log', username='log-agent', password_hash='unused', nickname='坐席', role='AGENT',
                         enabled=True, session_epoch=0),
        ])
        db.commit()
        admin_auth = {'Authorization': admin_security.issue_admin_token(db.get(AdminAccount, 'ADM-log'))}
        agent_auth = {'Authorization': admin_security.issue_admin_token(db.get(AdminAccount, 'AGENT-log'))}

    assert client.get('/api/system/log').status_code == 401
    assert client.get('/api/system/log', headers=agent_auth).status_code == 403
    page = client.get('/api/system/log', headers=admin_auth,
                      params={'pageNum': 1, 'pageSize': 10}).json()['data']
    assert page['total'] == 5 and page['pageNum'] == 1 and page['pageSize'] == 10
    assert [row['eventId'] for row in page['list']] == [
        'APPROVAL-AP-LOG', 'INVOICE-1', 'AFTER-SALES-RF-LOG', 'ORDER-1', 'TICKET-2']
    first = page['list'][0]
    assert first['username'] == 'log-admin' and first['operation'] == '退款审批通过'
    assert first['target'] == order_id and first['result'] == 1 and first['method'] == 'POST'
    assert first['auditStatus'] == 'COMPLETED'
    assert re.fullmatch(r'\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}', first['createTime'])
    assert page['list'][1]['operation'] == '发票开具'
    assert page['list'][2]['operation'] == '退货申请完成'
    assert page['list'][3]['operation'] == '修改收货地址'
    assert page['list'][4]['operation'] == '接单'
    filtered = client.get('/api/system/log', headers=admin_auth,
                          params={'keyword': 'log-admin'}).json()['data']
    assert filtered['total'] == 5
    assert client.get('/api/system/log', headers=admin_auth,
                      params={'keyword': 'nobody'}).json()['data']['total'] == 0
    second = client.get('/api/system/log', headers=admin_auth,
                        params={'pageNum': 2, 'pageSize': 2}).json()['data']
    assert [row['eventId'] for row in second['list']] == ['AFTER-SALES-RF-LOG', 'ORDER-1']

    menu = client.get('/api/menu/routes', headers=admin_auth).json()['data']
    assert any(child['path'] == '/system/log' for group in menu for child in group['children'])
    menu = client.get('/api/menu/routes', headers=agent_auth).json()['data']
    assert all(child['path'] != '/system/log' for group in menu for child in group['children'])


def test_admin_ai_audit_links_model_call_to_business_facts(client):
    owner = signup(client, 'ai-audit-customer')
    session = client.post('/api/customer/user/sessions', headers=headers(owner)).json()
    order_id = client.get('/api/customer/user/orders', headers=headers(owner)).json()[0]['orderId']
    with SessionLocal() as db:
        db.add_all([
            Message(message_id='MSG-audit-q', session_id=session['sessionId'], ticket_id=session['ticketId'],
                    sender_type='USER', sender_id=owner['userId'], content='我的退款到哪一步了？', created_at_ms=1000),
            Message(message_id='MSG-audit-a', session_id=session['sessionId'], ticket_id=session['ticketId'],
                    sender_type='BOT', content='退款正在审批中。', created_at_ms=1200),
            ModelCallObservation(id='OBS-audit', session_id=session['sessionId'], message_id='MSG-audit-q',
                                 model_name='test-model', started_at_ms=1100, finished_at_ms=1600,
                                 status='SUCCEEDED', input_tokens=20, output_tokens=8, total_tokens=28),
            ApprovalRequest(id='AP-audit', type='REFUND', session_id=session['sessionId'], order_id=order_id,
                            status='APPROVED', operator='ADM-audit', created_at_ms=1300, decided_at_ms=1400,
                            execution_status='NOT_APPLICABLE', execution_attempts=0),
            CsatSurvey(session_id=session['sessionId'], scope_id='default', score=4, comment='还可以',
                       invited_at_ms=1300, submitted_at_ms=1500),
            AdminAccount(id='ADM-audit', username='audit-admin', password_hash='unused', nickname='主管', role='ADMIN',
                         enabled=True, session_epoch=0),
            AdminAccount(id='AGENT-audit', username='audit-agent', password_hash='unused', nickname='坐席',
                         role='AGENT', enabled=True, session_epoch=0),
        ])
        db.commit()
        admin_auth = {'Authorization': admin_security.issue_admin_token(db.get(AdminAccount, 'ADM-audit'))}
        agent_auth = {'Authorization': admin_security.issue_admin_token(db.get(AdminAccount, 'AGENT-audit'))}

    assert client.get('/api/system/ai-audit/page').status_code == 401
    assert client.get('/api/system/ai-audit/page', headers=agent_auth).status_code == 403
    page = client.get('/api/system/ai-audit/page', headers=admin_auth).json()['data']
    assert page['total'] == 1 and page['list'][0]['id'] == 'OBS-audit'
    row = page['list'][0]
    assert row['username'] == 'ai-audit-customer' and row['question'] == '我的退款到哪一步了？'
    assert row['answerPreview'] == '退款正在审批中。' and row['status'] == 'SUCCEEDED'
    assert row['ticketStatus'] == 'AI_SERVING' and row['durationMs'] == 500 and row['totalTokens'] == 28
    assert client.get('/api/system/ai-audit/page', headers=admin_auth,
                      params={'status': 'FAILED'}).json()['data']['total'] == 0
    assert client.get('/api/system/ai-audit/page', headers=admin_auth, params={'status': 'BROKEN'}).status_code == 400
    assert client.get('/api/system/ai-audit/page', headers=admin_auth,
                      params={'keyword': 'audit-customer'}).json()['data']['total'] == 1
    assert client.get('/api/system/ai-audit/page', headers=admin_auth,
                      params={'sessionId': 'missing'}).json()['data']['total'] == 0

    detail = client.get('/api/system/ai-audit/OBS-audit', headers=admin_auth).json()['data']
    assert detail['answer'] == '退款正在审批中。' and detail['ticket']['id'] == session['ticketId']
    assert detail['ticket']['status'] == 'AI_SERVING'
    assert [event['eventType'] for event in detail['events']] == ['CREATE']
    assert detail['events'][0]['actorType'] == 'USER'
    assert detail['approvals'][0]['id'] == 'AP-audit' and detail['approvals'][0]['decidedBy'] == 'ADM-audit'
    assert detail['csat']['score'] == 4 and detail['csat']['comment'] == '还可以'
    assert re.fullmatch(r'\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}', detail['csat']['submittedAt'])
    assert detail['captureWarnings'] and detail['totalTokens'] == 28
    assert client.get('/api/system/ai-audit/OBS-missing', headers=admin_auth).status_code == 404
    assert client.get('/api/system/ai-audit/OBS-audit', headers=agent_auth).status_code == 403

    menu = client.get('/api/menu/routes', headers=admin_auth).json()['data']
    assert any(child['path'] == '/system/ai-audit' for group in menu for child in group['children'])
    menu = client.get('/api/menu/routes', headers=agent_auth).json()['data']
    assert all(child['path'] != '/system/ai-audit' for group in menu for child in group['children'])


def test_admin_business_outcome_summarizes_sessions_and_missing_cost(client):
    owner = signup(client, 'outcome-customer')
    session = client.post('/api/customer/user/sessions', headers=headers(owner)).json()
    with SessionLocal() as db:
        db.add_all([
            Message(message_id='MSG-outcome-1', session_id=session['sessionId'], ticket_id=session['ticketId'],
                    sender_type='USER', sender_id=owner['userId'], content='订单怎么退货？', created_at_ms=10000),
            Message(message_id='MSG-outcome-2', session_id=session['sessionId'], ticket_id=session['ticketId'],
                    sender_type='USER', sender_id=owner['userId'], content='订单怎么退货？', created_at_ms=10500),
            ModelCallObservation(id='OBS-outcome-1', session_id=session['sessionId'], message_id='MSG-outcome-1',
                                 model_name='test-model', started_at_ms=10100, finished_at_ms=10400,
                                 status='SUCCEEDED', input_tokens=12, output_tokens=6, total_tokens=18),
            ModelCallObservation(id='OBS-outcome-2', session_id=session['sessionId'], message_id='MSG-outcome-2',
                                 model_name='test-model', started_at_ms=10600, finished_at_ms=10900,
                                 status='FAILED', input_tokens=None, output_tokens=None, total_tokens=None),
            TicketEvent(ticket_id=session['ticketId'], event_type='REQUEST_HANDOFF', from_status='AI_SERVING',
                        to_status='WAITING_AGENT', actor_type='USER', actor_id=owner['userId'], created_at_ms=10600),
            TicketEvent(ticket_id=session['ticketId'], event_type='MARK_RESOLVED', from_status='PROCESSING',
                        to_status='WAITING_CONFIRM', actor_type='AGENT', actor_id='AGENT-outcome', created_at_ms=10700),
            TicketEvent(ticket_id=session['ticketId'], event_type='CONFIRM', from_status='WAITING_CONFIRM',
                        to_status='RESOLVED', actor_type='USER', actor_id=owner['userId'], created_at_ms=10800),
            CsatSurvey(session_id=session['sessionId'], scope_id='default', score=5, comment='解决了',
                       invited_at_ms=10700, submitted_at_ms=10800),
            AdminAccount(id='ADM-outcome', username='outcome-admin', password_hash='unused', nickname='主管',
                         role='ADMIN', enabled=True, session_epoch=0),
            AdminAccount(id='AGENT-outcome', username='outcome-agent', password_hash='unused', nickname='坐席',
                         role='AGENT', enabled=True, session_epoch=0),
        ])
        db.commit()
        admin_auth = {'Authorization': admin_security.issue_admin_token(db.get(AdminAccount, 'ADM-outcome'))}
        agent_auth = {'Authorization': admin_security.issue_admin_token(db.get(AdminAccount, 'AGENT-outcome'))}

    window = {'fromMs': 9000, 'toMs': 20000}
    assert client.get('/api/business-outcomes/summary', params=window).status_code == 401
    assert client.get('/api/business-outcomes/summary', headers=agent_auth, params=window).status_code == 403
    assert client.get('/api/business-outcomes/summary', headers=admin_auth,
                      params={'fromMs': 20000, 'toMs': 9000}).status_code == 400
    summary = client.get('/api/business-outcomes/summary', headers=admin_auth, params=window).json()['data']
    assert summary['totalSessions'] == 1 and summary['totalCalls'] == 2
    assert summary['successfulSessions'] == 0 and summary['successfulSessionRate'] == 0
    assert summary['handoffSessions'] == 1 and summary['autoResolvedProxySessions'] == 0
    assert summary['confirmRequestedSessions'] == 1 and summary['userConfirmedSessions'] == 1
    assert summary['userConfirmedRate'] == 1
    assert summary['askedQuestions'] == 2 and summary['repeatedQuestions'] == 1
    assert summary['repeatedQuestionRate'] == 0.5
    assert summary['totalTokens'] == 18 and summary['tokenAvailability']['status'] == 'PARTIAL'
    assert summary['averageCsat'] == 5 and summary['csatSatisfiedRate'] == 1
    assert summary['csatUnansweredRate'] == 0 and summary['csatResponseRate'] == 1
    assert summary['totalCost'] is None and summary['costAvailability']['status'] == 'UNAVAILABLE'
    assert summary['costPerAutoResolvedSession'] is None
    assert summary['definitions']['autoResolvedProxy']

    sessions = client.get('/api/business-outcomes/sessions', headers=admin_auth,
                          params={**window, 'page': 1, 'size': 20}).json()['data']
    assert sessions['total'] == 1 and sessions['page'] == 1 and sessions['size'] == 20
    record = sessions['records'][0]
    assert record['sessionId'] == session['sessionId'] and record['callCount'] == 2
    assert record['successful'] is False and record['handedOff'] is True
    assert record['autoResolvedProxy'] is False and record['totalTokens'] == 18
    assert record['tokenAvailability']['status'] == 'PARTIAL' and record['csatScore'] == 5
    assert record['modelCost'] is None and record['costAvailability']['status'] == 'UNAVAILABLE'
    assert client.get('/api/business-outcomes/sessions', headers=admin_auth,
                      params={**window, 'agentCode': 'other-agent'}).json()['data']['total'] == 0
    assert client.get('/api/business-outcomes/sessions', headers=admin_auth,
                      params={**window, 'page': 2, 'size': 20}).json()['data']['records'] == []

    menu = client.get('/api/menu/routes', headers=admin_auth).json()['data']
    assert any(child['path'] == '/ops/business-outcome' for group in menu for child in group['children'])
    menu = client.get('/api/menu/routes', headers=agent_auth).json()['data']
    assert all(child['path'] != '/ops/business-outcome' for group in menu for child in group['children'])


def test_semantic_cache_fails_closed_even_when_configured(client, monkeypatch):
    from types import SimpleNamespace
    from sqlalchemy import func, select
    from app import semantic_cache
    monkeypatch.setattr(semantic_cache, 'settings', SimpleNamespace(
        semantic_cache_enabled=True, embedding_model='test-embedding',
        model_base_url='https://example.invalid/v1', model_api_key='test-key',
        semantic_cache_threshold=0.9, semantic_cache_ttl_days=7))
    async def forbidden_embed(*_args):
        raise AssertionError('disabled cache must not call an embedding provider')
    monkeypatch.setattr(semantic_cache, 'embed', forbidden_embed)
    with SessionLocal() as db:
        db.add(SemanticCacheEntry(scope_id='default', intent='consult', question='如何申请退货',
                                  answer='客户李先生的私人处理结果', embedding='[1.0, 0.0]',
                                  model_name='old-model', hit_count=0, created_at_ms=1,
                                  last_hit_at_ms=0, expires_at_ms=9_000_000_000_000))
        db.commit()
    assert semantic_cache.enabled() is False
    assert asyncio.run(semantic_cache.lookup('如何申请退货')) is None
    asyncio.run(semantic_cache.store('如何申请退货', '客户王女士的私人处理结果'))
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(SemanticCacheEntry)) == 1
        assert db.query(SemanticCacheEntry).one().hit_count == 0


def test_semantic_cache_does_not_cross_customers_or_bypass_agent_actions(client, monkeypatch):
    first = signup(client, 'cache-isolation-first')
    second = signup(client, 'cache-isolation-second')
    sessions = [client.post('/api/customer/user/sessions', headers=headers(user)).json() for user in (first, second)]
    calls = []
    async def answer(user_id, history, *_context):
        calls.append((user_id, history[-1]['content']))
        return '这是客户甲的私有答复' if user_id == first['userId'] else '这是客户乙的私有答复'
    monkeypatch.setattr(agent, 'answer', answer)
    from app import semantic_cache
    monkeypatch.setattr(semantic_cache, 'enabled', lambda: True)
    async def forbidden_cache(*_args):
        raise AssertionError('chat must not read or write shared cache')
    monkeypatch.setattr(semantic_cache, 'lookup', forbidden_cache)
    monkeypatch.setattr(semantic_cache, 'store', forbidden_cache)
    replies = []
    for user, session in zip((first, second), sessions):
        with client.websocket_connect('/ws/user?token=' + user['token']) as ws:
            ws.send_json({'type': 'chat', 'data': {'sessionId': session['sessionId'],
                         'content': '请申请发票', 'clientMsgId': 'cache-test'}})
            assert ws.receive_json()['type'] == 'chat_accepted'
            result = ws.receive_json()
            assert result['type'] == 'chat_done'
            replies.append(result['data']['content'])
    assert replies == ['这是客户甲的私有答复', '这是客户乙的私有答复']
    assert len(calls) == 2

def test_admin_semantic_cache_board_scopes_and_eviction(client):
    with SessionLocal() as db:
        db.add_all([
            SemanticCacheEntry(scope_id='default', intent='consult', question='如何申请退货',
                               answer='可以在订单页申请退货', embedding='[1.0, 0.0]', model_name='test-embedding',
                               hit_count=3, created_at_ms=1000, last_hit_at_ms=2000, expires_at_ms=9000),
            SemanticCacheEntry(scope_id='default', intent='consult', question='门店地址在哪',
                               answer='在官网站点查询', embedding='[0.0, 1.0]', model_name='test-embedding',
                               hit_count=0, created_at_ms=1100, last_hit_at_ms=0, expires_at_ms=9000),
            AdminAccount(id='ADM-cache', username='cache-admin', password_hash='unused', nickname='主管',
                         role='ADMIN', enabled=True, session_epoch=0),
            AdminAccount(id='AGENT-cache', username='cache-agent', password_hash='unused', nickname='坐席',
                         role='AGENT', enabled=True, session_epoch=0),
        ])
        db.commit()
        admin_auth = {'Authorization': admin_security.issue_admin_token(db.get(AdminAccount, 'ADM-cache'))}
        agent_auth = {'Authorization': admin_security.issue_admin_token(db.get(AdminAccount, 'AGENT-cache'))}

    assert client.get('/api/ops/semantic-cache/scopes').status_code == 401
    assert client.get('/api/ops/semantic-cache/scopes', headers=agent_auth).status_code == 403
    scopes = client.get('/api/ops/semantic-cache/scopes', headers=admin_auth).json()['data']
    assert scopes == [{'scopeId': 'default', 'entries': 2}]
    rows = client.get('/api/ops/semantic-cache/list', headers=admin_auth,
                      params={'scopeId': 'default'}).json()['data']
    assert [row['question'] for row in rows] == ['如何申请退货', '门店地址在哪']
    assert rows[0]['hitCount'] == 3 and rows[0]['questionVector'] is None
    assert client.get('/api/ops/semantic-cache/list', headers=admin_auth,
                      params={'scopeId': 'missing'}).json()['data'] == []
    entry_id = rows[1]['id']
    assert client.delete(f'/api/ops/semantic-cache/{entry_id}', headers=agent_auth).status_code == 403
    assert client.delete(f'/api/ops/semantic-cache/{entry_id}', headers=admin_auth).json()['data'] is True
    assert client.delete(f'/api/ops/semantic-cache/{entry_id}', headers=admin_auth).json()['data'] is False
    assert client.delete('/api/ops/semantic-cache/scope/default', headers=admin_auth).json()['data'] == 1
    assert client.get('/api/ops/semantic-cache/scopes', headers=admin_auth).json()['data'] == []

    menu = client.get('/api/menu/routes', headers=admin_auth).json()['data']
    assert any(child['path'] == '/ops/semantic-cache' for group in menu for child in group['children'])
    menu = client.get('/api/menu/routes', headers=agent_auth).json()['data']
    assert all(child['path'] != '/ops/semantic-cache' for group in menu for child in group['children'])


def test_chat_agent_queries_current_demo_membership(client, monkeypatch):
    import json
    from types import SimpleNamespace
    owner = signup(client, 'member-chat')
    session = client.post('/api/customer/user/sessions', headers=headers(owner)).json()
    captured = {}
    monkeypatch.setattr(agent, 'answer', ORIGINAL_AGENT_ANSWER)
    monkeypatch.setattr(agent, 'settings', SimpleNamespace(model_base_url='https://example.invalid/v1',
                                                            model='test-model', model_api_key='test-only-key'))
    monkeypatch.setattr(agent, 'ChatOpenAI', lambda **kwargs: object())
    class FakeAgent:
        async def ainvoke(self, data, config):
            query = next(item for item in captured['tools'] if item.name == 'query_my_points')
            captured['result'] = json.loads(query.invoke({}))
            return {'messages': [SimpleNamespace(type='ai', tool_calls=[], text='演示积分为零。')]}
    def fake_create(**kwargs):
        captured['tools'] = kwargs['tools']
        return FakeAgent()
    monkeypatch.setattr(agent, 'create_deep_agent', fake_create)
    _, bot_id = chat_exchange(client, owner, session['sessionId'], 'member-chat-msg', '我有多少积分')
    assert bot_id and captured['result']['member']['points'] == 0
    assert '演示' in captured['result']['note']


def test_membership_tools_only_read_current_user_and_handle_missing_and_errors(client, monkeypatch):
    import json
    from decimal import Decimal
    from app import member
    from app.models import DemoMember
    owner = signup(client, 'member-owner')
    other = signup(client, 'member-other')
    with SessionLocal() as db:
        item = db.get(DemoMember, owner['userId'])
        assert item and item.level == '演示会员' and item.points == 0
        item.points = 1280
        item.points_expiring = 200
        item.level = '演示黄金'
        item.benefits = '演示权益'
        item.next_level = '演示铂金'
        item.upgrade_gap = Decimal('500.00')
        db.commit()
    assert client.get('/api/customer/user/membership').status_code == 401
    own = client.get('/api/customer/user/membership', headers=headers(owner)).json()
    assert own['member']['points'] == 1280 and '演示' in own['note']
    assert client.get('/api/customer/user/membership', headers=headers(other)).json()['member']['points'] == 0
    tools = {tool.name: tool for tool in member.membership_tools(owner['userId'])}
    assert json.loads(tools['query_my_points'].invoke({}))['member'] == {'points': 1280, 'pointsExpiring': 200}
    level = json.loads(tools['query_my_member_level'].invoke({}))['member']
    assert level == {'level': '演示黄金', 'benefits': '演示权益', 'nextLevel': '演示铂金', 'upgradeGap': '500.00'}
    assert json.loads(member.membership_tools(other['userId'])[0].invoke({}))['member']['points'] == 0
    assert json.loads(member.membership_tools('missing-user')[0].invoke({}))['member'] is None
    monkeypatch.setattr(member, 'SessionLocal', lambda: (_ for _ in ()).throw(SQLAlchemyError('secret SQL')))
    failure = tools['query_my_points'].invoke({})
    assert '暂时不可用' in failure and 'secret SQL' not in failure


def test_chat_agent_can_recall_faq_with_source(client, monkeypatch):
    import json
    from types import SimpleNamespace
    from app.models import Knowledge
    owner = signup(client, 'faq-chat')
    session = client.post('/api/customer/user/sessions', headers=headers(owner)).json()
    with SessionLocal() as db:
        db.add(Knowledge(question='物流如何查询', answer='请查看订单', keywords='物流', source='演示物流政策'))
        db.commit()
    captured = {}
    monkeypatch.setattr(agent, 'answer', ORIGINAL_AGENT_ANSWER)
    monkeypatch.setattr(agent, 'settings', SimpleNamespace(model_base_url='https://example.invalid/v1',
                                                            model='test-model', model_api_key='test-only-key'))
    monkeypatch.setattr(agent, 'ChatOpenAI', lambda **kwargs: object())
    class FakeAgent:
        async def ainvoke(self, data, config):
            query = next(item for item in captured['tools'] if item.name == 'search_faq')
            captured['result'] = json.loads(query.invoke({'query': '物流怎么查'}))
            return {'messages': [SimpleNamespace(type='ai', tool_calls=[], text='演示物流政策：请查看订单。')]}
    def fake_create(**kwargs):
        captured['tools'] = kwargs['tools']
        return FakeAgent()
    monkeypatch.setattr(agent, 'create_deep_agent', fake_create)
    _, bot_id = chat_exchange(client, owner, session['sessionId'], 'faq-chat-msg', '物流怎么查')
    assert bot_id and captured['result']['hits'][0]['source'] == '演示物流政策'


def test_managed_push_sync_creates_immutable_versions_and_enforces_quality(client):
    import json
    from app.faq_recall import search_faq
    from app.models import (ManagedKnowledgeDocument, ManagedKnowledgeRevision, ManagedKnowledgeSource,
                            ManagedKnowledgeVersionDocument)
    with SessionLocal() as db:
        admin_account = AdminAccount(id='ADM-kb', username='kb-admin', password_hash='unused',
                                     nickname='管理员', role='ADMIN', enabled=True, session_epoch=0)
        agent_account = AdminAccount(id='AGT-kb', username='kb-agent', password_hash='unused',
                                     nickname='坐席', role='AGENT', enabled=True, session_epoch=0)
        db.add_all([admin_account, agent_account])
        db.commit()
        auth = {'Authorization': admin_security.issue_admin_token(admin_account)}
        agent_auth = {'Authorization': admin_security.issue_admin_token(agent_account)}
    root = '/api/ops/managed-knowledge'
    create = {'requestId': str(uuid4()), 'name': '售后知识'}
    assert client.get(root + '/bases').status_code == 401
    assert client.post(root + '/bases', json=create, headers=agent_auth).status_code == 403
    admin_menu = client.get('/api/menu/routes', headers=auth).json()['data']
    assert any(child['path'] == '/aiconfig/managed-knowledge' for group in admin_menu for child in group['children'])
    agent_menu = client.get('/api/menu/routes', headers=agent_auth).json()['data']
    assert all(child['path'] != '/aiconfig/managed-knowledge' for group in agent_menu for child in group['children'])
    created = client.post(root + '/bases', json=create, headers=auth).json()['data']
    assert client.post(root + '/bases', json=create, headers=auth).json()['data'] == created
    assert client.post(root + '/bases', json={**create, 'name': '其他'}, headers=auth).status_code == 409
    base_id = created['id']
    acl = {'mode': 'RESTRICTED', 'allowedSubjectTypes': ['USER'], 'allowedSubjectIds': ['U-private'],
           'allowedChannels': ['app']}
    source_data = {'requestId': str(uuid4()), 'sourceCode': 'orders', 'sourceName': '订单知识',
                   'qualityThreshold': '0.8', 'defaultAcl': acl}
    source_url = f'{root}/bases/{base_id}/sources'
    source = client.post(source_url, json=source_data, headers=auth).json()['data']
    assert source['defaultAcl'] == acl and source['currentCheckpoint'] is None
    assert client.post(source_url, json=source_data, headers=auth).json()['data'] == source
    assert client.post(source_url, json={**source_data, 'requestId': str(uuid4())}, headers=auth).status_code == 409
    bad_acl = {'mode': 'RESTRICTED', 'allowedSubjectTypes': [], 'allowedSubjectIds': [], 'allowedChannels': []}
    assert client.post(source_url, json={**source_data, 'requestId': str(uuid4()), 'sourceCode': 'bad',
                                        'defaultAcl': bad_acl}, headers=auth).status_code == 400
    sync_url = f"{source_url}/{source['id']}/sync"
    first = {'requestId': 'run-1', 'expectedCheckpoint': None, 'checkpoint': 'v1', 'fullSnapshot': True,
             'expectedDocumentCount': 2, 'documents': [
                 {'operation': 'UPSERT', 'externalId': 'A', 'title': '私人订单政策', 'content': '私有知识一'},
                 {'operation': 'UPSERT', 'externalId': 'a', 'title': '另一个政策', 'content': '私有知识二'},
             ]}
    response = client.post(sync_url, json=first, headers=auth)
    assert response.status_code == 200
    run = response.json()['data']
    assert run['published'] is False and run['upsertedCount'] == 2 and run['qualityScore'] == '1.0000'
    assert client.post(sync_url, json=first, headers=auth).json()['data'] == run
    assert client.post(sync_url, json={**first, 'checkpoint': 'different'}, headers=auth).status_code == 409
    assert client.post(sync_url, json={**first, 'requestId': 'stale', 'checkpoint': 'v2'}, headers=auth).status_code == 409
    duplicate = {**first, 'requestId': 'duplicate', 'expectedCheckpoint': 'v1', 'checkpoint': 'v2',
                 'documents': [first['documents'][0], first['documents'][0]]}
    assert client.post(sync_url, json=duplicate, headers=auth).status_code == 400
    quality_failure = {**first, 'requestId': 'bad-quality', 'expectedCheckpoint': 'v1', 'checkpoint': 'v2',
                       'documents': [first['documents'][0]]}
    assert client.post(sync_url, json=quality_failure, headers=auth).status_code == 400
    assert client.get(source_url, headers=auth).json()['data'][0]['currentCheckpoint'] == 'v1'
    with SessionLocal() as db:
        assert db.query(ManagedKnowledgeDocument).count() == 2
        assert db.query(ManagedKnowledgeRevision).count() == 2
    second = {'requestId': 'run-2', 'expectedCheckpoint': 'v1', 'checkpoint': 'v2', 'fullSnapshot': False,
              'expectedDocumentCount': 1, 'documents': [
                  {'operation': 'UPSERT', 'externalId': 'A', 'title': '私人订单政策', 'content': '更新后的私有知识'},
                  {'operation': 'DELETE', 'externalId': 'a'},
              ]}
    result = client.post(sync_url, json=second, headers=auth)
    assert result.status_code == 200 and result.json()['data']['deletedCount'] == 1
    versions = client.get(f'{root}/bases/{base_id}/versions', headers=auth).json()['data']
    assert [item['versionNo'] for item in versions] == [2, 1]
    assert [item['documentCount'] for item in versions] == [1, 2]
    with SessionLocal() as db:
        first_links = db.query(ManagedKnowledgeVersionDocument).filter_by(version_id=versions[1]['id']).all()
        old_contents = {db.get(ManagedKnowledgeRevision, link.revision_id).content for link in first_links}
        assert old_contents == {'私有知识一', '私有知识二'}
        old_acl = json.loads(db.get(ManagedKnowledgeRevision, first_links[0].revision_id).acl_json)
        assert old_acl == acl
    assert json.loads(search_faq.invoke({'query': '私人订单政策'}))['hits'] == []
    assert len(client.get(f"{source_url}/{source['id']}/runs", headers=auth).json()['data']) == 2
    restricted_version = versions[0]['id']
    check = client.get(f'{root}/bases/{base_id}/versions/{restricted_version}/publish-check', headers=auth).json()['data']
    assert check == {'versionId': restricted_version, 'versionNo': 2, 'searchableDocumentCount': 0,
                     'skippedDocumentCount': 1, 'ready': False}
    published = client.post(f'{root}/bases/{base_id}/versions/{restricted_version}/publish', headers=auth)
    assert published.status_code == 200
    assert published.json()['data']['projectedDocumentCount'] == 0
    assert published.json()['data']['skippedDocumentCount'] == 1
    assert json.loads(search_faq.invoke({'query': '私人订单政策'}))['hits'] == []
    assert client.post(f'{root}/bases/{base_id}/versions/{restricted_version}/publish',
                       headers=agent_auth).status_code == 403


def test_managed_knowledge_publish_projects_public_documents_and_enforces_intersection(client):
    import json
    from app.faq_recall import search_faq
    from app.models import ManagedKnowledgeProjection, ManagedKnowledgeProjectionDocument
    with SessionLocal() as db:
        account = AdminAccount(id='ADM-publish', username='publish-admin', password_hash='unused',
                               nickname='管理员', role='ADMIN', enabled=True, session_epoch=0)
        db.add(account)
        db.commit()
        auth = {'Authorization': admin_security.issue_admin_token(account)}
    root = '/api/ops/managed-knowledge'
    base_id = client.post(f'{root}/bases', json={'requestId': str(uuid4()), 'name': '发布知识库'},
                          headers=auth).json()['data']['id']
    public_source = client.post(f'{root}/bases/{base_id}/sources', json={
        'requestId': str(uuid4()), 'sourceCode': 'public', 'sourceName': '公开知识源'}, headers=auth).json()['data']
    private_acl = {'mode': 'RESTRICTED', 'allowedSubjectTypes': ['USER'], 'allowedSubjectIds': ['U-1'],
                   'allowedChannels': []}
    private_source = client.post(f'{root}/bases/{base_id}/sources', json={
        'requestId': str(uuid4()), 'sourceCode': 'private', 'sourceName': '受限知识源',
        'defaultAcl': private_acl}, headers=auth).json()['data']
    public_sync = f"{root}/bases/{base_id}/sources/{public_source['id']}/sync"
    first = {'requestId': 'pub-1', 'expectedCheckpoint': None, 'checkpoint': 'p1', 'fullSnapshot': True,
             'expectedDocumentCount': 1, 'documents': [{'operation': 'UPSERT', 'externalId': 'A',
                'title': '退货政策', 'content': '签收后七天内可以申请退货，请在订单页提交申请。'}]}
    version_one = client.post(public_sync, json=first, headers=auth).json()['data']['knowledgeBaseVersionId']
    assert json.loads(search_faq.invoke({'query': '签收后申请退货'}))['hits'] == []
    check = client.get(f'{root}/bases/{base_id}/versions/{version_one}/publish-check', headers=auth).json()['data']
    assert check['searchableDocumentCount'] == 1 and check['skippedDocumentCount'] == 0 and check['ready'] is True
    documents = client.get(f'{root}/bases/{base_id}/versions/{version_one}/documents',
                           headers=auth).json()['data']
    assert documents['total'] == 1 and documents['list'][0]['projectable'] is True
    assert documents['list'][0]['aclMode'] == 'PUBLIC'
    revision_id = documents['list'][0]['revisionId']
    preview = client.get(f'{root}/bases/{base_id}/versions/{version_one}/documents/{revision_id}/preview',
                         headers=auth).json()['data']
    assert preview['title'] == '退货政策' and preview['truncated'] is False
    assert client.get(f'{root}/bases/{base_id}/versions/{version_one}/documents/999999/preview',
                      headers=auth).status_code == 404
    private_version = client.post(f"{root}/bases/{base_id}/sources/{private_source['id']}/sync", json={
        'requestId': 'priv-1', 'checkpoint': 's1', 'fullSnapshot': True, 'documents': [
            {'operation': 'UPSERT', 'externalId': 'P', 'title': '内部政策', 'content': '签收后内部处理流程'}]},
        headers=auth).json()['data']['knowledgeBaseVersionId']
    published = client.post(f'{root}/bases/{base_id}/versions/{private_version}/publish', headers=auth).json()['data']
    assert published['versionId'] == private_version and published['versionNo'] == 2
    assert published['projectedDocumentCount'] == 1 and published['skippedDocumentCount'] == 1
    hits = json.loads(search_faq.invoke({'query': '签收后申请退货'}))['hits']
    assert hits == [{'question': '退货政策', 'answer': '签收后七天内可以申请退货，请在订单页提交申请。',
                     'source': '公开知识源'}]
    assert json.loads(search_faq.invoke({'query': '签收内部处理流程'}))['hits'] == []
    assert json.loads(search_faq.invoke({'query': '内部政策'}))['hits'] == []
    versions = client.get(f'{root}/bases/{base_id}/versions', headers=auth).json()['data']
    assert {item['versionNo']: item['published'] for item in versions} == {2: True, 1: False}
    runs = client.get(f"{root}/bases/{base_id}/sources/{public_source['id']}/runs", headers=auth).json()['data']
    assert runs[0]['published'] is False
    projections = client.get(f'{root}/bases/{base_id}/projections', headers=auth).json()['data']
    assert len(projections) == 1 and projections[0]['versionId'] == private_version
    published_again = client.post(f'{root}/bases/{base_id}/versions/{private_version}/publish',
                                  headers=auth).json()['data']
    assert {key: value for key, value in published_again.items() if key not in ('projectedAtMs', 'revision')} == \
        {key: value for key, value in published.items() if key not in ('projectedAtMs', 'revision')}
    assert published_again['revision'] == 2
    # 快照修订与当前修订都需公开：把当前修订改为受限后重新发布旧快照，公开文档不再进入检索副本。
    client.post(public_sync, json={'requestId': 'pub-2', 'expectedCheckpoint': 'p1', 'checkpoint': 'p2',
        'documents': [{'operation': 'UPSERT', 'externalId': 'A', 'title': '退货政策',
                       'content': '签收后七天内可以申请退货，请在订单页提交申请。', 'acl': private_acl}]},
        headers=auth)
    withheld = client.post(f'{root}/bases/{base_id}/versions/{version_one}/publish', headers=auth).json()['data']
    assert withheld['projectedDocumentCount'] == 0 and withheld['skippedDocumentCount'] == 1
    assert json.loads(search_faq.invoke({'query': '签收后申请退货'}))['hits'] == []
    check = client.get(f'{root}/bases/{base_id}/versions/{version_one}/publish-check', headers=auth).json()['data']
    assert check['searchableDocumentCount'] == 0 and check['ready'] is False
    with SessionLocal() as db:
        projections_rows = db.query(ManagedKnowledgeProjection).filter_by(base_id=base_id).all()
        assert len(projections_rows) == 1
        assert db.query(ManagedKnowledgeProjectionDocument).filter_by(
            projection_id=projections_rows[0].id).count() == 0
    assert client.post(f'{root}/bases/{base_id}/versions/999999/publish', headers=auth).status_code == 404
    assert client.get(f'{root}/bases/999999/projections', headers=auth).status_code == 404


def test_admin_faq_write_rechecks_revoked_identity_and_role(client):
    from app import admin_faq
    from app.models import Knowledge
    from sqlalchemy import inspect
    assert any(index['name'] == 'ix_knowledge_faq_creation_key' and index['unique']
               for index in inspect(engine).get_indexes('knowledge_faq'))
    with SessionLocal() as db:
        account = AdminAccount(id='ADM-faq-revoked', username='faq-revoked', password_hash='unused',
                               nickname='管理员', role='ADMIN', enabled=True, session_epoch=0)
        db.add(account)
        db.commit()
        db.refresh(account)
        db.expunge(account)
    payload = {'requestId': str(uuid4()), 'question': '安全问题', 'answer': '演示答案', 'enabled': True}
    app.dependency_overrides[admin_faq.can_edit] = lambda: account
    try:
        with SessionLocal() as db:
            db.get(AdminAccount, account.id).session_epoch = 1
            db.commit()
        assert client.post('/api/ops/local-faq', json=payload).status_code == 401
        with SessionLocal() as db:
            current = db.get(AdminAccount, account.id)
            current.session_epoch = 0
            current.role = 'AGENT'
            db.commit()
        assert client.post('/api/ops/local-faq', json=payload).status_code == 403
        with SessionLocal() as db:
            assert db.query(Knowledge).count() == 0
    finally:
        app.dependency_overrides.pop(admin_faq.can_edit, None)


def test_admin_faq_lifecycle_is_authorized_idempotent_audited_and_affects_recall(client):
    import json
    from app.faq_recall import search_faq
    from app.models import FaqChangeEvent
    with SessionLocal() as db:
        admin_account = AdminAccount(id='ADM-faq', username='faq-admin', password_hash='unused',
                                     nickname='管理员', role='ADMIN', enabled=True, session_epoch=0)
        agent_account = AdminAccount(id='AGT-faq', username='faq-agent', password_hash='unused',
                                     nickname='坐席', role='AGENT', enabled=True, session_epoch=0)
        db.add_all([admin_account, agent_account])
        db.commit()
        admin_auth = {'Authorization': admin_security.issue_admin_token(admin_account)}
        agent_auth = {'Authorization': admin_security.issue_admin_token(agent_account)}
    base = '/api/ops/local-faq'
    payload = {'requestId': str(uuid4()), 'question': '物流如何查询', 'answer': '请查看物流页面',
               'keywords': '物流,快递', 'source': '客服演示手册', 'enabled': False}
    assert client.get(base).status_code == 401
    assert client.get(base, headers=agent_auth).status_code == 403
    assert client.post(base, json=payload, headers=agent_auth).status_code == 403
    created = client.post(base, json=payload, headers=admin_auth)
    assert created.status_code == 200
    row = created.json()['data']
    assert row['revision'] == 1 and row['enabled'] is False
    assert client.post(base, json=payload, headers=admin_auth).json()['data'] == row
    assert client.post(base, json={**payload, 'answer': '不同答案'}, headers=admin_auth).status_code == 409
    implicit_disabled = {k: v for k, v in payload.items() if k != 'enabled'}
    implicit_disabled['requestId'] = str(uuid4())
    implicit_disabled['question'] = '另一条演示问题'
    implicit_row = client.post(base, json=implicit_disabled, headers=admin_auth).json()['data']
    assert implicit_row['enabled'] is False
    assert client.get(base, headers=admin_auth, params={'keyword': '%'}).json()['data']['total'] == 0
    assert json.loads(search_faq.invoke({'query': '物流怎么查'}))['hits'] == []
    update_url = f"{base}/{row['id']}"
    enabled = client.put(update_url, json={**payload, 'revision': 1, 'enabled': True}, headers=admin_auth)
    assert enabled.status_code == 200 and enabled.json()['data']['revision'] == 2
    hits = json.loads(search_faq.invoke({'query': '物流怎么查'}))['hits']
    assert len(hits) == 1 and hits[0]['source'] == '客服演示手册'
    assert client.put(update_url, json={**payload, 'revision': 1}, headers=admin_auth).status_code == 409
    assert client.delete(update_url, params={'revision': 1}, headers=admin_auth).status_code == 409
    assert client.delete(update_url, params={'revision': 2}, headers=admin_auth).status_code == 200
    assert client.get(base, headers=admin_auth).json()['data']['total'] == 1
    assert json.loads(search_faq.invoke({'query': '物流怎么查'}))['hits'] == []
    assert client.post(base, json=payload, headers=admin_auth).status_code == 409
    with SessionLocal() as db:
        events = db.query(FaqChangeEvent).order_by(FaqChangeEvent.id).all()
        assert [(e.action, e.revision, e.actor_id) for e in events] == [
            ('CREATE', 1, 'ADM-faq'), ('CREATE', 1, 'ADM-faq'),
            ('UPDATE', 2, 'ADM-faq'), ('DELETE', 3, 'ADM-faq')]
    logs = client.get('/api/system/log', headers=admin_auth).json()['data']['list']
    assert {'新建 FAQ', '修改 FAQ', '删除 FAQ'} <= {item['operation'] for item in logs}
    menu = client.get('/api/menu/routes', headers=admin_auth).json()['data']
    assert any(child['path'] == '/aiconfig/local-faq' for group in menu for child in group['children'])
    menu = client.get('/api/menu/routes', headers=agent_auth).json()['data']
    assert all(child['path'] != '/aiconfig/local-faq' for group in menu for child in group['children'])
    assert client.post(base, json={**payload, 'requestId': str(uuid4()), 'answer': '😀' * 20000}, headers=admin_auth).status_code == 400
    invalid = json.dumps({**payload, 'requestId': str(uuid4()), 'question': 'x\ud800'}, ensure_ascii=True)
    invalid_response = client.post(base, content=invalid, headers={**admin_auth, 'Content-Type': 'application/json'})
    assert invalid_response.status_code == 422 and 'input' not in invalid_response.json()['detail'][0]


def test_faq_recall_filters_noise_prioritizes_keywords_and_preserves_sources(client, monkeypatch):
    import json
    from app import faq_recall
    from app.models import Knowledge
    assert faq_recall.key_terms('还可以退货吗') == ['退货']
    assert faq_recall.key_terms('售  后 怎么申请') == ['售后', '申请']
    assert faq_recall.key_terms('怎么') == []
    with SessionLocal() as db:
        db.add_all([Knowledge(question=f'物流信息 {i}', answer='物流信息', source='旧资料') for i in range(105)])
        db.add_all([
            Knowledge(question='物流退货步骤', answer='查看订单记录', source='客服手册'),
            Knowledge(question='如何申请退款', answer='请提交申请', keywords='退款,售后', source='退款政策'),
            Knowledge(question='支付方式', answer='支持付款', source=None),
        ])
        db.commit()
    result = json.loads(faq_recall.search_faq.invoke({'query': '物流退货'}))
    assert result['hits'][0]['question'] == '物流退货步骤'
    assert result['hits'][0]['source'] == '客服手册'
    assert all('物流信息' not in hit['question'] for hit in result['hits'])
    result = json.loads(faq_recall.search_faq.invoke({'query': '我要退款'}))
    assert result['hits'][0]['source'] == '退款政策'
    assert all(hit['question'] != '支付方式' for hit in result['hits'])
    assert json.loads(faq_recall.search_faq.invoke({'query': '怎么'}))['hits'] == []
    assert 'error' in json.loads(faq_recall.search_faq.invoke({'query': 'x\ud800'}))
    assert 'error' in json.loads(faq_recall.search_faq.invoke({'query': 'x' * 1001}))
    monkeypatch.setattr(faq_recall, 'SessionLocal', lambda: (_ for _ in ()).throw(SQLAlchemyError('secret SQL')))
    failure = faq_recall.search_faq.invoke({'query': '退款'})
    assert '暂时不可用' in failure and 'secret SQL' not in failure


def test_demo_product_seed_is_repeatable_and_does_not_overwrite(client):
    import runpy
    from app.models import Product
    runpy.run_module('scripts.seed_demo', run_name='__main__')
    with SessionLocal() as db:
        product = db.get(Product, 'DEMO-P01')
        assert product and product.stock == 12
        product.stock = 4
        db.commit()
    runpy.run_module('scripts.seed_demo', run_name='__main__')
    with SessionLocal() as db:
        assert db.get(Product, 'DEMO-P01').stock == 4
        assert db.query(Product).count() == 2


def test_demo_product_tools_query_recommend_stock_and_promotions(client, monkeypatch):
    import json
    from decimal import Decimal
    from app import product_tools
    from app.models import Product
    with SessionLocal() as db:
        db.add_all([
            Product(id='P-1', name='演示耳机', category='耳机', price=Decimal('99.50'), stock=3,
                    description='演示描述', promotion=None, status='ON_SALE'),
            Product(id='P-2', name='下架耳机', category='耳机', price=Decimal('20.00'), stock=0,
                    description='停用', promotion='旧活动', status='OFF_SALE'),
            Product(id='P-3', name='演示耳机', category='耳机', price=Decimal('10.00'), stock=1,
                    description='重复名称', promotion=None, status='ON_SALE'),
        ])
        db.commit()
    detail = json.loads(product_tools.query_product.invoke({'product_id': 'P-1'}))
    assert detail['price'] == '99.50' and detail['description'] == '演示描述' and '演示' in detail['note']
    assert '不唯一' in product_tools.query_product.invoke({'product_id': '演示耳机'})
    assert 'error' in json.loads(product_tools.query_product.invoke({'product_id': 'missing'}))
    assert json.loads(product_tools.check_product_stock.invoke({'product_id': 'P-1'}))['stock'] == 3
    assert json.loads(product_tools.query_product_promotions.invoke({'product_id': 'P-1'}))['promotion'] is None
    found = json.loads(product_tools.recommend_products.invoke({'keyword': '耳机'}))
    assert [p['productId'] for p in found['items']] == ['P-1', 'P-3']
    assert json.loads(product_tools.recommend_products.invoke({'keyword': '%'}))['items'] == []
    assert 'error' in json.loads(product_tools.recommend_products.invoke({'keyword': 'x\ud800'}))
    monkeypatch.setattr(product_tools, 'SessionLocal', lambda: (_ for _ in ()).throw(SQLAlchemyError('secret SQL')))
    failure = product_tools.query_product.invoke({'product_id': 'P-1'})
    assert '暂时不可用' in failure and 'secret SQL' not in failure


def test_chat_agent_can_query_demo_product(client, monkeypatch):
    import json
    from decimal import Decimal
    from types import SimpleNamespace
    from app.models import Product
    owner = signup(client, 'product-chat')
    session = client.post('/api/customer/user/sessions', headers=headers(owner)).json()
    with SessionLocal() as db:
        db.add(Product(id='P-chat', name='演示耳机', category='耳机', price=Decimal('59.90'), stock=2,
                       description='演示介绍', promotion=None, status='ON_SALE'))
        db.commit()
    captured = {}
    monkeypatch.setattr(agent, 'answer', ORIGINAL_AGENT_ANSWER)
    monkeypatch.setattr(agent, 'settings', SimpleNamespace(model_base_url='https://example.invalid/v1',
                                                            model='test-model', model_api_key='test-only-key'))
    monkeypatch.setattr(agent, 'ChatOpenAI', lambda **kwargs: object())
    class FakeAgent:
        async def ainvoke(self, data, config):
            query = next(item for item in captured['tools'] if item.name == 'query_product')
            captured['result'] = json.loads(query.invoke({'product_id': 'P-chat'}))
            return {'messages': [SimpleNamespace(type='ai', tool_calls=[], text='这是演示商品。')]}
    def fake_create(**kwargs):
        captured['tools'] = kwargs['tools']
        return FakeAgent()
    monkeypatch.setattr(agent, 'create_deep_agent', fake_create)
    _, bot_id = chat_exchange(client, owner, session['sessionId'], 'product-chat-msg', 'P-chat 是什么商品')
    assert bot_id and captured['result']['price'] == '59.90'
    assert '演示' in captured['result']['note']


def test_chat_agent_can_file_complaint_with_trusted_context(client, monkeypatch):
    import json
    from types import SimpleNamespace
    owner = signup(client, 'complaint-chat')
    session = client.post('/api/customer/user/sessions', headers=headers(owner)).json()
    captured = {}
    monkeypatch.setattr(agent, 'answer', ORIGINAL_AGENT_ANSWER)
    monkeypatch.setattr(agent, 'settings', SimpleNamespace(model_base_url='https://example.invalid/v1',
                                                            model='test-model', model_api_key='test-only-key'))
    monkeypatch.setattr(agent, 'ChatOpenAI', lambda **kwargs: object())
    class FakeAgent:
        async def ainvoke(self, data, config):
            file_tool = next(item for item in captured['tools'] if item.name == 'file_complaint')
            captured['result'] = json.loads(file_tool.invoke({'content': '服务态度问题'}))
            return {'messages': [SimpleNamespace(type='ai', tool_calls=[], text='投诉已登记，等待处理。')]}
    def fake_create(**kwargs):
        captured['tools'] = kwargs['tools']
        return FakeAgent()
    monkeypatch.setattr(agent, 'create_deep_agent', fake_create)
    _, bot_id = chat_exchange(client, owner, session['sessionId'], 'complaint-chat-msg', '我要投诉服务态度问题')
    assert bot_id and captured['result']['status'] == 'PROCESSING'
    records = client.get('/api/customer/user/complaints', headers=headers(owner)).json()
    assert len(records) == 1 and records[0]['content'] == '服务态度问题' and records[0]['orderId'] is None


def test_complaint_creation_query_and_human_resolution(client):
    import json
    from app.agent_tools import customer_complaint_query_tool, customer_complaint_submit_tool
    owner = signup(client, 'complaint-owner')
    other = signup(client, 'complaint-other')
    own_order = client.get('/api/customer/user/orders', headers=headers(owner)).json()[0]['orderId']
    other_order = client.get('/api/customer/user/orders', headers=headers(other)).json()[0]['orderId']
    session = client.post('/api/customer/user/sessions', headers=headers(owner)).json()
    with SessionLocal() as db:
        db.add(Message(message_id='MSG-complaint', session_id=session['sessionId'], ticket_id=session['ticketId'],
                       sender_type='USER', sender_id=owner['userId'], content='我要投诉商品质量', created_at_ms=10))
        agent_account = AdminAccount(id='ADM-complaint', username='complaint-agent', password_hash='unused',
                                     nickname='坐席', role='AGENT', enabled=True, session_epoch=0)
        db.add(agent_account)
        db.commit()
        admin_token = admin_security.issue_admin_token(agent_account)
    tool = customer_complaint_submit_tool(owner['userId'], session['sessionId'], 'MSG-complaint', owner['token'])
    assert 'error' in json.loads(tool.invoke({'content': '质量问题', 'order_id': other_order}))
    assert 'error' in json.loads(tool.invoke({'content': ' ', 'order_id': own_order}))
    assert 'error' in json.loads(tool.invoke({'content': 'x\ud800'}))
    payload = {'content': '质量问题', 'order_id': own_order}
    created = json.loads(tool.invoke(payload))
    assert created['status'] == 'PROCESSING'
    assert json.loads(tool.invoke(payload)) == created
    assert 'error' in json.loads(tool.invoke({'content': '其他问题', 'order_id': own_order}))
    complaint_id = created['id']
    assert client.get('/api/customer/user/complaints', headers=headers(owner)).json()[0]['id'] == complaint_id
    assert client.get('/api/customer/user/complaints', headers=headers(other)).json() == []
    assert client.get(f'/api/customer/user/complaints/{complaint_id}', headers=headers(other)).status_code == 404
    assert 'error' in json.loads(customer_complaint_query_tool(other['userId']).invoke({'complaint_id': complaint_id}))
    assert client.get('/api/complaints/admin').status_code == 401
    auth = {'Authorization': admin_token}
    assert client.get('/api/complaints/admin', headers=auth, params={'status': 'PROCESSING'}).json()['data']['total'] == 1
    url = f'/api/complaints/admin/{complaint_id}/resolve'
    assert client.post(url, headers=auth, json={'note': '  '}).status_code == 400
    response = client.post(url, headers=auth, json={'note': '已联系客户'}).json()['data']
    assert response['status'] == 'RESOLVED' and response['handledBy'] == 'ADM-complaint'
    assert client.post(url, headers=auth, json={'note': '重复处理'}).status_code == 409
    visible = client.get(f'/api/customer/user/complaints/{complaint_id}', headers=headers(owner)).json()
    assert visible['resolution'] == '已联系客户'
    assert json.loads(customer_complaint_query_tool(owner['userId']).invoke({'complaint_id': complaint_id}))['status'] == 'RESOLVED'
    with SessionLocal() as db:
        db.add(Message(message_id='MSG-complaint-later', session_id=session['sessionId'], ticket_id=session['ticketId'],
                       sender_type='USER', sender_id=owner['userId'], content='不用了', created_at_ms=11))
        db.commit()
    assert 'error' in json.loads(tool.invoke(payload))
    later_tool = customer_complaint_submit_tool(owner['userId'], session['sessionId'], 'MSG-complaint-later', owner['token'])
    assert client.post(f"/api/customer/user/tickets/{session['ticketId']}/handoff", headers=headers(owner), json={}).status_code == 200
    assert 'error' in json.loads(later_tool.invoke({'content': '新投诉'}))
    assert client.post('/api/customer/auth/revoke-sessions', headers=headers(owner)).status_code == 200
    assert '登录已失效' in tool.invoke(payload)


def test_agent_application_tools_bind_user_message_order_and_are_idempotent(client):
    import json
    from sqlalchemy import func, select
    from app.agent_tools import customer_application_tools
    owner = signup(client, 'agent-application-owner')
    other = signup(client, 'agent-application-other')
    own_order = client.get('/api/customer/user/orders', headers=headers(owner)).json()[0]['orderId']
    other_order = client.get('/api/customer/user/orders', headers=headers(other)).json()[0]['orderId']
    session = client.post('/api/customer/user/sessions', headers=headers(owner)).json()
    with SessionLocal() as db:
        db.add(Message(message_id='MSG-agent-application', session_id=session['sessionId'], ticket_id=session['ticketId'],
                       sender_type='USER', sender_id=owner['userId'], content='请申请发票和退货', created_at_ms=10))
        db.commit()
    tools = {item.name: item for item in customer_application_tools(owner['userId'], session['sessionId'],
                                                                    'MSG-agent-application', owner['token'])}
    invoice = tools['request_invoice']
    result = json.loads(invoice.invoke({'order_id': own_order, 'invoice_title': '测试公司'}))
    assert result['status'] == 'PENDING' and result['type'] == 'INVOICE'
    assert json.loads(invoice.invoke({'order_id': own_order, 'invoice_title': '测试公司'})) == result
    assert 'error' in json.loads(invoice.invoke({'order_id': own_order, 'invoice_title': '另一抬头'}))
    assert 'error' in json.loads(invoice.invoke({'order_id': other_order, 'invoice_title': '测试公司'}))
    returned = json.loads(tools['request_return'].invoke({'order_id': own_order, 'reason': '需要退货'}))
    assert returned['type'] == 'RETURN' and returned['status'] == 'PENDING'
    assert json.loads(tools['request_return'].invoke({'order_id': own_order, 'reason': '需要退货'})) == returned
    exchanged = json.loads(tools['request_exchange'].invoke({'order_id': own_order, 'reason': '尺码不合适', 'new_spec': '大号'}))
    assert exchanged['type'] == 'EXCHANGE' and exchanged['status'] == 'PENDING'
    forged = customer_application_tools(owner['userId'], session['sessionId'], 'missing-message', owner['token'])[0]
    assert 'error' in json.loads(forged.invoke({'order_id': own_order, 'invoice_title': '测试公司'}))
    with SessionLocal() as db:
        db.add(Message(message_id='MSG-agent-later', session_id=session['sessionId'], ticket_id=session['ticketId'],
                       sender_type='USER', sender_id=owner['userId'], content='我改变主意了', created_at_ms=11))
        db.commit()
    assert 'error' in json.loads(invoice.invoke({'order_id': own_order, 'invoice_title': '测试公司'}))
    assert client.post(f"/api/customer/user/tickets/{session['ticketId']}/handoff", headers=headers(owner), json={}).status_code == 200
    assert 'error' in json.loads(invoice.invoke({'order_id': own_order, 'invoice_title': '测试公司'}))
    assert client.post('/api/customer/auth/revoke-sessions', headers=headers(owner)).status_code == 200
    assert '登录已失效' in invoice.invoke({'order_id': own_order, 'invoice_title': '测试公司'})
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(InvoiceRequest)) == 1
        assert db.scalar(select(func.count()).select_from(AfterSalesRequest)) == 2


def test_chat_agent_can_register_invoice_using_trusted_socket_context(client, monkeypatch):
    import json
    from types import SimpleNamespace
    owner = signup(client, 'agent-invoice-chat')
    order_id = client.get('/api/customer/user/orders', headers=headers(owner)).json()[0]['orderId']
    session = client.post('/api/customer/user/sessions', headers=headers(owner)).json()
    captured = {}
    monkeypatch.setattr(agent, 'answer', ORIGINAL_AGENT_ANSWER)
    monkeypatch.setattr(agent, 'settings', SimpleNamespace(model_base_url='https://example.invalid/v1',
                                                            model='test-model', model_api_key='test-only-key'))
    monkeypatch.setattr(agent, 'ChatOpenAI', lambda **kwargs: object())
    class FakeAgent:
        async def ainvoke(self, data, config):
            invoice = next(item for item in captured['tools'] if item.name == 'request_invoice')
            captured['result'] = json.loads(invoice.invoke({'order_id': order_id, 'invoice_title': '聊天申请抬头'}))
            return {'messages': [SimpleNamespace(type='ai', tool_calls=[], text='发票申请已登记，等待处理。')]}
    def fake_create(**kwargs):
        captured['tools'] = kwargs['tools']
        return FakeAgent()
    monkeypatch.setattr(agent, 'create_deep_agent', fake_create)
    _, bot_id = chat_exchange(client, owner, session['sessionId'], 'agent-invoice-msg', f'请为订单 {order_id} 申请发票，抬头聊天申请抬头')
    assert bot_id and captured['result']['status'] == 'PENDING'
    records = client.get(f'/api/customer/user/orders/{order_id}/invoices', headers=headers(owner)).json()
    assert len(records) == 1 and records[0]['invoiceTitle'] == '聊天申请抬头'


def test_model_call_recorder_captures_only_reported_usage_without_content(client):
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, LLMResult
    from app.model_call_recorder import ModelCallRecorder, reported_usage
    owner = signup(client, 'model-observation-customer')
    session = client.post('/api/customer/user/sessions', headers=headers(owner)).json()
    with SessionLocal() as db:
        db.add(Message(message_id='MSG-model-observation', session_id=session['sessionId'], ticket_id=session['ticketId'],
                       sender_type='USER', sender_id=owner['userId'], content='private input', created_at_ms=1))
        db.commit()
    recorder = ModelCallRecorder(session['sessionId'], 'MSG-model-observation', 'test-model')
    run = uuid4()
    recorder.on_chat_model_start({'secret': 'DO-NOT-SAVE'}, [['private input']], run_id=run)
    recorder.on_llm_start({}, ['private input'], run_id=run)
    response = LLMResult(generations=[[ChatGeneration(message=AIMessage(content='private output',
        usage_metadata={'input_tokens': 20, 'output_tokens': 5, 'total_tokens': 25}))]])
    recorder.on_llm_end(response, run_id=run)
    recorder.on_llm_error(RuntimeError('secret error'), run_id=run)
    failed_run = uuid4()
    recorder.on_llm_start({}, ['secret prompt'], run_id=failed_run)
    recorder.on_llm_error(RuntimeError('secret error'), run_id=failed_run)
    with SessionLocal() as db:
        item = db.get(ModelCallObservation, str(run))
        assert (item.status, item.input_tokens, item.output_tokens, item.total_tokens) == ('SUCCEEDED', 20, 5, 25)
        assert item.session_id == session['sessionId'] and item.finished_at_ms is not None
        failed = db.get(ModelCallObservation, str(failed_run))
        assert failed.status == 'FAILED' and failed.total_tokens is None
        assert not hasattr(item, 'prompt') and not hasattr(failed, 'error_message')
    assert reported_usage(LLMResult(generations=[])) == (None, None, None)
    incomplete = LLMResult(generations=[[ChatGeneration(message=AIMessage(content='x'))]])
    assert reported_usage(incomplete) == (None, None, None)


def test_agent_invocation_installs_model_callback_for_authenticated_message(client, monkeypatch):
    from types import SimpleNamespace
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, LLMResult
    owner = signup(client, 'model-callback-customer')
    session = client.post('/api/customer/user/sessions', headers=headers(owner)).json()
    monkeypatch.setattr(agent, 'answer', ORIGINAL_AGENT_ANSWER)
    monkeypatch.setattr(agent, 'settings', SimpleNamespace(model_base_url='https://example.invalid/v1',
                                                            model='test-model', model_api_key='test-only-key'))
    monkeypatch.setattr(agent, 'ChatOpenAI', lambda **kwargs: object())
    run = uuid4()
    class FakeAgent:
        async def ainvoke(self, data, config):
            recorder = config['callbacks'][0]
            recorder.on_chat_model_start({}, [], run_id=run)
            recorder.on_llm_end(LLMResult(generations=[[ChatGeneration(message=AIMessage(content='模拟答复'))]]), run_id=run)
            return {'messages': [SimpleNamespace(type='ai', tool_calls=[], text='模拟答复')]}
    monkeypatch.setattr(agent, 'create_deep_agent', lambda **kwargs: FakeAgent())
    user_message, _ = chat_exchange(client, owner, session['sessionId'], 'model-callback-msg', '请问订单情况')
    with SessionLocal() as db:
        item = db.get(ModelCallObservation, str(run))
        assert item.status == 'SUCCEEDED' and item.total_tokens is None
        assert item.message_id == user_message and item.session_id == session['sessionId']


def test_model_recorder_receives_actual_langchain_callback_events(client):
    from sqlalchemy import select
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langchain_core.messages import AIMessage
    from app.model_call_recorder import ModelCallRecorder
    owner = signup(client, 'model-actual-callback')
    session = client.post('/api/customer/user/sessions', headers=headers(owner)).json()
    with SessionLocal() as db:
        db.add(Message(message_id='MSG-model-real-callback', session_id=session['sessionId'], ticket_id=session['ticketId'],
                       sender_type='USER', sender_id=owner['userId'], content='private content', created_at_ms=1))
        db.commit()
    fake_model = FakeMessagesListChatModel(responses=[AIMessage(content='private response',
        usage_metadata={'input_tokens': 8, 'output_tokens': 3, 'total_tokens': 11})])
    recorder = ModelCallRecorder(session['sessionId'], 'MSG-model-real-callback', 'fake-test-model')
    asyncio.run(fake_model.ainvoke('private request', config={'callbacks': [recorder]}))
    with SessionLocal() as db:
        rows = db.scalars(select(ModelCallObservation)).all()
        assert len(rows) == 1 and rows[0].status == 'SUCCEEDED'
        assert (rows[0].input_tokens, rows[0].output_tokens, rows[0].total_tokens) == (8, 3, 11)


def test_model_observation_failure_does_not_leak_provider_details(client, monkeypatch, caplog):
    from app import model_call_recorder
    def fail_storage():
        raise SQLAlchemyError('private provider information')
    monkeypatch.setattr(model_call_recorder, 'SessionLocal', fail_storage)
    recorder = model_call_recorder.ModelCallRecorder('session', 'message', 'test-model')
    run = uuid4()
    recorder.on_chat_model_start({'password': 'secret'}, [['private content']], run_id=run)
    recorder.on_llm_error(RuntimeError('private error'), run_id=run)
    assert '模型调用统计暂不可用' in caplog.text
    assert 'private' not in caplog.text and 'secret' not in caplog.text


def test_attachment_storage_failure_is_not_reported_as_success_and_hides_details(client, monkeypatch, caplog):
    owner = signup(client, 'attachment-storage-failure')
    session = client.post('/api/customer/user/sessions', headers=headers(owner)).json()
    def fail_disk(*_args):
        raise OSError('private filesystem detail')
    with monkeypatch.context() as patch:
        patch.setattr(attachments, '_store_bytes', fail_disk)
        response = client.post('/api/customer/attachment', headers=headers(owner), data={'sessionId': session['sessionId']},
                               files={'file': ('note.txt', b'data', 'text/plain')})
    assert response.status_code == 503
    assert 'private' not in response.text and 'private' not in caplog.text
    with SessionLocal() as db:
        assert db.query(ChatAttachment).count() == 0


def test_attachment_ambiguous_commit_preserves_bytes_and_reports_unknown(client, monkeypatch, caplog):
    from sqlalchemy.orm import Session
    owner = signup(client, 'attachment-uncertain-commit')
    session = client.post('/api/customer/user/sessions', headers=headers(owner)).json()
    original_commit = Session.commit
    def commit_then_fail(db):
        original_commit(db)
        raise SQLAlchemyError('private connection detail')
    with monkeypatch.context() as patch:
        patch.setattr(Session, 'commit', commit_then_fail)
        response = client.post('/api/customer/attachment', headers=headers(owner), data={'sessionId': session['sessionId']},
                               files={'file': ('note.txt', b'possibly committed', 'text/plain')})
    assert response.status_code == 503 and '结果暂未确认' in response.json()['message']
    assert 'private' not in response.text and 'private' not in caplog.text
    with SessionLocal() as db:
        record = db.query(ChatAttachment).one()
        assert (TEST_ATTACHMENT_DIR / record.storage_path).read_bytes() == b'possibly committed'


def test_attachment_parser_internal_error_does_not_leak_private_details(client, monkeypatch, caplog):
    owner = signup(client, 'attachment-parser-private')
    def fail_parser(*_args):
        raise RuntimeError('private parsed content')
    monkeypatch.setattr(attachments, '_parse_content', fail_parser)
    response = client.post('/api/customer/attachment', headers=headers(owner),
                           files={'file': ('note.txt', b'secret', 'text/plain')})
    assert response.status_code == 200
    assert response.json()['parseStatus'] == 'FAILED' and response.json()['errorMessage'] == 'parser failed'
    assert 'private' not in response.text and 'private' not in caplog.text


def make_docx_fixture(document: bytes, *, duplicate=False) -> bytes:
    from io import BytesIO
    from zipfile import ZIP_DEFLATED, ZipFile
    import warnings
    output = BytesIO()
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', UserWarning)
        with ZipFile(output, 'w', ZIP_DEFLATED) as archive:
            archive.writestr('[Content_Types].xml', '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
            archive.writestr('word/document.xml', document)
            if duplicate:
                archive.writestr('word/document.xml', document)
    return output.getvalue()


def test_docx_attachment_extracts_text_and_marks_truncation(client):
    owner = signup(client, 'docx-extract-user')
    prefix = b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
    suffix = b'</w:body></w:document>'
    document = (prefix + '<w:p><w:r><w:t>第一段 &amp; 内容</w:t><w:tab/><w:t>末尾</w:t></w:r></w:p>'
                '<w:p><w:r><w:t>第二段</w:t></w:r></w:p>'.encode('utf-8') + suffix)
    response = client.post('/api/customer/attachment', headers=headers(owner),
                           files={'file': ('note.docx', make_docx_fixture(document), 'application/octet-stream')})
    assert response.status_code == 200 and response.json()['parseStatus'] == 'SUCCESS'
    assert response.json()['content'] == '第一段 & 内容\t末尾\n第二段'
    long_document = prefix + b'<w:p><w:r><w:t>' + b'A' * attachments.MAX_PARSED_CHARS + b' ' * 10 + b'</w:t></w:r></w:p>' + suffix
    response = client.post('/api/customer/attachment', headers=headers(owner),
                           files={'file': ('long.docx', make_docx_fixture(long_document), 'application/octet-stream')})
    assert response.json()['parseStatus'] == 'SUCCESS'
    assert response.json()['content'] == 'A' * attachments.MAX_PARSED_CHARS + attachments.TRUNCATED_SUFFIX


def test_docx_attachment_rejects_unsafe_or_unbounded_parts(client, monkeypatch):
    from app import ooxml
    owner = signup(client, 'docx-unsafe-user')
    prefix = b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
    suffix = b'</w:body></w:document>'
    unsafe = (b'<!DOCTYPE w:document [<!ENTITY x "PRIVATE-ENTITY">]>' + prefix +
              b'<w:p><w:r><w:t>&x;</w:t></w:r></w:p>' + suffix)
    def upload(data):
        return client.post('/api/customer/attachment', headers=headers(owner),
                           files={'file': ('unsafe.docx', data, 'application/octet-stream')})
    utf16_unsafe = unsafe.decode('ascii').encode('utf-16')
    nested = prefix + b'<w:p>' * 130 + b'text' + b'</w:p>' * 130 + suffix
    for payload in [b'not a zip', make_docx_fixture(unsafe), make_docx_fixture(utf16_unsafe),
                    make_docx_fixture(nested), make_docx_fixture(prefix + suffix, duplicate=True)]:
        response = upload(payload)
        assert response.status_code == 200 and response.json()['parseStatus'] == 'FAILED'
        assert 'PRIVATE-ENTITY' not in response.text
    empty = upload(make_docx_fixture(prefix + suffix))
    assert empty.json()['parseStatus'] == 'FAILED' and '未提取到文本' in empty.json()['errorMessage']
    with monkeypatch.context() as limited:
        limited.setattr(ooxml, 'MAX_TOTAL_UNCOMPRESSED', 100)
        bomb = upload(make_docx_fixture(prefix + b'<w:p><w:r><w:t>' + b'A' * 200 + b'</w:t></w:r></w:p>' + suffix))
        assert bomb.json()['parseStatus'] == 'FAILED' and '解压后超过' in bomb.json()['errorMessage']
    monkeypatch.setattr(ooxml, 'MAX_DOCUMENT_XML', 100)
    oversized = upload(make_docx_fixture(prefix + b'<w:p><w:r><w:t>' + b'A' * 101 + b'</w:t></w:r></w:p>' + suffix))
    assert oversized.json()['parseStatus'] == 'FAILED' and '超过大小限制' in oversized.json()['errorMessage']


def make_pptx_fixture(slides: dict[str, bytes], presentation: bytes | None = None, relations: bytes | None = None) -> bytes:
    from io import BytesIO
    from zipfile import ZIP_DEFLATED, ZipFile
    presentation = presentation or (b'<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
        b'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><p:sldIdLst>'
        b'<p:sldId id="256" r:id="rId2"/><p:sldId id="257" r:id="rId1"/>'
        b'<p:sldId id="258" r:id="rId3"/></p:sldIdLst></p:presentation>')
    relations = relations or (b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        b'<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide1.xml"/>'
        b'<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide2.xml"/>'
        b'<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide3.xml"/>'
        b'</Relationships>')
    output = BytesIO()
    with ZipFile(output, 'w', ZIP_DEFLATED) as archive:
        archive.writestr('ppt/presentation.xml', presentation)
        archive.writestr('ppt/_rels/presentation.xml.rels', relations)
        for name, data in slides.items():
            archive.writestr(name, data)
    return output.getvalue()


def pptx_slide(text: str, *, hidden=False) -> bytes:
    show = ' show="0"' if hidden else ''
    return (f'<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
            f'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"{show}>'
            f'<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>{text}</a:t></a:r>'
            f'</a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>').encode('utf-8')


def test_pptx_extracts_visible_slides_in_presentation_order(client):
    owner = signup(client, 'pptx-extract-customer')
    slides = {'ppt/slides/slide1.xml': pptx_slide('第二页 &amp; 说明'),
              'ppt/slides/slide2.xml': pptx_slide('第一页'),
              'ppt/slides/slide3.xml': pptx_slide('隐藏内容', hidden=True),
              'ppt/slides/slide4.xml': pptx_slide('未引用内容')}
    response = client.post('/api/customer/attachment', headers=headers(owner),
                           files={'file': ('slides.pptx', make_pptx_fixture(slides), 'application/octet-stream')})
    assert response.status_code == 200 and response.json()['parseStatus'] == 'SUCCESS'
    assert response.json()['content'] == '第一页\n第二页 & 说明'
    slides['ppt/slides/slide2.xml'] = pptx_slide('A' * attachments.MAX_PARSED_CHARS + ' ' * 10)
    response = client.post('/api/customer/attachment', headers=headers(owner),
                           files={'file': ('long.pptx', make_pptx_fixture(slides), 'application/octet-stream')})
    assert response.json()['content'] == 'A' * attachments.MAX_PARSED_CHARS + attachments.TRUNCATED_SUFFIX


def test_pptx_rejects_external_missing_and_unsafe_slide_parts(client):
    owner = signup(client, 'pptx-unsafe-customer')
    slides = {'ppt/slides/slide1.xml': pptx_slide('visible'), 'ppt/slides/slide2.xml': pptx_slide('visible'),
              'ppt/slides/slide3.xml': pptx_slide('visible')}
    external = (b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                b'<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" '
                b'Target="https://example.invalid/private.xml" TargetMode="External"/></Relationships>')
    traversal = external.replace(b'https://example.invalid/private.xml', b'../private.xml').replace(b' TargetMode="External"', b'')
    unsafe_slide = (b'<!DOCTYPE p:sld [<!ENTITY x "PRIVATE-ENTITY">]>' + pptx_slide('&x;'))
    unsafe_slides = {**slides, 'ppt/slides/slide2.xml': unsafe_slide}
    too_many = (b'<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                b'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><p:sldIdLst>' +
                b''.join(f'<p:sldId r:id="rId{i}"/>'.encode() for i in range(501)) +
                b'</p:sldIdLst></p:presentation>')
    hidden_shape = pptx_slide('PRIVATE-SHAPE').replace(b'<p:sp>', b'<p:sp><p:nvSpPr><p:cNvPr id="1" hidden="1"/></p:nvSpPr>')
    hidden_shape_slides = {**slides, 'ppt/slides/slide2.xml': hidden_shape}
    late_hidden = pptx_slide('A' * (attachments.MAX_PARSED_CHARS + 1)).replace(
        b'</p:sp>', b'<p:nvSpPr><p:cNvPr id="1" hidden="1"/></p:nvSpPr></p:sp>')
    late_hidden_slides = {**slides, 'ppt/slides/slide2.xml': late_hidden}
    payloads = [b'not a zip', make_pptx_fixture(slides, relations=external),
                make_pptx_fixture(slides, relations=traversal), make_pptx_fixture(unsafe_slides), make_pptx_fixture(hidden_shape_slides), make_pptx_fixture(late_hidden_slides), make_pptx_fixture(slides, presentation=too_many),
                make_pptx_fixture({'ppt/slides/slide1.xml': pptx_slide('visible')})]
    for payload in payloads:
        response = client.post('/api/customer/attachment', headers=headers(owner),
                               files={'file': ('unsafe.pptx', payload, 'application/octet-stream')})
        assert response.status_code == 200 and response.json()['parseStatus'] == 'FAILED'
        assert 'PRIVATE-ENTITY' not in response.text


def make_xlsx_fixture(sheet: bytes, *, workbook: bytes | None = None, relations: bytes | None = None,
                      shared: bytes | None = None, extra_parts: dict[str, bytes] | None = None) -> bytes:
    from io import BytesIO
    from zipfile import ZIP_DEFLATED, ZipFile
    workbook = workbook or (b'<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        b'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
        b'<sheet name="Visible" sheetId="1" r:id="rId1"/><sheet name="Hidden" sheetId="2" state="hidden" r:id="rId2"/>'
        b'</sheets></workbook>')
    relations = relations or (b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        b'<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        b'<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/>'
        b'<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>'
        b'</Relationships>')
    shared = shared or (b'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                        b'<si><t>Shared text</t></si><si><t>PRIVATE-HIDDEN</t></si></sst>')
    output = BytesIO()
    with ZipFile(output, 'w', ZIP_DEFLATED) as archive:
        archive.writestr('xl/workbook.xml', workbook)
        archive.writestr('xl/_rels/workbook.xml.rels', relations)
        archive.writestr('xl/worksheets/sheet1.xml', sheet)
        archive.writestr('xl/sharedStrings.xml', shared)
        for name, data in (extra_parts or {}).items():
            archive.writestr(name, data)
    return output.getvalue()


def test_xlsx_extracts_visible_cells_without_executing_formulas(client):
    owner = signup(client, 'xlsx-extract-customer')
    sheet = (b'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        b'<cols><col min="2" max="2" hidden="1"/><col min="8" max="8" width="0"/></cols><sheetData><row r="1">'
        b'<c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c>'
        b'<c r="C1" t="inlineStr"><is><t>Inline text</t></is></c>'
        b'<c r="D1"><v>45678</v></c><c r="E1"><f>UNSAFE_FORMULA()</f><v>42</v></c>'
        b'<c r="F1"><f>UNSAFE_FORMULA()</f></c><c r="G1" t="b"><v>1</v></c>'
        b'<c r="H1" t="inlineStr"><is><t>PRIVATE-ZERO-COL</t></is></c></row>'
        b'<row r="2" hidden="1"><c r="A2" t="inlineStr"><is><t>PRIVATE-ROW</t></is></c></row>'
        b'<row r="3" ht="0.0"><c r="A3" t="inlineStr"><is><t>PRIVATE-ZERO-ROW</t></is></c></row>'
        b'</sheetData></worksheet>')
    response = client.post('/api/customer/attachment', headers=headers(owner),
                           files={'file': ('table.xlsx', make_xlsx_fixture(sheet), 'application/octet-stream')})
    assert response.status_code == 200 and response.json()['parseStatus'] == 'SUCCESS'
    text = response.json()['content']
    assert '未重新计算' in text and '工作表：Visible' in text
    assert all(item in text for item in ['A1: Shared text', 'C1: Inline text', 'D1: 45678',
                                         'E1: [公式缓存] 42', 'F1: [公式没有缓存值]', 'G1: TRUE'])
    assert all(secret not in text for secret in ['PRIVATE-HIDDEN', 'PRIVATE-ROW', 'PRIVATE-ZERO-COL', 'PRIVATE-ZERO-ROW', 'UNSAFE_FORMULA'])
    assert '工作表：Hidden' not in text


def test_xlsx_rejects_unsafe_relationships_xml_and_malformed_cells(client, monkeypatch):
    from app import ooxml
    owner = signup(client, 'xlsx-unsafe-customer')
    sheet = (b'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
             b'<row r="1"><c r="A1" t="s"><v>0</v></c></row></sheetData></worksheet>')
    external = (b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                b'<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
                b'Target="https://example.invalid/private.xml" TargetMode="External"/></Relationships>')
    bad_index = sheet.replace(b'<v>0</v>', b'<v>999</v>')
    unsafe = (b'<!DOCTYPE worksheet [<!ENTITY x "PRIVATE-ENTITY">]>' + sheet.replace(b'<v>0</v>', b'<v>&x;</v>'))
    late_col = sheet.replace(b'</sheetData>', b'</sheetData><cols><col min="1" max="1" hidden="1"/></cols>')
    long_late_col = (b'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
                     b'<row r="1"><c r="A1" t="inlineStr"><is><t>' + b'A' * (attachments.MAX_PARSED_CHARS + 1) +
                     b'</t></is></c></row></sheetData><cols><col min="1" max="1" hidden="1"/></cols></worksheet>')
    zero_height = sheet.replace(b'<sheetData>', b'<sheetFormatPr zeroHeight="1"/><sheetData>')
    for payload in [b'not zip', make_xlsx_fixture(sheet, relations=external), make_xlsx_fixture(bad_index), make_xlsx_fixture(zero_height), make_xlsx_fixture(long_late_col),
                    make_xlsx_fixture(unsafe), make_xlsx_fixture(late_col)]:
        response = client.post('/api/customer/attachment', headers=headers(owner),
                               files={'file': ('unsafe.xlsx', payload, 'application/octet-stream')})
        assert response.status_code == 200 and response.json()['parseStatus'] == 'FAILED'
        assert 'PRIVATE-ENTITY' not in response.text
    monkeypatch.setattr(ooxml, 'MAX_SHARED_STRINGS', 1)
    limited = client.post('/api/customer/attachment', headers=headers(owner),
                          files={'file': ('limit.xlsx', make_xlsx_fixture(sheet), 'application/octet-stream')})
    assert limited.json()['parseStatus'] == 'FAILED' and '共享文本数量过多' in limited.json()['errorMessage']


def test_xlsx_long_visible_value_reports_truncation(client):
    owner = signup(client, 'xlsx-truncation-customer')
    sheet = (b'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
             b'<row r="1"><c r="A1" t="inlineStr"><is><t>' + b'A' * (attachments.MAX_PARSED_CHARS + 10) +
             b'</t></is></c></row></sheetData></worksheet>')
    response = client.post('/api/customer/attachment', headers=headers(owner),
                           files={'file': ('long.xlsx', make_xlsx_fixture(sheet), 'application/octet-stream')})
    assert response.json()['parseStatus'] == 'SUCCESS'
    assert response.json()['content'].endswith(attachments.TRUNCATED_SUFFIX)
    assert len(response.json()['content']) == attachments.MAX_PARSED_CHARS + len(attachments.TRUNCATED_SUFFIX)


def test_xlsx_real_openpyxl_workbook_keeps_hidden_data_out(client):
    # Fixture generated with openpyxl 3.1.5; openpyxl is not a runtime dependency.
    owner = signup(client, 'xlsx-real-workbook')
    fixture = Path(__file__).parent / 'fixtures' / 'real-workbook.xlsx'
    response = client.post('/api/customer/attachment', headers=headers(owner),
                           files={'file': ('real.xlsx', fixture.read_bytes(), 'application/octet-stream')})
    assert response.status_code == 200 and response.json()['parseStatus'] == 'SUCCESS'
    text = response.json()['content']
    assert all(value in text for value in ['工作表：对账表', 'A1: 商品', 'B1: 金额', 'A2: 耳机',
                                            'B2: 125.5', 'C2: [公式没有缓存值]'])
    assert 'HIDDEN-COLUMN' not in text and 'HIDDEN-ROW' not in text and 'HIDDEN-SHEET' not in text


def make_test_pdf(*, text=b'Hello PDF text', pages=1, encrypted=False, compressed=False):
    from io import BytesIO
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
    writer = PdfWriter()
    for index in range(pages):
        page = writer.add_blank_page(width=612, height=792)
        if text is not None and index == 0:
            font = DictionaryObject({NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'),
                                     NameObject('/BaseFont'): NameObject('/Helvetica')})
            page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F1'): font})})
            stream = DecodedStreamObject()
            stream.set_data(b'BT /F1 12 Tf 72 720 Td (' + text + b') Tj ET')
            page[NameObject('/Contents')] = writer._add_object(stream.flate_encode() if compressed else stream)
    if encrypted:
        writer.encrypt('test-only-password')
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def test_pdf_upload_extracts_real_text_and_reports_unsupported_cases(client):
    owner = signup(client, 'pdf-extract-customer')
    other = signup(client, 'pdf-extract-other')
    session = client.post('/api/customer/user/sessions', headers=headers(owner)).json()
    def upload(data):
        return client.post('/api/customer/attachment', headers=headers(owner), data={'sessionId': session['sessionId']},
                           files={'file': ('test.pdf', data, 'application/pdf')})
    forbidden = client.post('/api/customer/attachment', headers=headers(other), data={'sessionId': session['sessionId']},
                            files={'file': ('test.pdf', b'PDF', 'application/pdf')})
    assert forbidden.status_code == 404
    fixture = Path(__file__).parent / 'fixtures' / 'text.pdf'
    result = upload(fixture.read_bytes())
    assert result.status_code == 200 and result.json()['parseStatus'] == 'SUCCESS'
    assert result.json()['content'] == 'Hello PDF text'
    # Chinese fixture was created with ReportLab and requires no runtime ReportLab dependency.
    chinese = upload((Path(__file__).parent / 'fixtures' / 'chinese-text.pdf').read_bytes())
    assert chinese.json()['parseStatus'] == 'SUCCESS'
    assert '您好，订单已发货。' in chinese.json()['content'] and '请留意物流信息。' in chinese.json()['content']
    repaired = upload(b'leading garbage\n' + fixture.read_bytes())
    assert repaired.json()['parseStatus'] == 'SUCCESS' and repaired.json()['content'] == 'Hello PDF text'
    blank = upload(make_test_pdf(text=None))
    assert blank.json()['parseStatus'] == 'FAILED' and 'OCR' in blank.json()['errorMessage']
    encrypted = upload(make_test_pdf(encrypted=True))
    assert encrypted.json()['parseStatus'] == 'FAILED' and '加密' in encrypted.json()['errorMessage']
    too_many = upload(make_test_pdf(text=None, pages=101))
    assert too_many.json()['parseStatus'] == 'FAILED' and '页数超过' in too_many.json()['errorMessage']
    invalid = upload(b'not a PDF')
    assert invalid.json()['parseStatus'] == 'FAILED' and invalid.json()['errorMessage'] == 'PDF 文档无法解析'
    long_pdf = upload(make_test_pdf(text=b'A' * (attachments.MAX_PARSED_CHARS + 50)))
    assert long_pdf.json()['parseStatus'] == 'SUCCESS'
    assert long_pdf.json()['content'] == 'A' * attachments.MAX_PARSED_CHARS + attachments.TRUNCATED_SUFFIX


def test_pdf_worker_rejects_overlarge_decompressed_stream(client):
    owner = signup(client, 'pdf-compression-limit')
    data = make_test_pdf(text=b'A' * (9 * 1024 * 1024), compressed=True)
    assert len(data) < attachments.MAX_FILE_SIZE_BYTES
    response = client.post('/api/customer/attachment', headers=headers(owner),
                           files={'file': ('large.pdf', data, 'application/pdf')})
    assert response.status_code == 200 and response.json()['parseStatus'] == 'FAILED'
    assert response.json()['content'] == ''


def test_pdf_worker_uses_sanitized_environment_and_hides_untrusted_errors(client, monkeypatch):
    from types import SimpleNamespace
    from app import pdf_extract
    monkeypatch.setenv('MODEL_API_KEY', 'private-provider-key')
    captured = {}
    def fake_run(args, **kwargs):
        captured.update(kwargs)
        return SimpleNamespace(returncode=0, stdout=b'{"text":"safe text"}')
    monkeypatch.setattr(pdf_extract.subprocess, 'run', fake_run)
    assert pdf_extract.pdf_text(b'data', 100) == 'safe text'
    assert 'MODEL_API_KEY' not in captured['env'] and captured['timeout'] == pdf_extract.PDF_TIMEOUT_SECONDS
    monkeypatch.setattr(pdf_extract.subprocess, 'run', lambda *_args, **_kwargs: SimpleNamespace(
        returncode=0, stdout=b'{"error":"private-provider-key"}'))
    with pytest.raises(pdf_extract.PdfExtractionError, match='PDF 文档无法解析') as error:
        pdf_extract.pdf_text(b'data', 100)
    assert 'private-provider-key' not in str(error.value)


def test_pdf_parsing_does_not_block_other_requests(client, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    owner = signup(client, 'pdf-nonblocking-customer')
    started, release = threading.Event(), threading.Event()
    def slow_parser(_data, _limit):
        started.set()
        if not release.wait(10):
            raise RuntimeError('test parser did not receive release')
        return '测试正文'
    monkeypatch.setattr(attachments, 'pdf_text', slow_parser)
    def upload():
        return client.post('/api/customer/attachment', headers=headers(owner),
                           files={'file': ('slow.pdf', b'PDF fixture', 'application/pdf')})
    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = pool.submit(upload)
        try:
            assert started.wait(5)
            health = pool.submit(client.get, '/health').result(timeout=4)
            assert health.status_code == 200
        finally:
            release.set()
        response = pending.result(timeout=10)
    assert response.status_code == 200 and response.json()['content'] == '测试正文'


def test_pdf_worker_timeout_and_capacity_fail_safely(client, monkeypatch):
    import subprocess
    from threading import BoundedSemaphore
    from types import SimpleNamespace
    from app import pdf_extract
    semaphore = BoundedSemaphore(1)
    monkeypatch.setattr(pdf_extract, '_slots', semaphore)
    def timeout(*_args, **_kwargs):
        raise subprocess.TimeoutExpired(cmd='private command', timeout=1)
    monkeypatch.setattr(pdf_extract.subprocess, 'run', timeout)
    with pytest.raises(pdf_extract.PdfExtractionError, match='PDF 解析超时') as error:
        pdf_extract.pdf_text(b'file', 100)
    assert 'private' not in str(error.value)
    assert semaphore.acquire(blocking=False)
    try:
        with pytest.raises(pdf_extract.PdfExtractionError, match='PDF 解析繁忙'):
            pdf_extract.pdf_text(b'file', 100)
    finally:
        semaphore.release()
    monkeypatch.setattr(pdf_extract.subprocess, 'run', lambda *_args, **_kwargs: SimpleNamespace(
        returncode=0, stdout=b'{"text":"ok"}'))
    assert pdf_extract.pdf_text(b'file', 100) == 'ok'


def test_pdf_resource_limit_never_raises_existing_hard_limit(client):
    from app.pdf_worker import bounded_limit
    assert bounded_limit(256, -1, -1) == 256
    assert bounded_limit(256, 128, -1) == 128
    assert bounded_limit(256, 512, -1) == 256
    with pytest.raises(ValueError):
        bounded_limit(256, 0, -1)


def test_pdf_upload_releases_request_database_connection_before_worker(client, monkeypatch):
    from types import SimpleNamespace
    owner = signup(client, 'pdf-connection-release')
    observed = []
    def fake_store(data, file_name, session_id, user_id):
        observed.append(engine.pool.checkedout())
        return SimpleNamespace(id='pdf-record', file_name=file_name, parsed_text='text',
                               parse_status='SUCCESS', error_message=None)
    monkeypatch.setattr(customer, 'store_pdf_attachment', fake_store)
    response = client.post('/api/customer/attachment', headers=headers(owner),
                           files={'file': ('test.pdf', b'PDF fixture', 'application/pdf')})
    assert response.status_code == 200 and observed == [0]


def test_user_socket_rejects_invalid_frames_and_preserves_valid_utf8_boundary(client):
    owner = signup(client, 'socket-byte-boundary')
    session = client.post('/api/customer/user/sessions', headers=headers(owner)).json()
    with client.websocket_connect('/ws/user?token=' + owner['token']) as ws:
        ws.send_json(['not', 'an', 'object'])
        assert ws.receive_json()['data']['acceptance'] == 'REJECTED'
        for data in [
            {'sessionId': session['sessionId'], 'clientMsgId': 'too-large', 'content': '😀' * 16384},
            {'sessionId': session['sessionId'], 'clientMsgId': 'large-ascii', 'content': 'a' * 65536},
            {'sessionId': session['sessionId'], 'clientMsgId': 'bad-content', 'content': 'x\ud800'},
            {'sessionId': session['sessionId'], 'clientMsgId': 'bad-\ud800', 'content': 'hello'},
            {'sessionId': 'bad-\ud800', 'clientMsgId': 'bad-session', 'content': 'hello'},
        ]:
            ws.send_json({'type': 'chat', 'data': data})
            result = ws.receive_json()
            assert result['type'] == 'error' and result['data']['acceptance'] == 'REJECTED'
            if data['clientMsgId'] == 'bad-\ud800':
                assert result['data']['clientMsgId'] is None
            if data['sessionId'] == 'bad-\ud800':
                assert result['data']['sessionId'] is None
        ws.send_json({'type': 'ping'})
        assert ws.receive_json()['type'] == 'pong'
        valid = '😀' * 16383 + 'abc'
        assert len(valid.encode('utf-8')) == 65535
        ws.send_json({'type': 'chat', 'data': {'sessionId': session['sessionId'], 'clientMsgId': 'boundary', 'content': valid}})
        assert ws.receive_json()['type'] == 'chat_accepted'
        assert ws.receive_json()['type'] == 'chat_done'
    with SessionLocal() as db:
        rows = db.query(Message).filter(Message.session_id == session['sessionId'], Message.sender_type == 'USER').all()
        assert len(rows) == 1 and rows[0].content == valid


def test_sensitive_word_admin_crud_import_export_permissions_and_menu(client):
    with SessionLocal() as db:
        admin_account = AdminAccount(id='ADM-sw', username='sw-admin', password_hash='unused', nickname='管理员',
                                     role='ADMIN', enabled=True, session_epoch=0)
        agent_account = AdminAccount(id='AGT-sw', username='sw-agent', password_hash='unused', nickname='坐席',
                                     role='AGENT', enabled=True, session_epoch=0)
        db.add_all([admin_account, agent_account])
        db.commit()
        auth = {'Authorization': admin_security.issue_admin_token(admin_account)}
        agent_auth = {'Authorization': admin_security.issue_admin_token(agent_account)}
    root = '/api/contentguard'
    assert client.get(f'{root}/sensitive-word/page').status_code == 401
    assert client.get(f'{root}/sensitive-word/page', headers=agent_auth).status_code == 403
    assert client.get(f'{root}/sensitive-word/categories', headers=auth).json()['data'] == \
        ['POLITICS', 'PORN', 'ABUSE', 'COMPETITOR', 'CUSTOM']
    assert client.get(f'{root}/sensitive-word/actions', headers=auth).json()['data'] == ['BLOCK', 'MASK', 'REVIEW']
    empty = client.get(f'{root}/sensitive-word/page', headers=auth).json()['data']
    assert empty == {'pageNum': 1, 'pageSize': 10, 'total': 0, 'list': []}
    payload = {'word': '测试敏感词', 'category': 'CUSTOM', 'action': 'BLOCK', 'enabled': True}
    assert client.post(f'{root}/sensitive-word', json=payload, headers=agent_auth).status_code == 403
    assert client.post(f'{root}/sensitive-word', json=payload, headers=auth).status_code == 200
    duplicate = client.post(f'{root}/sensitive-word', json=payload, headers=auth)
    assert duplicate.status_code == 409 and duplicate.json()['message'] == '该敏感词已存在'
    assert client.post(f'{root}/sensitive-word', json={**payload, 'word': '  '}, headers=auth).status_code == 400
    assert client.post(f'{root}/sensitive-word', json={**payload, 'word': '另词', 'category': 'BAD'}, headers=auth).status_code == 400
    assert client.post(f'{root}/sensitive-word', json={**payload, 'word': '另词', 'action': 'DROP'}, headers=auth).status_code == 400
    assert client.post(f'{root}/sensitive-word', json={**payload, 'word': '长' * 129}, headers=auth).status_code == 422
    page = client.get(f'{root}/sensitive-word/page', params={'keyword': '敏感'}, headers=auth).json()['data']
    assert page['total'] == 1
    word_id = page['list'][0]['id']
    assert page['list'][0] == {'id': word_id, 'word': '测试敏感词', 'category': 'CUSTOM', 'action': 'BLOCK',
                               'enabled': True, 'createdAtMs': page['list'][0]['createdAtMs'],
                               'updatedAtMs': page['list'][0]['updatedAtMs']}
    assert page['list'][0]['createdAtMs'] > 0
    assert client.get(f'{root}/sensitive-word/page', params={'status': 0}, headers=auth).json()['data']['total'] == 0
    assert client.get(f'{root}/sensitive-word/page', params={'category': 'COMPETITOR'}, headers=auth).json()['data']['total'] == 0
    updated = client.put(f'{root}/sensitive-word/{word_id}', json={
        'word': '测试敏感词改', 'category': 'ABUSE', 'action': 'MASK', 'enabled': True}, headers=auth)
    assert updated.status_code == 200
    assert client.put(f'{root}/sensitive-word/{word_id}', json={
        'word': '测试敏感词改', 'category': 'ABUSE', 'action': 'MASK'}, headers=agent_auth).status_code == 403
    assert client.put(f'{root}/sensitive-word/{word_id}/enabled', params={'enabled': 'false'}, headers=auth).status_code == 200
    disabled = client.get(f'{root}/sensitive-word/page', params={'status': 0, 'action': 'MASK'}, headers=auth).json()['data']
    assert disabled['total'] == 1 and disabled['list'][0]['enabled'] is False
    assert client.put(f'{root}/sensitive-word/{word_id}/enabled', params={'enabled': 'true'},
                      headers=agent_auth).status_code == 403
    assert client.post(f'{root}/sensitive-word/import', json=['坏行,BAD,BLOCK'], headers=auth).status_code == 400
    assert client.post(f'{root}/sensitive-word/import', json=['坏行,CUSTOM,BAD'], headers=auth).status_code == 400
    assert client.post(f'{root}/sensitive-word/import', json=['a,b,c,d'], headers=auth).status_code == 400
    assert client.post(f'{root}/sensitive-word/import', json=['长' * 129], headers=auth).status_code == 400
    assert client.post(f'{root}/sensitive-word/import', json=['x'] * 2001, headers=auth).status_code == 400
    imported = client.post(f'{root}/sensitive-word/import', json=[
        '', '测试敏感词改,COMPETITOR,MASK', '只有词面', ' 导入词 ,ABUSE,'], headers=auth)
    assert imported.status_code == 200 and imported.json()['data'] == 3
    assert client.get(f'{root}/sensitive-word/page', headers=auth).json()['data']['total'] == 3
    assert client.post(f'{root}/sensitive-word/import', json=['', '  '], headers=auth).json()['data'] == 0
    exported = client.get(f'{root}/sensitive-word/export', headers=auth).json()['data']
    assert set(exported) == {'测试敏感词改,COMPETITOR,MASK', '只有词面,CUSTOM,BLOCK', '导入词,ABUSE,BLOCK'}
    assert client.delete(f'{root}/sensitive-word/{word_id}', headers=agent_auth).status_code == 403
    assert client.delete(f'{root}/sensitive-word/{word_id}', headers=auth).status_code == 200
    assert client.delete(f'{root}/sensitive-word/{word_id}', headers=auth).status_code == 404
    assert client.put(f'{root}/sensitive-word/999999', json=payload, headers=auth).status_code == 404
    assert client.put(f'{root}/sensitive-word/999999/enabled', params={'enabled': 'true'}, headers=auth).status_code == 404
    menu = client.get('/api/menu/routes', headers=auth).json()['data']
    paths = [child['path'] for group in menu for child in group['children']]
    assert '/contentguard/sensitive-word' in paths and '/contentguard/hit-log' in paths
    agent_paths = [child['path'] for group in client.get('/api/menu/routes', headers=agent_auth).json()['data']
                   for child in group['children']]
    assert '/contentguard/sensitive-word' not in agent_paths and '/contentguard/hit-log' not in agent_paths
    assert client.get(f'{root}/hit-log/page', headers=agent_auth).status_code == 403
    assert client.get(f'{root}/hit-log/stats', headers=agent_auth).status_code == 403


def test_sensitive_words_block_mask_and_review_customer_chat(client, monkeypatch):
    import json
    from app.models import Message, SensitiveWord, SensitiveWordHitLog
    from app.sensitive_words import BLOCKED_INPUT_MESSAGE, BLOCKED_OUTPUT
    with SessionLocal() as db:
        db.add_all([
            SensitiveWord(word='违禁词', category='CUSTOM', action='BLOCK', enabled=True,
                          created_at_ms=1, updated_at_ms=1),
            SensitiveWord(word='竞品名', category='COMPETITOR', action='MASK', enabled=True,
                          created_at_ms=1, updated_at_ms=1),
            SensitiveWord(word='复核词', category='ABUSE', action='REVIEW', enabled=True,
                          created_at_ms=1, updated_at_ms=1),
            SensitiveWord(word='停用词', category='CUSTOM', action='BLOCK', enabled=False,
                          created_at_ms=1, updated_at_ms=1),
        ])
        db.commit()
    user = signup(client, 'sensitive-user')
    session = client.post('/api/customer/user/sessions', headers=headers(user)).json()
    received = []
    replies = []
    async def answer(user_id, history, *_context):
        received.append(history[-1]['content'])
        return replies.pop(0)
    monkeypatch.setattr(agent, 'answer', answer)

    def chat(client_msg_id: str, content: str):
        with client.websocket_connect('/ws/user?token=' + user['token']) as ws:
            ws.send_json({'type': 'chat', 'data': {'sessionId': session['sessionId'], 'content': content,
                                                   'clientMsgId': client_msg_id}})
            first = ws.receive_json()
            if first['type'] == 'error':
                return first
            assert first['type'] == 'chat_accepted'
            second = ws.receive_json()
            return second

    blocked = chat('sw-1', '请介绍一下违禁词')
    assert blocked['type'] == 'error' and blocked['data']['code'] == 'SENSITIVE_CONTENT'
    assert blocked['data']['message'] == BLOCKED_INPUT_MESSAGE and blocked['data']['acceptance'] == 'REJECTED'
    assert received == []
    replies.extend(['正常回复'])
    masked = chat('sw-2', '你们和竞品名比如何')
    assert masked['type'] == 'chat_done' and masked['data']['content'] == '正常回复'
    assert received[-1] == '你们和***比如何'
    replies.extend(['另一个回复'])
    reviewed = chat('sw-3', '提到复核词')
    assert reviewed['type'] == 'chat_done' and reviewed['data']['content'] == '另一个回复'
    assert received[-1] == '提到复核词'
    replies.extend(['输出包含违禁词'])
    out_blocked = chat('sw-4', '普通问题')
    assert out_blocked['type'] == 'chat_done' and out_blocked['data']['content'] == BLOCKED_OUTPUT
    replies.extend(['向你推荐竞品名'])
    out_masked = chat('sw-5', '再问一个')
    assert out_masked['type'] == 'chat_done' and out_masked['data']['content'] == '向你推荐***'
    replies.extend(['说明里包含复核词'])
    out_reviewed = chat('sw-6', '最后一个问题')
    assert out_reviewed['type'] == 'chat_done' and out_reviewed['data']['content'] == '说明里包含复核词'
    replies.extend(['停用词不会被拦截'])
    skipped = chat('sw-7', '停用词测试')
    assert skipped['type'] == 'chat_done' and skipped['data']['content'] == '停用词不会被拦截'
    with SessionLocal() as db:
        user_messages = db.query(Message).filter(Message.session_id == session['sessionId'],
                                                 Message.sender_type == 'USER').order_by(Message.id).all()
        assert [item.content for item in user_messages] == [
            '你们和***比如何', '提到复核词', '普通问题', '再问一个', '最后一个问题', '停用词测试']
        logs = db.query(SensitiveWordHitLog).order_by(SensitiveWordHitLog.id).all()
        assert [(item.direction, item.action, json.loads(item.words_json), item.hit_count, item.agent_name)
                for item in logs] == [
            ('INBOUND', 'BLOCK', ['违禁词'], 1, None),
            ('INBOUND', 'MASK', ['竞品名'], 1, None),
            ('INBOUND', 'REVIEW', ['复核词'], 1, None),
            ('OUTBOUND', 'BLOCK', ['违禁词'], 1, '客服助手'),
            ('OUTBOUND', 'MASK', ['竞品名'], 1, '客服助手'),
            ('OUTBOUND', 'REVIEW', ['复核词'], 1, '客服助手'),
        ]
        assert logs[0].session_id == session['sessionId'] and logs[0].user_id == user['userId']
        assert logs[0].snippet == '请介绍一下违禁词'
        assert json.loads(logs[4].categories_json) == ['COMPETITOR']


def test_sensitive_hit_log_page_and_stats_filters(client):
    from datetime import datetime, timedelta, timezone
    from app.models import AdminAccount, SensitiveWordHitLog
    tz = timezone(timedelta(hours=8))
    def ms(day: int, hour: int):
        return int(datetime(2026, 1, day, hour, tzinfo=tz).timestamp() * 1000)
    with SessionLocal() as db:
        db.add_all([
            AdminAccount(id='ADM-hit', username='hit-admin', password_hash='unused', nickname='管理员',
                         role='ADMIN', enabled=True, session_epoch=0),
            SensitiveWordHitLog(direction='INBOUND', action='BLOCK', words_json='["违禁词","竞品名"]',
                words_text='违禁词,竞品名', categories_json='["CUSTOM","COMPETITOR"]', hit_count=2,
                agent_name=None, session_id='S-1', user_id='U-1', snippet='输入片段', created_at_ms=ms(1, 10)),
            SensitiveWordHitLog(direction='OUTBOUND', action='MASK', words_json='["违禁词"]',
                words_text='违禁词', categories_json='["CUSTOM"]', hit_count=1, agent_name='客服助手',
                session_id='S-1', user_id='U-1', snippet='输出片段', created_at_ms=ms(1, 11)),
            SensitiveWordHitLog(direction='INBOUND', action='REVIEW', words_json='["复核词"]',
                words_text='复核词', categories_json='["ABUSE"]', hit_count=1, agent_name=None,
                session_id='S-2', user_id='U-2', snippet='另一片段', created_at_ms=ms(2, 9)),
        ])
        db.commit()
        auth = {'Authorization': admin_security.issue_admin_token(db.get(AdminAccount, 'ADM-hit'))}
    page = client.get('/api/contentguard/hit-log/page', headers=auth).json()['data']
    assert page['total'] == 3
    assert [item['id'] for item in page['list']] == [3, 2, 1]
    assert page['list'][0]['words'] == ['复核词'] and page['list'][0]['categories'] == ['ABUSE']
    assert client.get('/api/contentguard/hit-log/page', params={'direction': 'INBOUND'},
                      headers=auth).json()['data']['total'] == 2
    assert client.get('/api/contentguard/hit-log/page', params={'action': 'MASK'},
                      headers=auth).json()['data']['list'][0]['agentName'] == '客服助手'
    assert client.get('/api/contentguard/hit-log/page', params={'keyword': '竞品'},
                      headers=auth).json()['data']['total'] == 1
    assert client.get('/api/contentguard/hit-log/page', params={'sessionId': 'S-2'},
                      headers=auth).json()['data']['total'] == 1
    assert client.get('/api/contentguard/hit-log/page', params={'startMs': ms(1, 10), 'endMs': ms(1, 11)},
                      headers=auth).json()['data']['total'] == 2
    assert client.get('/api/contentguard/hit-log/page', params={'pageNum': 2, 'pageSize': 2},
                      headers=auth).json()['data']['list'][0]['id'] == 1
    stats = client.get('/api/contentguard/hit-log/stats', headers=auth).json()['data']
    assert stats['total'] == 4 and stats['trendGranularity'] == 'day'
    assert stats['byAction'] == [{'label': 'BLOCK', 'total': 2}, {'label': 'MASK', 'total': 1},
                                 {'label': 'REVIEW', 'total': 1}]
    assert stats['byDirection'] == [{'label': 'INBOUND', 'total': 3}, {'label': 'OUTBOUND', 'total': 1}]
    assert stats['topWords'] == [{'label': '违禁词', 'total': 2}, {'label': '复核词', 'total': 1},
                                 {'label': '竞品名', 'total': 1}]
    assert stats['trend'] == [{'label': '2026-01-01', 'total': 3}, {'label': '2026-01-02', 'total': 1}]
    hour_stats = client.get('/api/contentguard/hit-log/stats', params={
        'startMs': ms(1, 10), 'endMs': ms(1, 12)}, headers=auth).json()['data']
    assert hour_stats['trendGranularity'] == 'hour'
    assert hour_stats['trend'] == [{'label': '2026-01-01 10:00', 'total': 2},
                                   {'label': '2026-01-01 11:00', 'total': 1}]
    filtered = client.get('/api/contentguard/hit-log/stats', params={'direction': 'OUTBOUND'},
                          headers=auth).json()['data']
    assert filtered['total'] == 1 and filtered['byAction'] == [{'label': 'MASK', 'total': 1}]


def test_rate_limit_rule_admin_crud_permissions_and_menu(client):
    with SessionLocal() as db:
        admin_account = AdminAccount(id='ADM-rl', username='rl-admin', password_hash='unused', nickname='管理员',
                                     role='ADMIN', enabled=True, session_epoch=0)
        agent_account = AdminAccount(id='AGT-rl', username='rl-agent', password_hash='unused', nickname='坐席',
                                     role='AGENT', enabled=True, session_epoch=0)
        db.add_all([admin_account, agent_account])
        db.commit()
        auth = {'Authorization': admin_security.issue_admin_token(admin_account)}
        agent_auth = {'Authorization': admin_security.issue_admin_token(agent_account)}
    root = '/api/contentguard/rate-limit-rule'
    assert client.get(f'{root}/page').status_code == 401
    assert client.get(f'{root}/page', headers=agent_auth).status_code == 403
    assert client.get(f'{root}/dimensions', headers=auth).json()['data'] == ['API_KEY', 'IP', 'GLOBAL']
    assert client.get(f'{root}/algorithms', headers=auth).json()['data'] == ['FIXED_WINDOW', 'SLIDING_WINDOW']
    assert client.get(f'{root}/page', headers=auth).json()['data'] == {
        'pageNum': 1, 'pageSize': 10, 'total': 0, 'list': []}
    payload = {'ruleName': '订单限流', 'pathPrefix': '/api/customer/user/orders', 'dimension': 'IP',
               'limitCount': 30, 'algorithm': 'FIXED_WINDOW', 'windowSeconds': 60, 'priority': 10, 'enabled': True}
    assert client.post(root, json=payload, headers=agent_auth).status_code == 403
    assert client.post(root, json=payload, headers=auth).status_code == 200
    duplicate = client.post(root, json=payload, headers=auth)
    assert duplicate.status_code == 409 and duplicate.json()['message'] == '规则名已存在'
    assert client.post(root, json={**payload, 'ruleName': 'x', 'pathPrefix': 'api/no-slash'},
                       headers=auth).status_code == 400
    assert client.post(root, json={**payload, 'ruleName': 'x', 'pathPrefix': '/'}, headers=auth).status_code == 400
    assert client.post(root, json={**payload, 'ruleName': 'x', 'dimension': 'USER'}, headers=auth).status_code == 400
    assert client.post(root, json={**payload, 'ruleName': 'x', 'algorithm': 'TOKEN'}, headers=auth).status_code == 400
    assert client.post(root, json={**payload, 'ruleName': 'x', 'limitCount': 0}, headers=auth).status_code == 422
    assert client.post(root, json={**payload, 'ruleName': 'x', 'windowSeconds': 3601}, headers=auth).status_code == 422
    assert client.post(root, json={**payload, 'ruleName': 'x', 'priority': 10000}, headers=auth).status_code == 422
    assert client.post(root, json={**payload, 'ruleName': '兜底规则', 'priority': 5, 'dimension': 'GLOBAL',
                                   'algorithm': 'SLIDING_WINDOW', 'enabled': False}, headers=auth).status_code == 200
    page = client.get(f'{root}/page', headers=auth).json()['data']
    assert page['total'] == 2 and [item['ruleName'] for item in page['list']] == ['兜底规则', '订单限流']
    assert page['list'][0] == {'id': page['list'][0]['id'], 'ruleName': '兜底规则',
        'pathPrefix': '/api/customer/user/orders', 'dimension': 'GLOBAL', 'limitCount': 30,
        'algorithm': 'SLIDING_WINDOW', 'windowSeconds': 60, 'priority': 5, 'enabled': False,
        'createdAtMs': page['list'][0]['createdAtMs'], 'updatedAtMs': page['list'][0]['updatedAtMs']}
    assert client.get(f'{root}/page', params={'keyword': '订单'}, headers=auth).json()['data']['total'] == 1
    assert client.get(f'{root}/page', params={'keyword': 'customer/user'}, headers=auth).json()['data']['total'] == 2
    assert client.get(f'{root}/page', params={'status': 1}, headers=auth).json()['data']['total'] == 1
    rule_id = page['list'][1]['id']
    assert client.put(f'{root}/{rule_id}', json={**payload, 'limitCount': 50}, headers=agent_auth).status_code == 403
    assert client.put(f'{root}/{rule_id}', json={**payload, 'limitCount': 50}, headers=auth).status_code == 200
    assert client.put(f'{root}/{rule_id}', json={**payload, 'ruleName': '兜底规则'}, headers=auth).status_code == 409
    assert client.put(f'{root}/{rule_id}/enabled', params={'enabled': 'false'}, headers=auth).status_code == 200
    assert client.get(f'{root}/page', params={'status': 0}, headers=auth).json()['data']['total'] == 2
    assert client.put(f'{root}/{rule_id}/enabled', params={'enabled': 'true'}, headers=agent_auth).status_code == 403
    assert client.delete(f'{root}/{rule_id}', headers=agent_auth).status_code == 403
    assert client.delete(f'{root}/{rule_id}', headers=auth).status_code == 200
    assert client.delete(f'{root}/{rule_id}', headers=auth).status_code == 404
    assert client.put(f'{root}/999999', json=payload, headers=auth).status_code == 404
    assert client.put(f'{root}/999999/enabled', params={'enabled': 'true'}, headers=auth).status_code == 404
    menu = client.get('/api/menu/routes', headers=auth).json()['data']
    assert any(child['path'] == '/contentguard/rate-limit' for group in menu for child in group['children'])
    agent_menu = client.get('/api/menu/routes', headers=agent_auth).json()['data']
    assert all(child['path'] != '/contentguard/rate-limit' for group in agent_menu for child in group['children'])


def test_rate_limit_rules_enforced_by_middleware(client):
    import time
    from app.rate_limit import LIMITER
    LIMITER.reset()
    with SessionLocal() as db:
        account = AdminAccount(id='ADM-rle', username='rle-admin', password_hash='unused', nickname='管理员',
                               role='ADMIN', enabled=True, session_epoch=0)
        db.add(account)
        db.commit()
        auth = {'Authorization': admin_security.issue_admin_token(account)}
    root = '/api/contentguard/rate-limit-rule'
    path = '/api/customer/user/orders'
    payload = {'ruleName': '订单滑动限流', 'pathPrefix': path, 'dimension': 'IP', 'limitCount': 2,
               'algorithm': 'SLIDING_WINDOW', 'windowSeconds': 1, 'priority': 10, 'enabled': True}
    assert client.post(root, json=payload, headers=auth).status_code == 200
    assert client.get(path).status_code == 401
    assert client.get(path).status_code == 401
    limited = client.get(path)
    assert limited.status_code == 429 and limited.json() == {'message': '请求过于频繁，请稍后重试'}
    assert limited.headers['Retry-After'] == '1'
    time.sleep(1.05)
    assert client.get(path).status_code == 401
    rule_id = client.get(f'{root}/page', headers=auth).json()['data']['list'][0]['id']
    assert client.put(f'{root}/{rule_id}/enabled', params={'enabled': 'false'}, headers=auth).status_code == 200
    assert client.get(path).status_code == 401
    assert client.put(f'{root}/{rule_id}/enabled', params={'enabled': 'true'}, headers=auth).status_code == 200
    key_rule = {'ruleName': '按Key限流', 'pathPrefix': path, 'dimension': 'API_KEY', 'limitCount': 1,
                'algorithm': 'FIXED_WINDOW', 'windowSeconds': 60, 'priority': 1, 'enabled': True}
    assert client.post(root, json=key_rule, headers=auth).status_code == 200
    assert client.get(path, headers={'X-API-Key': 'key-a'}).status_code == 401
    assert client.get(path, headers={'X-API-Key': 'key-a'}).status_code == 429
    assert client.get(path, headers={'X-API-Key': 'key-b'}).status_code == 401
    assert client.put(f'{root}/{rule_id}/enabled', params={'enabled': 'false'}, headers=auth).status_code == 200
    LIMITER.reset()

def test_subject_quota_admin_crud_permissions_and_menu(client):
    import time
    from app.models import AdminAccount, SubjectQuotaHit
    with SessionLocal() as db:
        admin_account = AdminAccount(id='ADM-sq', username='sq-admin', password_hash='unused', nickname='配额管理员',
                                     role='ADMIN', enabled=True, session_epoch=0)
        agent_account = AdminAccount(id='AGT-sq', username='sq-agent', password_hash='unused', nickname='配额坐席',
                                     role='AGENT', enabled=True, session_epoch=0)
        db.add_all([admin_account, agent_account])
        db.commit()
        auth = {'Authorization': admin_security.issue_admin_token(admin_account)}
        agent_auth = {'Authorization': admin_security.issue_admin_token(agent_account)}

    root = '/api/subject-quota'
    assert client.get(f'{root}/levels').status_code == 401
    assert client.get(f'{root}/levels', headers=agent_auth).status_code == 403
    assert client.get(f'{root}/levels', headers=auth).json()['data'] == []
    payload = {'levelCode': 'vip', 'levelName': 'VIP用户', 'subjectType': 'USER', 'windowSeconds': 1800,
               'tokenLimit': 200000, 'requestLimit': 300, 'exceedAction': 'BLOCK', 'enabled': True,
               'remark': '付费用户'}
    assert client.post(f'{root}/levels', json=payload, headers=agent_auth).status_code == 403
    assert client.post(f'{root}/levels', json={**payload, 'levelCode': '  '}, headers=auth).status_code == 400
    assert client.post(f'{root}/levels', json={**payload, 'levelName': '  '}, headers=auth).status_code == 400
    assert client.post(f'{root}/levels', json={**payload, 'subjectType': 'BAD'}, headers=auth).status_code == 400
    assert client.post(f'{root}/levels', json={**payload, 'exceedAction': 'DROP'}, headers=auth).status_code == 400
    assert client.post(f'{root}/levels', json={**payload, 'windowSeconds': 59}, headers=auth).status_code == 422
    assert client.post(f'{root}/levels', json={**payload, 'tokenLimit': -1}, headers=auth).status_code == 422
    assert client.post(f'{root}/levels', json={**payload, 'requestLimit': -1}, headers=auth).status_code == 422
    assert client.post(f'{root}/levels', json=payload, headers=auth).status_code == 200
    assert client.post(f'{root}/levels', json={**payload, 'levelName': 'VIP会员', 'tokenLimit': 250000,
                                              'remark': ''}, headers=auth).status_code == 200
    levels = client.get(f'{root}/levels', headers=auth).json()['data']
    assert levels == [{'tenantId': 'default', 'levelCode': 'vip', 'levelName': 'VIP会员',
                       'subjectType': 'USER', 'windowSeconds': 1800, 'tokenLimit': 250000,
                       'requestLimit': 300, 'exceedAction': 'BLOCK', 'enabled': True, 'remark': None}]
    admin_level = {'levelCode': 'admin-default', 'levelName': '后台用户', 'subjectType': 'ADMIN_USER',
                   'windowSeconds': 3600, 'tokenLimit': 2000000, 'requestLimit': 200,
                   'exceedAction': 'BLOCK', 'enabled': True, 'remark': None}
    assert client.post(f'{root}/levels', json=admin_level, headers=auth).status_code == 200
    assert [item['levelCode'] for item in client.get(f'{root}/levels', headers=auth).json()['data']] == \
        ['admin-default', 'vip']

    owner = signup(client, 'sq-user-a')
    signup(client, 'sq-user-b')
    page = client.get(f'{root}/users', params={'pageNum': 1, 'pageSize': 1}, headers=auth).json()['data']
    assert page['total'] == 2 and page['pageNum'] == 1 and page['pageSize'] == 1 and len(page['list']) == 1
    first = page['list'][0]
    assert set(first) == {'userId', 'username', 'nickname', 'levelCode', 'status'}
    assert first['username'] == 'sq-user-a' and first['status'] == 'ACTIVE' and first['levelCode'] is None
    second_page = client.get(f'{root}/users', params={'pageNum': 2, 'pageSize': 1}, headers=auth).json()['data']
    assert [item['username'] for item in second_page['list']] == ['sq-user-b']
    assert client.get(f'{root}/users', params={'keyword': 'sq-user-b'}, headers=auth).json()['data']['total'] == 1
    assert client.get(f'{root}/users', params={'keyword': 'SQ-USER'}, headers=auth).json()['data']['total'] == 2

    assert client.post(f'{root}/users/level', json={'userId': owner['userId'], 'levelCode': 'vip'},
                       headers=agent_auth).status_code == 403
    assert client.post(f'{root}/users/level', json={'userId': owner['userId'], 'levelCode': 'ghost'},
                       headers=auth).status_code == 400
    assert client.post(f'{root}/users/level', json={'userId': '  ', 'levelCode': 'vip'},
                       headers=auth).status_code == 400
    assert client.post(f'{root}/users/level', json={'userId': owner['userId'], 'levelCode': 'vip'},
                       headers=auth).status_code == 200
    with SessionLocal() as db:
        assert db.get(User, owner['userId']).level_code == 'vip'
    updated = client.get(f'{root}/users', params={'keyword': 'sq-user-a'}, headers=auth).json()['data']['list'][0]
    assert updated['levelCode'] == 'vip'
    assert client.post(f'{root}/users/level', json={'userId': owner['userId'], 'levelCode': ''},
                       headers=auth).status_code == 200
    with SessionLocal() as db:
        assert db.get(User, owner['userId']).level_code is None

    admin_users = client.get(f'{root}/admin-users', params={'keyword': 'sq-admin'},
                             headers=auth).json()['data']
    assert admin_users['total'] == 1
    assert admin_users['list'][0] == {'userId': 'ADM-sq', 'username': 'sq-admin', 'nickname': '配额管理员',
                                      'levelCode': None, 'status': 1}
    assert client.post(f'{root}/admin-users/level', json={'userId': 'ADM-sq', 'levelCode': 'admin-default'},
                       headers=agent_auth).status_code == 403
    assert client.post(f'{root}/admin-users/level', json={'userId': 'ADM-sq', 'levelCode': 'ghost'},
                       headers=auth).status_code == 400
    assert client.post(f'{root}/admin-users/level', json={'userId': 'ADM-sq', 'levelCode': 'admin-default'},
                       headers=auth).status_code == 200
    with SessionLocal() as db:
        assert db.get(AdminAccount, 'ADM-sq').level_code == 'admin-default'
    assert client.get(f'{root}/admin-users', params={'keyword': 'sq-admin'}, headers=auth).json()['data']['list'][0][
        'levelCode'] == 'admin-default'
    assert client.post(f'{root}/admin-users/level', json={'userId': 'ADM-sq', 'levelCode': None},
                       headers=auth).status_code == 200
    with SessionLocal() as db:
        assert db.get(AdminAccount, 'ADM-sq').level_code is None

    now = time.time_ns() // 1_000_000
    with SessionLocal() as db:
        db.add_all([
            SubjectQuotaHit(subject_type='USER', subject_id='U-a', level_code='vip', limit_kind='REQUEST',
                            used=100, limit_value=100, window_seconds=1800, action='BLOCK',
                            resource='/api/customer/user/orders', created_at_ms=now - 1000),
            SubjectQuotaHit(subject_type='USER', subject_id='U-a', level_code='free', limit_kind='TOKEN',
                            used=50, limit_value=50, window_seconds=1800, action='WARN',
                            resource='ws:chat', created_at_ms=now - 500),
            SubjectQuotaHit(subject_type='USER', subject_id='U-b', level_code='free', limit_kind='REQUEST',
                            used=1, limit_value=1, window_seconds=1800, action='BLOCK',
                            resource='/api/customer/user/tickets', created_at_ms=now - 25 * 3_600_000),
        ])
        db.commit()
    hits = client.get(f'{root}/hits', headers=auth).json()['data']
    assert [(item['subjectId'], item['limitKind'], item['action']) for item in hits] == \
        [('U-a', 'TOKEN', 'WARN'), ('U-a', 'REQUEST', 'BLOCK')]
    assert hits[0] == {'subjectType': 'USER', 'subjectId': 'U-a', 'levelCode': 'free', 'limitKind': 'TOKEN',
                       'used': 50, 'limitValue': 50, 'windowSeconds': 1800, 'action': 'WARN',
                       'resource': 'ws:chat', 'createdAtMs': now - 500}
    assert len(client.get(f'{root}/hits', params={'hours': 48}, headers=auth).json()['data']) == 3
    assert len(client.get(f'{root}/hits', params={'hours': 24, 'limit': 1}, headers=auth).json()['data']) == 1
    assert len(client.get(f'{root}/hits', params={'hours': 0, 'limit': 0}, headers=auth).json()['data']) == 2
    rank = client.get(f'{root}/hits/rank', headers=auth).json()['data']
    assert rank == [{'subjectType': 'USER', 'subjectId': 'U-a', 'levelCode': 'vip',
                     'hitCount': 2, 'lastHitAtMs': now - 500}]
    rank_48 = client.get(f'{root}/hits/rank', params={'hours': 48}, headers=auth).json()['data']
    assert [item['subjectId'] for item in rank_48] == ['U-a', 'U-b']
    assert len(client.get(f'{root}/hits/rank', params={'hours': 48, 'limit': 1}, headers=auth).json()['data']) == 1

    assert client.delete(f'{root}/levels', params={'levelCode': 'vip'}, headers=agent_auth).status_code == 403
    assert client.delete(f'{root}/levels', params={'levelCode': 'vip'}, headers=auth).status_code == 200
    assert client.delete(f'{root}/levels', params={'levelCode': 'vip'}, headers=auth).status_code == 200
    assert [item['levelCode'] for item in client.get(f'{root}/levels', headers=auth).json()['data']] == \
        ['admin-default']
    menu = client.get('/api/menu/routes', headers=auth).json()['data']
    assert any(child['path'] == '/contentguard/subject-quota' for group in menu for child in group['children'])
    agent_menu = client.get('/api/menu/routes', headers=agent_auth).json()['data']
    assert all(child['path'] != '/contentguard/subject-quota'
               for group in agent_menu for child in group['children'])


def test_subject_quota_runtime_enforcement_and_quota_snapshot(client, monkeypatch):
    from dataclasses import replace
    from app import subject_quota as sq
    from app.models import SubjectQuotaHit
    with SessionLocal() as db:
        admin_account = AdminAccount(id='ADM-sqrun', username='sqrun-admin', password_hash='unused',
                                     nickname='配额管理员', role='ADMIN', enabled=True, session_epoch=0)
        db.add(admin_account)
        db.commit()
        auth = {'Authorization': admin_security.issue_admin_token(admin_account)}
    admin_root = '/api/subject-quota'

    def save_level(**fields):
        payload = {'levelCode': 'strict', 'levelName': '严格档', 'subjectType': 'USER', 'windowSeconds': 60,
                   'tokenLimit': 50, 'requestLimit': 2, 'exceedAction': 'BLOCK', 'enabled': True}
        payload.update(fields)
        assert client.post(f'{admin_root}/levels', json=payload, headers=auth).status_code == 200

    def assign_level(user_id: str, level_code: str | None):
        assert client.post(f'{admin_root}/users/level', json={'userId': user_id, 'levelCode': level_code},
                           headers=auth).status_code == 200

    save_level()
    disabled_user = signup(client, 'sq-disabled')
    assign_level(disabled_user['userId'], 'strict')
    for _ in range(4):
        assert client.get('/api/customer/user/orders', headers=headers(disabled_user)).status_code == 200
    assert client.get('/api/customer/user/quota', headers=headers(disabled_user)).json() == {
        'levelCode': None, 'windowSeconds': 0, 'tokenUsed': 0, 'tokenLimit': 0, 'tokenRemaining': -1,
        'requestUsed': 0, 'requestLimit': 0, 'requestRemaining': -1, 'limited': False}

    monkeypatch.setattr(sq, 'settings', replace(sq.settings, subject_quota_enabled=True))
    sq.reset_runtime()
    user = signup(client, 'sq-runtime')
    session = client.post('/api/customer/user/sessions', headers=headers(user)).json()
    sq.reset_runtime()
    # 无分档时回落内置 free 档；额度自查接口本身不计数。
    builtin = client.get('/api/customer/user/quota', headers=headers(user)).json()
    assert builtin == {'levelCode': 'free', 'windowSeconds': 1800, 'tokenUsed': 0, 'tokenLimit': 50000,
                       'tokenRemaining': 50000, 'requestUsed': 0, 'requestLimit': 100,
                       'requestRemaining': 100, 'limited': True}
    assert client.get('/api/customer/user/quota', headers=headers(user)).json()['requestUsed'] == 0
    assign_level(user['userId'], 'strict')
    assert client.get('/api/customer/user/quota', headers=headers(user)).json() == {
        'levelCode': 'strict', 'windowSeconds': 60, 'tokenUsed': 0, 'tokenLimit': 50, 'tokenRemaining': 50,
        'requestUsed': 0, 'requestLimit': 2, 'requestRemaining': 2, 'limited': True}
    sq.reset_runtime()
    assert client.get('/api/customer/user/orders', headers=headers(user)).status_code == 200
    assert client.get('/api/customer/user/orders', headers=headers(user)).status_code == 200
    denied = client.get('/api/customer/user/orders', headers=headers(user))
    assert denied.status_code == 429 and denied.headers['Retry-After'] == '60'
    assert denied.json() == {'status': 429, 'error': 'Too Many Requests', 'kind': 'REQUEST',
                             'retryAfterSeconds': 60,
                             'message': '提问太频繁了：最近 1 分钟内已达 2 次上限，请稍后再试。'}
    with SessionLocal() as db:
        hits = db.query(SubjectQuotaHit).filter(SubjectQuotaHit.subject_id == user['userId']).all()
        assert len(hits) == 1
        hit = hits[0]
        assert (hit.subject_type, hit.level_code, hit.limit_kind, hit.used, hit.limit_value,
                hit.window_seconds, hit.action, hit.resource) == \
            ('USER', 'strict', 'REQUEST', 2, 2, 60, 'BLOCK', '/api/customer/user/orders')
    # 超限后额度自查与恢复读取仍可用，且不再消耗额度。
    quota_after = client.get('/api/customer/user/quota', headers=headers(user)).json()
    assert quota_after['requestUsed'] == 2 and quota_after['requestRemaining'] == 0
    assert client.get(f"/api/customer/user/sessions/{session['sessionId']}/messages",
                      headers=headers(user)).status_code == 200
    assert client.get(f"/api/customer/user/tickets/{session['ticketId']}",
                      headers=headers(user)).status_code == 200
    assert client.get('/api/customer/user/quota', headers=headers(user)).json()['requestUsed'] == 2

    # token 维度：没有次数上限时不记录请求数，只累加模型 token。
    save_level(levelCode='token-only', levelName='Token档', tokenLimit=100, requestLimit=0, windowSeconds=60)
    token_user = signup(client, 'sq-token')
    assign_level(token_user['userId'], 'token-only')
    sq.reset_runtime()
    initial = client.get('/api/customer/user/quota', headers=headers(token_user)).json()
    assert initial == {'levelCode': 'token-only', 'windowSeconds': 60, 'tokenUsed': 0, 'tokenLimit': 100,
                       'tokenRemaining': 100, 'requestUsed': 0, 'requestLimit': 0, 'requestRemaining': -1,
                       'limited': True}
    sq.record_tokens(sq.QuotaSubject.user(token_user['userId']), 120)
    token_denied = client.get('/api/customer/user/orders', headers=headers(token_user))
    assert token_denied.status_code == 429 and token_denied.headers['Retry-After'] == '60'
    assert token_denied.json()['kind'] == 'TOKEN'
    assert token_denied.json()['message'] == '最近 1 分钟的用量额度已用完，请稍后再试或联系管理员提升额度。'
    token_quota = client.get('/api/customer/user/quota', headers=headers(token_user)).json()
    assert token_quota['tokenUsed'] == 120 and token_quota['tokenRemaining'] == 0
    assert token_quota['requestUsed'] == 0 and token_quota['requestRemaining'] == -1
    with SessionLocal() as db:
        token_hit = db.query(SubjectQuotaHit).filter(SubjectQuotaHit.subject_id == token_user['userId']).one()
        assert (token_hit.limit_kind, token_hit.used, token_hit.limit_value, token_hit.action) == \
            ('TOKEN', 120, 100, 'BLOCK')

    # WARN 只记录命中，不拦截请求。
    save_level(levelCode='warn-level', levelName='观察档', requestLimit=1, tokenLimit=0,
               exceedAction='WARN', windowSeconds=60)
    warn_user = signup(client, 'sq-warn')
    assign_level(warn_user['userId'], 'warn-level')
    sq.reset_runtime()
    for _ in range(3):
        assert client.get('/api/customer/user/orders', headers=headers(warn_user)).status_code == 200
    warn_quota = client.get('/api/customer/user/quota', headers=headers(warn_user)).json()
    assert warn_quota['requestUsed'] == 3 and warn_quota['requestLimit'] == 1
    assert warn_quota['requestRemaining'] == 0 and warn_quota['limited'] is True
    with SessionLocal() as db:
        warn_hits = db.query(SubjectQuotaHit).filter(SubjectQuotaHit.subject_id == warn_user['userId']) \
            .order_by(SubjectQuotaHit.id).all()
        assert [(item.action, item.used, item.limit_kind) for item in warn_hits] == \
            [('WARN', 1, 'REQUEST'), ('WARN', 2, 'REQUEST')]

    # 匿名 IP 与 API Key 主体：API Key 只保存指纹，不落明文。
    save_level(levelCode='anonymous', levelName='匿名档', subjectType='IP', tokenLimit=0, requestLimit=1,
               windowSeconds=60)
    assert client.get('/api/customer/user/orders').status_code == 401
    ip_denied = client.get('/api/customer/user/orders')
    assert ip_denied.status_code == 429 and ip_denied.json()['kind'] == 'REQUEST'
    save_level(levelCode='api-key', levelName='接入档', subjectType='API_KEY', tokenLimit=0, requestLimit=1,
               windowSeconds=60)
    api_headers = {'X-API-Key': 'plain-secret-key'}
    assert client.get('/api/customer/user/orders', headers=api_headers).status_code == 401
    key_denied = client.get('/api/customer/user/orders', headers=api_headers)
    assert key_denied.status_code == 429 and key_denied.json()['kind'] == 'REQUEST'
    with SessionLocal() as db:
        api_hit = db.query(SubjectQuotaHit).filter(SubjectQuotaHit.subject_type == 'API_KEY').one()
        assert api_hit.subject_id != 'plain-secret-key' and len(api_hit.subject_id) == 16

    # 滑动窗口过期后释放额度。
    counter = sq.WindowCounter()
    clock = [100.0]
    original_monotonic = sq.time.monotonic
    monkeypatch.setattr(sq.time, 'monotonic', lambda: clock[0])
    try:
        counter.increment('window-key', 2, 60)
        assert counter.current_sum('window-key', 60) == 2
        clock[0] = 161.0
        assert counter.current_sum('window-key', 60) == 0
    finally:
        monkeypatch.setattr(sq.time, 'monotonic', original_monotonic)


def test_subject_quota_ws_chat_and_token_recorder(client, monkeypatch):
    from dataclasses import replace
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, LLMResult
    from app import subject_quota as sq
    from app.model_call_recorder import ModelCallRecorder
    from app.models import Message, ModelCallObservation, SubjectQuotaHit
    monkeypatch.setattr(sq, 'settings', replace(sq.settings, subject_quota_enabled=True))
    with SessionLocal() as db:
        admin_account = AdminAccount(id='ADM-sqws', username='sqws-admin', password_hash='unused',
                                     nickname='配额管理员', role='ADMIN', enabled=True, session_epoch=0)
        db.add(admin_account)
        db.commit()
        auth = {'Authorization': admin_security.issue_admin_token(admin_account)}
    root = '/api/subject-quota'
    assert client.post(f'{root}/levels', json={
        'levelCode': 'chat-limit', 'levelName': '对话档', 'subjectType': 'USER', 'windowSeconds': 60,
        'tokenLimit': 0, 'requestLimit': 1, 'exceedAction': 'BLOCK', 'enabled': True}, headers=auth).status_code == 200
    assert client.post(f'{root}/levels', json={
        'levelCode': 'token-limit', 'levelName': 'Token档', 'subjectType': 'USER', 'windowSeconds': 60,
        'tokenLimit': 10, 'requestLimit': 0, 'exceedAction': 'BLOCK', 'enabled': True}, headers=auth).status_code == 200

    owner = signup(client, 'sqws-user')
    session = client.post('/api/customer/user/sessions', headers=headers(owner)).json()
    assert client.post(f'{root}/users/level', json={'userId': owner['userId'], 'levelCode': 'chat-limit'},
                       headers=auth).status_code == 200
    sq.reset_runtime()
    replies = ['第一条回复']
    received = []

    async def answer(user_id, history, *_context):
        received.append(history[-1]['content'])
        return replies.pop(0)

    monkeypatch.setattr(agent, 'answer', answer)

    with client.websocket_connect('/ws/user?token=' + owner['token']) as ws:
        ws.send_json({'type': 'chat', 'data': {'sessionId': session['sessionId'], 'content': '你好',
                                               'clientMsgId': 'sq-ws-1'}})
        accepted = ws.receive_json()
        assert accepted['type'] == 'chat_accepted'
        done = ws.receive_json()
        assert done['type'] == 'chat_done' and done['data']['content'] == '第一条回复'
    with client.websocket_connect('/ws/user?token=' + owner['token']) as ws:
        ws.send_json({'type': 'chat', 'data': {'sessionId': session['sessionId'], 'content': '再问一次',
                                               'clientMsgId': 'sq-ws-2'}})
        blocked = ws.receive_json()
    assert blocked['type'] == 'error'
    assert blocked['data']['code'] == 'CHAT_QUOTA_EXCEEDED'
    assert blocked['data']['message'] == '提问太频繁了：最近 1 分钟内已达 1 次上限，请稍后再试。'
    assert blocked['data']['acceptance'] == 'REJECTED'
    assert received == ['你好']
    with SessionLocal() as db:
        user_messages = db.query(Message).filter(Message.session_id == session['sessionId'],
                                                 Message.sender_type == 'USER').all()
        assert [item.content for item in user_messages] == ['你好']
        hit = db.query(SubjectQuotaHit).filter(SubjectQuotaHit.subject_type == 'USER',
                                               SubjectQuotaHit.subject_id == owner['userId']).one()
        assert (hit.limit_kind, hit.used, hit.limit_value, hit.resource, hit.action) == \
            ('REQUEST', 1, 1, 'ws:chat', 'BLOCK')

    token_owner = signup(client, 'sqws-token')
    token_session = client.post('/api/customer/user/sessions', headers=headers(token_owner)).json()
    assert client.post(f'{root}/users/level', json={'userId': token_owner['userId'], 'levelCode': 'token-limit'},
                       headers=auth).status_code == 200
    with SessionLocal() as db:
        db.add(Message(message_id='MSG-sqws-token', session_id=token_session['sessionId'],
                       ticket_id=token_session['ticketId'], sender_type='USER', sender_id=token_owner['userId'],
                       content='问题', created_at_ms=1))
        db.commit()
    sq.reset_runtime()
    recorder = ModelCallRecorder(token_session['sessionId'], 'MSG-sqws-token', 'test-model',
                                 sq.QuotaSubject.user(token_owner['userId']))
    run = uuid4()
    recorder.on_chat_model_start({}, [], run_id=run)
    response = LLMResult(generations=[[ChatGeneration(message=AIMessage(
        content='答复', usage_metadata={'input_tokens': 7, 'output_tokens': 3, 'total_tokens': 10}))]])
    recorder.on_llm_end(response, run_id=run)
    with SessionLocal() as db:
        assert db.get(ModelCallObservation, str(run)) is not None
    quota = client.get('/api/customer/user/quota', headers=headers(token_owner)).json()
    assert quota['tokenUsed'] == 10 and quota['tokenRemaining'] == 0 and quota['limited'] is True
    denied = client.get('/api/customer/user/orders', headers=headers(token_owner))
    assert denied.status_code == 429 and denied.json()['kind'] == 'TOKEN'
    with SessionLocal() as db:
        token_hit = db.query(SubjectQuotaHit).filter(SubjectQuotaHit.subject_id == token_owner['userId']).one()
        assert (token_hit.limit_kind, token_hit.used, token_hit.limit_value) == ('TOKEN', 10, 10)


def test_admin_subject_quota_enforcement(client, monkeypatch):
    from dataclasses import replace
    from app import subject_quota as sq
    from app.models import SubjectQuotaHit, SubjectQuotaLevel
    monkeypatch.setattr(sq, 'settings', replace(sq.settings, admin_subject_quota_enabled=True))
    with SessionLocal() as db:
        admin_account = AdminAccount(id='ADM-aq', username='aq-admin', password_hash='unused', nickname='管理员',
                                     role='ADMIN', enabled=True, level_code='aq-strict', session_epoch=0)
        db.add(admin_account)
        db.add(SubjectQuotaLevel(level_code='aq-strict', level_name='后台严格档', subject_type='ADMIN_USER',
                                 window_seconds=60, token_limit=0, request_limit=1, exceed_action='BLOCK',
                                 enabled=True, created_at_ms=1, updated_at_ms=1))
        db.commit()
        auth = {'Authorization': 'Bearer ' + admin_security.issue_admin_token(admin_account)}
    sq.reset_runtime()
    path = '/api/workspace/project/chat/stream'
    assert client.post(path, headers=auth).status_code == 404
    denied = client.post(path, headers=auth)
    assert denied.status_code == 429 and denied.headers['Retry-After'] == '60'
    body = denied.json()
    assert body['code'] == 40043 and body['data'] is None
    assert body['message'] == '提问太频繁了：最近 1 分钟内已达 1 次上限，请稍后再试。'
    with SessionLocal() as db:
        hit = db.query(SubjectQuotaHit).filter(SubjectQuotaHit.subject_type == 'ADMIN_USER').one()
        assert (hit.subject_id, hit.level_code, hit.limit_kind, hit.used, hit.limit_value, hit.resource) == \
            ('ADM-aq', 'aq-strict', 'REQUEST', 1, 1, path)
    assert client.get('/api/subject-quota/levels', headers=auth).status_code == 200


def test_login_carousel_images_public_and_admin(client):
    from app.models import AdminAccount, LoginCarouselImage

    def png_bytes(width: int, height: int) -> bytes:
        return (b'\x89PNG\r\n\x1a\n' + b'\x00\x00\x00\rIHDR'
                + width.to_bytes(4, 'big') + height.to_bytes(4, 'big') + b'\x08\x02\x00\x00\x00')

    with SessionLocal() as db:
        admin_account = AdminAccount(id='ADM-li', username='li-admin', password_hash='unused',
                                     nickname='图片管理员', role='ADMIN', enabled=True, session_epoch=0)
        agent_account = AdminAccount(id='AGT-li', username='li-agent', password_hash='unused',
                                     nickname='图片坐席', role='AGENT', enabled=True, session_epoch=0)
        db.add_all([admin_account, agent_account])
        db.commit()
        auth = {'Authorization': 'Bearer ' + admin_security.issue_admin_token(admin_account)}
        agent_auth = {'Authorization': 'Bearer ' + admin_security.issue_admin_token(agent_account)}

    assert client.get('/api/login-images/list').json()['data'] == []
    assert client.get('/api/system/login-image').status_code == 401
    assert client.get('/api/system/login-image', headers=agent_auth).status_code == 403

    first = client.post('/api/system/login-image', headers=auth, files={
        'file': ('banner-one.png', png_bytes(1280, 720), 'image/png')})
    assert first.status_code == 200
    first_data = first.json()['data']
    assert first_data['imageName'] == 'banner-one.png' and first_data['sortOrder'] == 1
    assert first_data['enabled'] is True
    assert first_data['imageUrl'].startswith('/api/login-images/') and first_data['imageUrl'].endswith('.png')
    key = first_data['imageUrl'][len('/api/login-images/'):]
    assert (TEST_LOGIN_IMAGE_DIR / key).read_bytes() == png_bytes(1280, 720)
    assert len(first_data['createTime']) == 19 and len(first_data['updateTime']) == 19

    second = client.post('/api/system/login-image', headers=auth, files={
        'file': ('banner-two.png', png_bytes(1920, 1080), 'image/png')})
    assert second.status_code == 200
    second_data = second.json()['data']
    assert second_data['sortOrder'] == 2
    assert client.get('/api/login-images/list').json()['data'] == [first_data['imageUrl'], second_data['imageUrl']]
    served = client.get(first_data['imageUrl'])
    assert served.status_code == 200 and served.content == png_bytes(1280, 720)
    assert served.headers['content-type'].startswith('image/png')
    assert 'max-age=604800' in served.headers['cache-control']

    assert client.post('/api/system/login-image', headers=agent_auth, files={
        'file': ('x.png', png_bytes(1280, 720), 'image/png')}).status_code == 403
    assert client.post('/api/system/login-image', headers=auth, files={
        'file': ('empty.png', b'', 'image/png')}).status_code == 400
    assert client.post('/api/system/login-image', headers=auth, files={
        'file': ('noext', png_bytes(1280, 720), 'image/png')}).status_code == 400
    assert client.post('/api/system/login-image', headers=auth, files={
        'file': ('banner.gif', png_bytes(1280, 720), 'image/gif')}).status_code == 400
    big = client.post('/api/system/login-image', headers=auth, files={
        'file': ('big.png', png_bytes(1280, 720) + b'0' * (5 * 1024 * 1024), 'image/png')})
    assert big.status_code == 400 and big.json()['message'] == '图片大小超过 5MB 限制'
    low = client.post('/api/system/login-image', headers=auth, files={
        'file': ('low.png', png_bytes(640, 480), 'image/png')})
    assert low.status_code == 400
    assert '图片分辨率过低（640×480）' in low.json()['message']
    broken = client.post('/api/system/login-image', headers=auth, files={
        'file': ('broken.jpg', b'\xff\xd8\xff', 'image/jpeg')})
    assert broken.status_code == 400 and broken.json()['message'] == '图片读取失败'
    webp = client.post('/api/system/login-image', headers=auth, files={
        'file': ('banner.webp', b'RIFFxxxxWEBP', 'image/webp')})
    assert webp.status_code == 200
    webp_data = webp.json()['data']
    assert webp_data['sortOrder'] == 3

    assert client.put('/api/system/login-image/reorder', json={'ids': [second_data['id']]},
                      headers=auth).status_code == 400
    assert client.put('/api/system/login-image/reorder',
                      json={'ids': [second_data['id'], first_data['id'], webp_data['id']]},
                      headers=agent_auth).status_code == 403
    assert client.put('/api/system/login-image/reorder',
                      json={'ids': [second_data['id'], first_data['id'], webp_data['id']]},
                      headers=auth).status_code == 200
    reordered = client.get('/api/system/login-image', headers=auth).json()['data']
    assert [item['imageName'] for item in reordered] == ['banner-two.png', 'banner-one.png', 'banner.webp']
    assert [item['sortOrder'] for item in reordered] == [1, 2, 3]

    assert client.put(f"/api/system/login-image/{first_data['id']}/enabled", json={'enabled': False},
                      headers=auth).status_code == 200
    assert client.get('/api/login-images/list').json()['data'] == [second_data['imageUrl'], webp_data['imageUrl']]
    assert client.put('/api/system/login-image/999999/enabled', json={'enabled': False},
                      headers=auth).status_code == 404

    assert client.delete(f"/api/system/login-image/{first_data['id']}", headers=agent_auth).status_code == 403
    assert client.delete(f"/api/system/login-image/{first_data['id']}", headers=auth).status_code == 200
    assert not (TEST_LOGIN_IMAGE_DIR / key).exists()
    assert client.get(first_data['imageUrl']).status_code == 404
    assert client.delete(f"/api/system/login-image/{first_data['id']}", headers=auth).status_code == 404

    with SessionLocal() as db:
        for index in range(9):
            db.add(LoginCarouselImage(image_name=f'extra-{index}.png',
                                      image_url=f'/api/login-images/202601/login-image-00000000-0000-0000-0000-{index:012d}.png',
                                      sort_order=10 + index, enabled=True,
                                      created_at_ms=1, updated_at_ms=1))
        db.commit()
    full = client.post('/api/system/login-image', headers=auth, files={
        'file': ('overflow.png', png_bytes(1280, 720), 'image/png')})
    assert full.status_code == 400
    assert full.json()['message'] == '轮播图数量已达上限 10 张，请先删除旧图'

    menu = client.get('/api/menu/routes', headers=auth).json()['data']
    login_menu = [child for group in menu for child in group['children']
                  if child['path'] == '/system/login-image']
    assert len(login_menu) == 1 and login_menu[0]['name'] == '登录页图片'


def test_system_tool_catalog_management(client):
    from app.models import AdminAccount, SystemTool

    with SessionLocal() as db:
        db.add_all([
            SystemTool(id=1, tool_code='httpclient', tool_name='HTTP请求工具', description='http请求工具',
                       enabled=True, remark='原始备注', created_at_ms=1_700_000_000_000,
                       updated_at_ms=1_700_000_000_000),
            SystemTool(id=2, tool_code='devtoolbox', tool_name='开发者工具箱', description='本地工具箱',
                       enabled=True, remark='', created_at_ms=1_700_000_001_000,
                       updated_at_ms=1_700_000_001_000),
        ])
        admin_account = AdminAccount(id='ADM-st', username='st-admin', password_hash='unused',
                                     nickname='工具管理员', role='ADMIN', enabled=True, session_epoch=0)
        agent_account = AdminAccount(id='AGT-st', username='st-agent', password_hash='unused',
                                     nickname='工具坐席', role='AGENT', enabled=True, session_epoch=0)
        db.add_all([admin_account, agent_account])
        db.commit()
        auth = {'Authorization': 'Bearer ' + admin_security.issue_admin_token(admin_account)}
        agent_auth = {'Authorization': 'Bearer ' + admin_security.issue_admin_token(agent_account)}

    assert client.get('/api/system-tool').status_code == 401
    assert client.get('/api/system-tool', headers=agent_auth).status_code == 403
    listed = client.get('/api/system-tool', headers=auth).json()['data']
    assert listed['total'] == 2
    assert [item['toolCode'] for item in listed['list']] == ['httpclient', 'devtoolbox']
    first = listed['list'][0]
    assert first['enabled'] == 1 and first['description'] == 'http请求工具'
    assert len(first['createTime']) == 19 and len(first['updateTime']) == 19

    searched = client.get('/api/system-tool', params={'keyword': '开发者'}, headers=auth).json()['data']
    assert searched['total'] == 1 and searched['list'][0]['toolCode'] == 'devtoolbox'
    disabled = client.get('/api/system-tool', params={'status': 0}, headers=auth).json()['data']
    assert disabled['total'] == 0

    detail = client.get('/api/system-tool/1', headers=auth)
    assert detail.status_code == 200 and detail.json()['data']['toolName'] == 'HTTP请求工具'
    missing = client.get('/api/system-tool/999', headers=auth)
    assert missing.status_code == 404 and missing.json()['message'] == '系统工具不存在: 999'

    assert client.put('/api/system-tool/1', json={'toolName': '改名', 'enabled': 0}, headers=agent_auth).status_code == 403
    blank = client.put('/api/system-tool/1', json={'toolName': '   ', 'enabled': 1}, headers=auth)
    assert blank.status_code == 400 and blank.json()['message'] == 'toolName 不能为空'
    assert client.put('/api/system-tool/1', json={'toolName': '改名', 'toolCode': 'hack'}, headers=auth).status_code == 422
    assert client.put('/api/system-tool/1', json={'toolName': 'x' * 129}, headers=auth).status_code == 400
    assert client.put('/api/system-tool/999', json={'toolName': '改名'}, headers=auth).status_code == 404

    updated = client.put('/api/system-tool/1', json={
        'toolName': ' HTTP 工具 ', 'description': ' 新描述 ', 'enabled': 0, 'remark': ' 新备注 '}, headers=auth)
    assert updated.status_code == 200 and updated.json()['data'] is None
    refreshed = client.get('/api/system-tool/1', headers=auth).json()['data']
    assert refreshed['toolName'] == 'HTTP 工具' and refreshed['description'] == '新描述'
    assert refreshed['remark'] == '新备注' and refreshed['enabled'] == 0
    assert client.get('/api/system-tool', params={'status': 0}, headers=auth).json()['data']['total'] == 1
    assert client.get('/api/system-tool', params={'status': 1}, headers=auth).json()['data']['total'] == 1

    default_enabled = client.put('/api/system-tool/2', json={'toolName': '开发者工具箱'}, headers=auth)
    assert default_enabled.status_code == 200
    assert client.get('/api/system-tool/2', headers=auth).json()['data']['enabled'] == 1

    menu = client.get('/api/menu/routes', headers=auth).json()['data']
    tool_menu = [child for group in menu for child in group['children']
                 if child['path'] == '/aiconfig/system-tool']
    assert len(tool_menu) == 1 and tool_menu[0]['name'] == '系统工具'
    agent_menu = client.get('/api/menu/routes', headers=agent_auth).json()['data']
    assert all(child['path'] != '/aiconfig/system-tool'
               for group in agent_menu for child in group['children'])


def test_skill_management_versions_upload_and_export(client):
    import base64
    import io
    import zipfile

    with SessionLocal() as db:
        admin_account = AdminAccount(id='ADM-sk', username='sk-admin', password_hash='unused',
                                     nickname='技能管理员', role='ADMIN', enabled=True, session_epoch=0)
        agent_account = AdminAccount(id='AGT-sk', username='sk-agent', password_hash='unused',
                                     nickname='技能坐席', role='AGENT', enabled=True, session_epoch=0)
        db.add_all([admin_account, agent_account])
        db.commit()
        auth = {'Authorization': 'Bearer ' + admin_security.issue_admin_token(admin_account)}
        agent_auth = {'Authorization': 'Bearer ' + admin_security.issue_admin_token(agent_account)}

    assert client.get('/api/aiconfig/skill').status_code == 401
    assert client.get('/api/aiconfig/skill', headers=agent_auth).status_code == 403
    assert client.post('/api/aiconfig/skill/parse-upload', headers=agent_auth, files={
        'file': ('guide.md', b'# guide', 'text/markdown')}).status_code == 403

    parsed_md = client.post('/api/aiconfig/skill/parse-upload', headers=auth, files={
        'file': ('guide.md', '# Guide\n内容'.encode('utf-8'), 'text/markdown')})
    assert parsed_md.status_code == 200
    assert parsed_md.json()['data'] == {'content': '# Guide\n内容', 'files': []}
    assert client.post('/api/aiconfig/skill/parse-upload', headers=auth, files={
        'file': ('empty.md', b'', 'text/markdown')}).status_code == 400
    assert client.post('/api/aiconfig/skill/parse-upload', headers=auth, files={
        'file': ('guide.txt', b'text', 'text/plain')}).status_code == 400
    assert client.post('/api/aiconfig/skill/parse-upload', headers=auth, files={
        'file': ('big.md', b'x' * (5 * 1024 * 1024 + 1), 'text/markdown')}).status_code == 400

    def make_zip(entries: dict[str, bytes]) -> bytes:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as archive:
            for name, content in entries.items():
                archive.writestr(name, content)
        return buffer.getvalue()

    skill_md = '---\nname: 客服技能\n---\n请按步骤处理'.encode('utf-8')
    zip_bytes = make_zip({
        'pack/SKILL.md': skill_md,
        'pack/references/faq.md': b'reference',
        'pack/scripts/run.sh': b'echo hi',
        '__MACOSX/pack/._SKILL.md': b'junk',
        'pack/.DS_Store': b'junk',
        'outside/ignored.txt': b'ignored',
    })
    parsed_zip = client.post('/api/aiconfig/skill/parse-upload', headers=auth, files={
        'file': ('pack.zip', zip_bytes, 'application/zip')})
    assert parsed_zip.status_code == 200
    parsed_data = parsed_zip.json()['data']
    assert parsed_data['content'] == '---\nname: 客服技能\n---\n请按步骤处理'
    assert [item['filePath'] for item in parsed_data['files']] == ['references/faq.md', 'scripts/run.sh']
    assert base64.b64decode(parsed_data['files'][0]['contentBase64']) == b'reference'
    assert client.post('/api/aiconfig/skill/parse-upload', headers=auth, files={
        'file': ('no-skill.zip', make_zip({'a.txt': b'x'}), 'application/zip')}).status_code == 400
    bad_zip = client.post('/api/aiconfig/skill/parse-upload', headers=auth, files={
        'file': ('bad.zip', make_zip({'pack/SKILL.md': b'x', 'pack/../evil.txt': b'x'}), 'application/zip')})
    assert bad_zip.status_code == 400 and '附属文件路径非法' in bad_zip.json()['message']

    skill_code = '客服技能'
    create_body = {'skillName': '客服技能', 'skillCode': skill_code, 'content': parsed_data['content'],
                   'description': '处理指南', 'status': 1, 'storageTargets': ['local'],
                   'files': parsed_data['files']}
    created = client.post('/api/aiconfig/skill', json=create_body, headers=auth)
    assert created.status_code == 200 and created.json()['data'] is None
    assert client.post('/api/aiconfig/skill', json=create_body, headers=auth).status_code == 409
    assert client.post('/api/aiconfig/skill', json={**create_body, 'skillCode': 'other',
                      'storageTargets': ['nacos']}, headers=auth).status_code == 400
    assert client.post('/api/aiconfig/skill', json={**create_body, 'skillCode': 'other2',
                      'storageTargets': ['minio']}, headers=auth).status_code == 400
    assert client.post('/api/aiconfig/skill', json={**create_body, 'skillCode': 'other3',
                      'skillName': '  '}, headers=auth).status_code == 400
    duplicate_files = client.post('/api/aiconfig/skill', json={
        **create_body, 'skillCode': 'dup-files',
        'files': [parsed_data['files'][0], parsed_data['files'][0]]}, headers=auth)
    assert duplicate_files.status_code == 400 and '附属文件路径重复' in duplicate_files.json()['message']
    assert client.post('/api/aiconfig/skill', json={
        **create_body, 'skillCode': 'bad-base64',
        'files': [{'filePath': 'a.txt', 'fileSize': 1, 'contentBase64': '***'}]}, headers=auth).status_code == 400
    assert client.post('/api/aiconfig/skill', json={
        **create_body, 'skillCode': 'bad-path',
        'files': [{'filePath': '../a.txt', 'fileSize': 1, 'contentBase64': 'eA=='}]}, headers=auth).status_code == 400

    listed = client.get('/api/aiconfig/skill', headers=auth).json()['data']
    assert listed['total'] == 1
    first = listed['list'][0]
    assert first['skillName'] == '客服技能' and first['skillCode'] == skill_code
    assert first['status'] == 1 and first['latestVersionNo'] == 1 and first['currentVersionId']
    assert len(first['contentHash']) == 64 and first['storageTargets'] == ['local']
    assert first['files'] == [{'filePath': 'references/faq.md', 'fileSize': 9},
                              {'filePath': 'scripts/run.sh', 'fileSize': 7}]
    assert first['createTime'] and len(first['createTime']) == 19
    assert (TEST_SKILL_STORAGE_DIR / skill_code / 'SKILL.md').read_bytes() == skill_md
    assert (TEST_SKILL_STORAGE_DIR / skill_code / 'references' / 'faq.md').read_bytes() == b'reference'

    detail = client.get(f"/api/aiconfig/skill/{first['id']}", headers=auth)
    assert detail.status_code == 200 and detail.json()['data']['content'] == parsed_data['content']
    missing = client.get('/api/aiconfig/skill/99999', headers=auth)
    assert missing.status_code == 404 and missing.json()['message'] == 'Skill 不存在: 99999'
    versions = client.get(f"/api/aiconfig/skill/{first['id']}/versions", headers=auth).json()['data']
    assert len(versions) == 1 and versions[0]['versionNo'] == 1
    assert versions[0]['changeNote'] == '创建 Skill' and versions[0]['contentHash'] == first['contentHash']

    download = client.get(f"/api/aiconfig/skill/{first['id']}/download", headers=auth)
    assert download.status_code == 200
    assert download.headers['content-type'].startswith('application/octet-stream')
    assert "filename*=UTF-8''" in download.headers['content-disposition']
    with zipfile.ZipFile(io.BytesIO(download.content)) as exported:
        assert exported.read(f'{skill_code}/SKILL.md') == skill_md
        assert exported.read(f'{skill_code}/references/faq.md') == b'reference'
        assert exported.read(f'{skill_code}/scripts/run.sh') == b'echo hi'
    assert client.get(f"/api/aiconfig/skill/{first['id']}/download", headers=agent_auth).status_code == 403

    updated = client.put(f"/api/aiconfig/skill/{first['id']}", json={
        'skillName': '客服技能', 'skillCode': skill_code, 'content': '# 新内容',
        'description': '更新描述', 'status': 0, 'storageTargets': ['local'], 'files': None}, headers=auth)
    assert updated.status_code == 200
    after_update = client.get(f"/api/aiconfig/skill/{first['id']}", headers=auth).json()['data']
    assert after_update['status'] == 0 and after_update['latestVersionNo'] == 2
    assert len(after_update['files']) == 2 and after_update['contentHash'] != first['contentHash']
    assert (TEST_SKILL_STORAGE_DIR / skill_code / 'SKILL.md').read_bytes() == '# 新内容'.encode('utf-8')
    assert (TEST_SKILL_STORAGE_DIR / skill_code / 'references' / 'faq.md').read_bytes() == b'reference'
    versions = client.get(f"/api/aiconfig/skill/{first['id']}/versions", headers=auth).json()['data']
    assert [item['versionNo'] for item in versions] == [2, 1]
    assert [item['changeNote'] for item in versions] == ['编辑 Skill', '创建 Skill']
    assert client.get('/api/aiconfig/skill', params={'status': 0}, headers=auth).json()['data']['total'] == 1
    assert client.get('/api/aiconfig/skill', params={'keyword': '客服'}, headers=auth).json()['data']['total'] == 1

    cleared = client.put(f"/api/aiconfig/skill/{first['id']}", json={
        'skillName': '客服技能', 'skillCode': skill_code, 'content': '# 新内容',
        'description': '更新描述', 'status': 0, 'storageTargets': ['local'], 'files': []}, headers=auth)
    assert cleared.status_code == 200
    after_clear = client.get(f"/api/aiconfig/skill/{first['id']}", headers=auth).json()['data']
    assert after_clear['files'] == [] and after_clear['latestVersionNo'] == 3
    assert not (TEST_SKILL_STORAGE_DIR / skill_code / 'references').exists()
    dup_update = client.put(f"/api/aiconfig/skill/{first['id']}", json={
        'skillName': 'x', 'skillCode': 'new-code', 'content': 'body', 'storageTargets': ['local']}, headers=auth)
    assert dup_update.status_code == 200
    assert not (TEST_SKILL_STORAGE_DIR / skill_code).exists()
    assert (TEST_SKILL_STORAGE_DIR / 'new-code' / 'SKILL.md').exists()

    menu = client.get('/api/menu/routes', headers=auth).json()['data']
    skill_menu = [child for group in menu for child in group['children']
                  if child['path'] == '/aiconfig/skill']
    assert len(skill_menu) == 1 and skill_menu[0]['name'] == 'Skill 管理'
    agent_menu = client.get('/api/menu/routes', headers=agent_auth).json()['data']
    assert all(child['path'] != '/aiconfig/skill' for group in agent_menu for child in group['children'])

    assert client.delete(f"/api/aiconfig/skill/{first['id']}", headers=agent_auth).status_code == 403
    assert client.delete(f"/api/aiconfig/skill/{first['id']}", headers=auth).status_code == 200
    assert not (TEST_SKILL_STORAGE_DIR / 'new-code').exists()
    assert client.get(f"/api/aiconfig/skill/{first['id']}", headers=auth).status_code == 404
    assert client.delete(f"/api/aiconfig/skill/{first['id']}", headers=auth).status_code == 404


def test_site_messages_and_single_tenant_view(client):
    from app.models import AdminAccount, SiteMessage

    with SessionLocal() as db:
        admin_account = AdminAccount(id='ADM-msg', username='msg-admin', password_hash='unused',
                                     nickname='消息管理员', role='ADMIN', enabled=True, session_epoch=0)
        other_account = AdminAccount(id='ADM-msg2', username='msg-other', password_hash='unused',
                                     nickname='其他管理员', role='ADMIN', enabled=True, session_epoch=0)
        agent_account = AdminAccount(id='AGT-msg', username='msg-agent', password_hash='unused',
                                     nickname='消息坐席', role='AGENT', enabled=True, session_epoch=0)
        db.add_all([admin_account, other_account, agent_account])
        db.add_all([
            SiteMessage(id=1, user_id='ADM-msg', title='未读一', content='正文一', biz_type='TASK',
                        biz_id='11', link='/tasks/11', read_flag=False, created_at_ms=300_000,
                        updated_at_ms=300_000),
            SiteMessage(id=2, user_id='ADM-msg', title='已读二', content='', biz_type='TASK',
                        biz_id=None, link=None, read_flag=True, read_time_ms=450_000,
                        created_at_ms=400_000, updated_at_ms=450_000),
            SiteMessage(id=3, user_id='ADM-msg', title='未读三', content=None, biz_type='ALERT',
                        biz_id='33', link=None, read_flag=False, created_at_ms=200_000,
                        updated_at_ms=200_000),
            SiteMessage(id=4, user_id='ADM-msg2', title='他人未读', content='别人的', biz_type='ALERT',
                        biz_id=None, link=None, read_flag=False, created_at_ms=500_000,
                        updated_at_ms=500_000),
        ])
        db.commit()
        auth = {'Authorization': 'Bearer ' + admin_security.issue_admin_token(admin_account)}
        other_auth = {'Authorization': 'Bearer ' + admin_security.issue_admin_token(other_account)}
        agent_auth = {'Authorization': 'Bearer ' + admin_security.issue_admin_token(agent_account)}

    assert client.get('/api/message/unread-count').status_code == 401
    assert client.get('/api/message/page').status_code == 401
    assert client.post('/api/message/1/read').status_code == 401
    assert client.get('/api/tenant/current-view').status_code == 401

    view = client.get('/api/tenant/current-view', headers=auth).json()['data']
    assert view == {'userTenantId': 'default', 'effectiveTenantId': 'default',
                    'crossTenantAuthority': False}
    assert client.get('/api/tenant/current-view', headers=agent_auth).json()['data'] == view

    count = client.get('/api/message/unread-count', headers=auth)
    assert count.status_code == 200 and count.json()['data'] == 2
    assert client.get('/api/message/unread-count', headers=other_auth).json()['data'] == 1

    page = client.get('/api/message/page', headers=auth).json()['data']
    assert page['pageNum'] == 1 and page['pageSize'] == 10 and page['total'] == 3
    assert [item['id'] for item in page['list']] == [1, 3, 2]
    first = page['list'][0]
    assert first == {'id': 1, 'title': '未读一', 'content': '正文一', 'bizType': 'TASK',
                     'bizId': '11', 'link': '/tasks/11', 'readFlag': 0, 'createTime': first['createTime']}
    assert len(first['createTime']) == 19
    assert page['list'][1]['content'] == '' and page['list'][2]['readFlag'] == 1
    unread_page = client.get('/api/message/page', params={'readFlag': 0}, headers=auth).json()['data']
    assert unread_page['total'] == 2 and [item['id'] for item in unread_page['list']] == [1, 3]
    read_page = client.get('/api/message/page', params={'readFlag': 1}, headers=auth).json()['data']
    assert read_page['total'] == 1 and read_page['list'][0]['id'] == 2
    second_page = client.get('/api/message/page', params={'page': 2, 'size': 1}, headers=auth).json()['data']
    assert second_page['total'] == 3 and [item['id'] for item in second_page['list']] == [3]
    assert client.get('/api/message/page', params={'page': 1, 'size': 101}, headers=auth).status_code == 422

    forbidden = client.post('/api/message/4/read', headers=auth)
    assert forbidden.status_code == 403 and forbidden.json()['message'] == '无权操作他人消息'
    missing = client.post('/api/message/999/read', headers=auth)
    assert missing.status_code == 404 and missing.json()['message'] == '消息不存在: 999'
    assert client.post('/api/message/1/read', headers=auth).status_code == 200
    assert client.get('/api/message/unread-count', headers=auth).json()['data'] == 1
    assert client.post('/api/message/1/read', headers=auth).status_code == 200
    assert client.get('/api/message/unread-count', headers=auth).json()['data'] == 1
    with SessionLocal() as db:
        marked = db.get(SiteMessage, 1)
        assert marked.read_flag is True and marked.read_time_ms is not None

    assert client.post('/api/message/read-all', headers=auth).status_code == 200
    assert client.get('/api/message/unread-count', headers=auth).json()['data'] == 0
    assert client.get('/api/message/unread-count', headers=other_auth).json()['data'] == 1
    remaining = client.get('/api/message/page', params={'readFlag': 0}, headers=auth).json()['data']
    assert remaining['total'] == 0
    assert client.post('/api/message/read-all', headers=agent_auth).status_code == 200


def test_dict_management_and_options(client):
    from app.models import AdminAccount

    with SessionLocal() as db:
        admin_account = AdminAccount(id='ADM-dict', username='dict-admin', password_hash='unused',
                                     nickname='字典管理员', role='ADMIN', enabled=True, session_epoch=0)
        agent_account = AdminAccount(id='AGT-dict', username='dict-agent', password_hash='unused',
                                     nickname='字典坐席', role='AGENT', enabled=True, session_epoch=0)
        db.add_all([admin_account, agent_account])
        db.commit()
        auth = {'Authorization': 'Bearer ' + admin_security.issue_admin_token(admin_account)}
        agent_auth = {'Authorization': 'Bearer ' + admin_security.issue_admin_token(agent_account)}

    assert client.get('/api/dict/types').status_code == 401
    assert client.get('/api/dict/options/order_status').status_code == 401
    assert client.get('/api/dict/types', headers=agent_auth).status_code == 403
    assert client.get('/api/dict/types', headers=auth).json()['data'] == []

    invalid_code = client.post('/api/dict/types', json={'dictType': 'OrderStatus', 'typeName': '订单状态'},
                               headers=auth)
    assert invalid_code.status_code == 400
    assert invalid_code.json()['message'] == '类型编码须为小写字母开头的小写字母/数字/下划线，2-64 位'
    assert client.post('/api/dict/types', json={'dictType': 'x', 'typeName': 'x'}, headers=auth).status_code == 400
    assert client.post('/api/dict/types', json={'dictType': 'order_status', 'typeName': '  '},
                       headers=auth).json()['message'] == '类型名称不能为空'
    assert client.post('/api/dict/types', json={'dictType': 'order_status', 'typeName': 'x' * 65},
                       headers=auth).status_code == 400
    assert client.post('/api/dict/types', json={'dictType': 'order_status', 'typeName': '订单状态',
                                                'remark': 'x' * 256}, headers=auth).status_code == 400
    assert client.post('/api/dict/types', json={'dictType': 'order_status', 'typeName': '订单状态',
                                                'extra': 1}, headers=auth).status_code == 422

    created = client.post('/api/dict/types', json={'dictType': 'order_status', 'typeName': '订单状态',
                                                   'remark': '订单下拉'}, headers=auth)
    assert created.status_code == 200 and created.json()['data'] is None
    assert client.post('/api/dict/types', json={'dictType': 'order_status', 'typeName': '重复'},
                       headers=auth).status_code == 409
    assert client.post('/api/dict/types', json={'dictType': 'refund_reason', 'typeName': '退款原因',
                                                'enabled': False}, headers=auth).status_code == 200

    types = client.get('/api/dict/types', headers=auth).json()['data']
    assert [row['dictType'] for row in types] == ['order_status', 'refund_reason']
    assert types[0]['id'] > 0 and types[0]['enabled'] is True and types[0]['itemCount'] == 0
    assert types[0]['remark'] == '订单下拉' and types[0]['createdAtMs'] > 0 and types[0]['updatedAtMs'] > 0
    assert types[1]['enabled'] is False
    type_id = types[0]['id']
    other_type_id = types[1]['id']

    missing_type = client.put('/api/dict/types/9999', json={'dictType': 'order_status', 'typeName': 'x'},
                              headers=auth)
    assert missing_type.status_code == 404 and missing_type.json()['message'] == '字典类型不存在: 9999'
    rename_code = client.put(f'/api/dict/types/{type_id}', json={'dictType': 'new_code', 'typeName': 'x'},
                             headers=auth)
    assert rename_code.status_code == 400
    assert rename_code.json()['message'] == '字典类型编码不允许变更: order_status'
    assert client.put(f'/api/dict/types/{type_id}', json={
        'dictType': 'order_status', 'typeName': '订单状态2', 'remark': '', 'enabled': False},
        headers=auth).status_code == 200
    after_type_update = client.get('/api/dict/types', headers=auth).json()['data'][0]
    assert after_type_update['typeName'] == '订单状态2' and after_type_update['remark'] is None
    assert after_type_update['enabled'] is False
    assert client.put(f'/api/dict/types/{type_id}', json={'dictType': 'order_status', 'typeName': '订单状态2'},
                      headers=auth).status_code == 200
    still_disabled = client.get('/api/dict/types', headers=auth).json()['data'][0]
    assert still_disabled['enabled'] is False
    assert client.put(f'/api/dict/types/{type_id}', json={
        'dictType': 'order_status', 'typeName': '订单状态2', 'enabled': True}, headers=auth).status_code == 200
    assert client.put(f'/api/dict/types/{type_id}', json={'dictType': 'order_status', 'typeName': '订单状态2'},
                      headers=agent_auth).status_code == 403

    assert client.get('/api/dict/items', headers=auth).status_code == 400
    assert client.post('/api/dict/items', params={'dictType': 'unknown_type'}, json={
        'itemKey': 'PAID', 'itemLabel': '已支付'}, headers=auth).status_code == 404
    assert client.post('/api/dict/items', params={'dictType': ''}, json={
        'itemKey': 'PAID', 'itemLabel': '已支付'}, headers=auth).json()['message'] == '缺少字典类型编码'
    assert client.post('/api/dict/items', params={'dictType': 'order_status'}, json={
        'itemKey': '', 'itemLabel': '已支付'}, headers=auth).json()['message'] == '字典项键不能为空'
    assert client.post('/api/dict/items', params={'dictType': 'order_status'}, json={
        'itemKey': 'PAID', 'itemLabel': '  '}, headers=auth).json()['message'] == '字典项标签不能为空'
    assert client.post('/api/dict/items', params={'dictType': 'order_status'}, json={
        'itemKey': 'x' * 129, 'itemLabel': '已支付'}, headers=auth).status_code == 400
    assert client.post('/api/dict/items', params={'dictType': 'order_status'}, json={
        'itemKey': 'PAID', 'itemLabel': '已支付', 'remark': 'x' * 256}, headers=auth).status_code == 400

    assert client.post('/api/dict/items', params={'dictType': 'order_status'}, json={
        'itemKey': 'PAID', 'itemLabel': '已支付', 'sort': 10}, headers=auth).status_code == 200
    assert client.post('/api/dict/items', params={'dictType': 'order_status'}, json={
        'itemKey': 'CREATED', 'itemLabel': '待支付', 'sort': 5}, headers=auth).status_code == 200
    assert client.post('/api/dict/items', params={'dictType': 'order_status'}, json={
        'itemKey': 'CANCELLED', 'itemLabel': '已取消', 'sort': 20, 'enabled': False}, headers=auth).status_code == 200
    duplicate_item = client.post('/api/dict/items', params={'dictType': 'order_status'}, json={
        'itemKey': 'PAID', 'itemLabel': '重复'}, headers=auth)
    assert duplicate_item.status_code == 409 and duplicate_item.json()['message'] == '字典项已存在: PAID'
    assert client.post('/api/dict/items', params={'dictType': 'refund_reason'}, json={
        'itemKey': 'BROKEN', 'itemLabel': '破损'}, headers=auth).status_code == 200
    assert client.post('/api/dict/items', params={'dictType': 'refund_reason'}, json={
        'itemKey': 'BROKEN', 'itemLabel': '重复'}, headers=auth).status_code == 409

    items = client.get('/api/dict/items', params={'dictType': 'order_status'}, headers=auth).json()['data']
    assert [row['itemKey'] for row in items] == ['CREATED', 'PAID', 'CANCELLED']
    assert [row['sort'] for row in items] == [5, 10, 20] and items[0]['enabled'] is True
    assert items[2]['enabled'] is False and items[0]['dictType'] == 'order_status'
    assert client.get('/api/dict/items', params={'dictType': 'no_such'}, headers=auth).json()['data'] == []
    type_with_items = client.get('/api/dict/types', headers=auth).json()['data']
    assert type_with_items[0]['itemCount'] == 3 and type_with_items[1]['itemCount'] == 1

    options = client.get('/api/dict/options/order_status', headers=agent_auth).json()['data']
    assert options == [{'value': 'CREATED', 'label': '待支付'}, {'value': 'PAID', 'label': '已支付'}]
    assert client.get('/api/dict/options/refund_reason', headers=agent_auth).json()['data'] == []
    assert client.get('/api/dict/options/no_such', headers=agent_auth).json()['data'] == []

    paid_id = items[1]['id']
    created_id = items[0]['id']
    assert client.put('/api/dict/items/9999', json={'itemKey': 'X', 'itemLabel': 'X'},
                      headers=auth).status_code == 404
    conflict = client.put(f'/api/dict/items/{paid_id}', json={'itemKey': 'CREATED', 'itemLabel': '重复'},
                          headers=auth)
    assert conflict.status_code == 409 and conflict.json()['message'] == '字典项已存在: CREATED'
    assert client.put(f'/api/dict/items/{paid_id}', json={
        'itemKey': 'PAID', 'itemLabel': '已付款', 'sort': 1, 'enabled': False, 'remark': '关闭支付'},
        headers=auth).status_code == 200
    updated = client.get('/api/dict/items', params={'dictType': 'order_status'}, headers=auth).json()['data']
    assert [row['itemKey'] for row in updated] == ['PAID', 'CREATED', 'CANCELLED']
    assert updated[0]['itemLabel'] == '已付款' and updated[0]['sort'] == 1
    assert updated[0]['enabled'] is False and updated[0]['remark'] == '关闭支付'
    assert client.put(f'/api/dict/items/{paid_id}', json={
        'itemKey': 'PAID', 'itemLabel': '已付款'}, headers=auth).status_code == 200
    kept = [row for row in client.get('/api/dict/items', params={'dictType': 'order_status'},
                                      headers=auth).json()['data'] if row['id'] == paid_id][0]
    assert kept['sort'] == 1 and kept['enabled'] is False

    assert client.delete(f'/api/dict/types/{other_type_id}', headers=auth).status_code == 409
    assert client.delete('/api/dict/types/9999', headers=auth).status_code == 404
    assert client.delete(f'/api/dict/items/{created_id}', headers=agent_auth).status_code == 403
    assert client.delete('/api/dict/items/9999', headers=auth).status_code == 404
    for row in client.get('/api/dict/items', params={'dictType': 'refund_reason'}, headers=auth).json()['data']:
        assert client.delete(f"/api/dict/items/{row['id']}", headers=auth).status_code == 200
    assert client.delete(f'/api/dict/types/{other_type_id}', headers=auth).status_code == 200
    assert client.delete(f'/api/dict/items/{created_id}', headers=auth).status_code == 200

    menu = client.get('/api/menu/routes', headers=auth).json()['data']
    dict_menu = [child for group in menu for child in group['children']
                 if child['path'] == '/system/dict']
    assert len(dict_menu) == 1 and dict_menu[0]['name'] == '字典管理'
    agent_menu = client.get('/api/menu/routes', headers=agent_auth).json()['data']
    assert all(child['path'] != '/system/dict' for group in agent_menu for child in group['children'])
