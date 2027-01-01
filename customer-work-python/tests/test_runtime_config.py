"""Real management API -> persisted config -> Deep Agent call, without paid provider traffic."""
import asyncio
import threading
from dataclasses import replace
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException
from sqlalchemy import select

from test_customer_flow import client, ORIGINAL_AGENT_ANSWER, signup
from app import admin_runtime, admin_security, agent, model_credentials, model_endpoints, runtime_config
from app.config import settings
from app.db import SessionLocal
from app.models import AdminAccount, ModelDeployment, RuntimeConfigEvent, RuntimeSelection
from app.security import passwords


@pytest.fixture
def management(client, monkeypatch, tmp_path):
    configured = replace(settings, model='env-model', model_base_url='https://api.example.test/v1',
        model_api_key='synthetic-env-secret', model_config_encryption_key='',
        model_config_key_file=str(tmp_path / 'secrets' / 'model.key'), model_allow_private_network=False)
    for module in (admin_runtime, model_credentials, model_endpoints, agent):
        monkeypatch.setattr(module, 'settings', configured)
    with SessionLocal() as db:
        for identity, role in (('manager', 'ADMIN'), ('operator', 'AGENT')):
            row = AdminAccount(id=identity, username=identity, nickname=identity,
                password_hash=passwords.hash('synthetic-password'), role=role, enabled=True, session_epoch=0)
            db.add(row)
        db.commit()
        manager = {'Authorization': admin_security.issue_admin_token(db.get(AdminAccount, 'manager'))}
        operator = {'Authorization': admin_security.issue_admin_token(db.get(AdminAccount, 'operator'))}
    return client, manager, operator, configured


def model_input(**changes):
    return dict(modelName='自有兼容接口', deploymentCode='primary', model='test-chat',
        baseUrl='https://api.example.test/v1', apiKey='synthetic-stored-secret', status=1, **changes)


def create_model(client, auth, **changes):
    payload = model_input()
    payload.update(changes)
    response = client.post('/api/aiconfig/model', headers=auth, json=payload)
    assert response.status_code == 200, response.text
    return response.json()['data']


def create_agent(client, auth, model_id, **changes):
    payload = dict(agentName='演示客服', agentCode='customer-service', modelId=model_id,
        systemPrompt='请简洁回答，并说明资料来源。', status=1, temperature=0.3, topP=0.8, maxTokens=250, maxIters=24)
    payload.update(changes)
    response = client.post('/api/aiconfig/agent', headers=auth, json=payload)
    assert response.status_code == 200, response.text
    return response.json()['data'], payload


def test_model_crud_secret_storage_revision_permissions_and_probe(management, monkeypatch):
    client, auth, operator, env = management
    for endpoint in ('model', 'agent', 'model-options', 'runtime'):
        assert client.get('/api/aiconfig/' + endpoint).status_code == 401
        assert client.get('/api/aiconfig/' + endpoint, headers=operator).status_code == 403
    customer = signup(client, 'runtime-user')
    assert client.get('/api/aiconfig/model', headers={'Authorization': customer['token']}).status_code == 401
    row = create_model(client, auth)
    path = f"/api/aiconfig/model/{row['id']}"
    assert row['apiKeyMasked'] and 'synthetic-stored-secret' not in str(row)
    assert 'apiKey' not in row and 'credentialCiphertext' not in row
    with SessionLocal() as db:
        stored = db.get(ModelDeployment, row['id'])
        assert stored.credential_ciphertext != 'synthetic-stored-secret'
        assert model_credentials.decrypt(stored.credential_ciphertext) == 'synthetic-stored-secret'
        assert 'synthetic-stored-secret' not in repr(runtime_config.resolve(env, 'base'))
        assert len(list(db.scalars(select(RuntimeConfigEvent)))) == 1
    assert client.post('/api/aiconfig/model', headers=auth, json=model_input()).status_code == 409
    assert client.post('/api/aiconfig/model', headers=operator, json=model_input()).status_code == 403
    assert client.get('/api/aiconfig/model?keyword=%25', headers=auth).json()['data']['total'] == 0
    assert client.get('/api/aiconfig/model?pageSize=101', headers=auth).status_code == 422
    calls = []
    def fake_probe(url, model, secret):
        calls.append((url, model, secret))
        return True
    monkeypatch.setattr(admin_runtime, 'probe', fake_probe)
    tested = client.post(path + '/test-connectivity?revision=1', headers=auth)
    assert tested.status_code == 200 and tested.json()['data']['testStatus'] == 'PASS'
    assert calls == [('https://api.example.test/v1', 'test-chat', 'synthetic-stored-secret')]
    edited = model_input()
    edited.update(modelName='已修改', apiKey='', revision=1)
    result = client.put(path, headers=auth, json=edited)
    assert result.status_code == 200 and result.json()['data']['testStatus'] is None
    assert result.json()['data']['revision'] == 2
    with SessionLocal() as db:
        assert model_credentials.decrypt(db.get(ModelDeployment, row['id']).credential_ciphertext) == 'synthetic-stored-secret'
    assert client.put(path, headers=auth, json=edited).status_code == 409
    assert client.delete(path + '?revision=1', headers=auth).status_code == 409
    edited['revision'] = 2
    edited['apiKey'] = 'synthetic-new-secret'
    assert client.put(path, headers=auth, json=edited).status_code == 200
    def broken_probe(*_args):
        raise ValueError('Provider error with synthetic-new-secret')
    monkeypatch.setattr(admin_runtime, 'probe', broken_probe)
    failed = client.post(path + '/test-connectivity?revision=3', headers=auth)
    assert failed.status_code == 200 and failed.json()['data']['testStatus'] == 'FAIL'
    assert 'synthetic-new-secret' not in failed.text
    events = client.get(path + '/events', headers=auth)
    assert events.status_code == 200 and 'synthetic-new-secret' not in events.text
    assert client.delete(path + '?revision=3', headers=auth).status_code == 200
    assert client.get(path, headers=auth).status_code == 404
    assert client.get(path + '/events', headers=auth).json()['data'][0]['action'] == 'DELETE'


def test_env_import_default_agent_runtime_and_reference_protection(management, monkeypatch):
    client, auth, _, env = management
    fallback = runtime_config.resolve(env, '基础约束')
    assert fallback.model == 'env-model' and not fallback.managed
    imported = client.post('/api/aiconfig/model/import-env', headers=auth).json()['data']
    again = client.post('/api/aiconfig/model/import-env', headers=auth).json()['data']
    assert imported['id'] == again['id'] and imported['credentialSource'] == 'ENV'
    with SessionLocal() as db:
        assert db.get(ModelDeployment, imported['id']).credential_ciphertext is None
    row = create_model(client, auth)
    mid = row['id']
    model_path = f'/api/aiconfig/model/{mid}'
    assert client.post(model_path + '/default?revision=1', headers=auth).status_code == 200
    assert runtime_config.resolve(env, '基础约束').api_key == 'synthetic-stored-secret'
    disabled = model_input()
    disabled.update(status=0, revision=1, apiKey='')
    assert client.put(model_path, headers=auth, json=disabled).status_code == 409
    definition, agent_input = create_agent(client, auth, mid)
    aid = definition['id']
    agent_path = f'/api/aiconfig/agent/{aid}'
    assert client.post(agent_path + '/default?revision=1', headers=auth).status_code == 200
    configured = runtime_config.resolve(env, agent.SYSTEM_PROMPT)
    assert configured.model == 'test-chat' and configured.recursion_limit == 24
    assert agent.SYSTEM_PROMPT in configured.system_prompt and agent_input['systemPrompt'] in configured.system_prompt
    assert configured.temperature == 0.3 and configured.top_p == 0.8 and configured.max_tokens == 250
    assert client.delete(agent_path + '?revision=1', headers=auth).status_code == 409
    agent_input.update(revision=1, status=0)
    assert client.put(agent_path, headers=auth, json=agent_input).status_code == 409
    # Execute the actual answer function and inspect model parameters and prompt, rather than only resolver output.
    captured = {}
    monkeypatch.setattr(agent, 'check_destination', lambda _url: None)
    monkeypatch.setattr(agent, 'ChatOpenAI', lambda **kwargs: captured.update(kwargs) or object())
    def fake_create(**kwargs):
        captured['system_prompt'] = kwargs['system_prompt']
        captured['tools'] = kwargs['tools']
        class Graph:
            async def ainvoke(self, messages, config):
                captured['config'] = config
                return {'messages': [SimpleNamespace(type='ai', tool_calls=[], text='已应用客服配置')]}
        return Graph()
    monkeypatch.setattr(agent, 'create_deep_agent', fake_create)
    assert asyncio.run(ORIGINAL_AGENT_ANSWER('test-user', [{'role': 'user', 'content': '你好'}])) == '已应用客服配置'
    assert captured['model'] == 'test-chat' and captured['api_key'] == 'synthetic-stored-secret'
    assert captured['temperature'] == 0.3 and captured['top_p'] == 0.8 and captured['max_tokens'] == 250
    assert captured['config']['recursion_limit'] == 24
    assert agent.SYSTEM_PROMPT in captured['system_prompt'] and agent_input['systemPrompt'] in captured['system_prompt']
    assert any(tool.name == 'get_my_orders' for tool in captured['tools'])
    agent_input.update(status=1, systemPrompt='新的补充指令', maxTokens=None, temperature=None, topP=None)
    edited = client.put(agent_path, headers=auth, json=agent_input)
    assert edited.status_code == 200 and edited.json()['data']['revision'] == 2
    assert client.put(agent_path, headers=auth, json=agent_input).status_code == 409
    assert '新的补充指令' in runtime_config.resolve(env, 'base').system_prompt
    selected = client.get('/api/aiconfig/runtime', headers=auth).json()['data']
    restore_path = '/api/aiconfig/runtime/environment?revision=' + str(selected['revision'])
    assert client.post(restore_path, headers=auth).status_code == 200
    assert client.post(restore_path, headers=auth).status_code == 409
    assert not runtime_config.resolve(env, 'base').managed
    assert client.put(model_path, headers=auth, json=disabled).status_code == 409  # enabled agent still refers to it
    agent_input.update(status=0, revision=2)
    assert client.put(agent_path, headers=auth, json=agent_input).status_code == 200
    assert client.put(model_path, headers=auth, json=disabled).status_code == 200
    assert client.post(agent_path + '/default?revision=3', headers=auth).status_code == 400
    assert client.delete(model_path + '?revision=2', headers=auth).status_code == 409  # disabled reference protected too
    assert client.delete(agent_path + '?revision=3', headers=auth).status_code == 200
    assert client.delete(model_path + '?revision=2', headers=auth).status_code == 200


def test_probe_does_not_write_result_for_changed_configuration_or_revoked_admin(management, monkeypatch):
    client, auth, _, _ = management
    row = create_model(client, auth)
    path = f"/api/aiconfig/model/{row['id']}"
    def racing_probe(*_args):
        values = model_input()
        values.update(revision=1, model='changed-model')
        assert client.put(path, headers=auth, json=values).status_code == 200
        return True
    monkeypatch.setattr(admin_runtime, 'probe', racing_probe)
    assert client.post(path + '/test-connectivity?revision=1', headers=auth).status_code == 409
    assert client.get(path, headers=auth).json()['data']['testStatus'] is None
    def revoke(*_args):
        with SessionLocal() as db:
            db.get(AdminAccount, 'manager').session_epoch += 1
            db.commit()
        return True
    monkeypatch.setattr(admin_runtime, 'probe', revoke)
    assert client.post(path + '/test-connectivity?revision=2', headers=auth).status_code == 401
    with SessionLocal() as db:
        assert db.get(ModelDeployment, row['id']).test_status is None


def test_invalid_config_and_missing_key_never_silently_fall_back(management, monkeypatch, tmp_path):
    client, auth, _, env = management
    for url in ('https://user:pass@example.test/v1', 'https://example.test/v1?key=secret', 'https://example.test/#x',
                'https://example.test:bad/v1', 'file:///tmp/model', 'http://127.0.0.1:8000/v1', 'https://example.test\\evil'):
        data = model_input()
        data['baseUrl'] = url
        assert client.post('/api/aiconfig/model', headers=auth, json=data).status_code == 400
    data = model_input()
    data['apiKey'] = '  '
    assert client.post('/api/aiconfig/model', headers=auth, json=data).status_code == 400
    data['nativeProvider'] = 'unsupported'
    assert client.post('/api/aiconfig/model', headers=auth, json=data).status_code == 422
    row = create_model(client, auth)
    assert client.post(f"/api/aiconfig/model/{row['id']}/default?revision=1", headers=auth).status_code == 200
    monkeypatch.setattr(model_credentials, 'settings', replace(env, model_config_key_file=str(tmp_path / 'lost.key')))
    with pytest.raises(HTTPException) as missing:
        runtime_config.resolve(env, 'base')
    assert missing.value.status_code == 503 and not (tmp_path / 'lost.key').exists()
    monkeypatch.setattr(model_credentials, 'settings', replace(env, model_config_encryption_key=Fernet.generate_key().decode()))
    with pytest.raises(HTTPException):
        runtime_config.resolve(env, 'base')
    monkeypatch.setattr(model_endpoints.socket, 'getaddrinfo', lambda *_a, **_k: [(2, 1, 6, '', ('127.0.0.1', 443))])
    with pytest.raises(HTTPException):
        model_endpoints.check_destination('https://private.example/v1')
    monkeypatch.setattr(model_endpoints, 'settings', replace(env, model_allow_private_network=True))
    model_endpoints.check_destination('http://127.0.0.1:11434/v1')


def test_managed_endpoint_lookup_leaves_customer_event_loop_responsive(management, monkeypatch):
    marker = threading.Event()
    monkeypatch.setattr(agent, 'resolve', lambda *_args: runtime_config.RuntimeConfig(
        'synthetic-model', 'https://api.example.test/v1', 'synthetic-key', True, '基础指令'))
    def lookup(_url):
        if not marker.wait(timeout=2):
            raise RuntimeError('endpoint lookup blocked the customer event loop')
    monkeypatch.setattr(agent, 'check_destination', lookup)
    monkeypatch.setattr(agent, 'ChatOpenAI', lambda **_kwargs: object())
    class Graph:
        async def ainvoke(self, *_args, **_kwargs):
            return {'messages': [SimpleNamespace(type='ai', tool_calls=[], text='响应正常')]}
    monkeypatch.setattr(agent, 'create_deep_agent', lambda **_kwargs: Graph())
    async def exercise():
        task = asyncio.create_task(ORIGINAL_AGENT_ANSWER('user', []))
        await asyncio.sleep(0.01)
        marker.set()
        assert await task == '响应正常'
    asyncio.run(exercise())
