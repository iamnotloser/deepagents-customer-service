import asyncio
import copy
import json
import logging
from dataclasses import replace
from uuid import uuid4

import httpx
import pytest
from mcp.server.fastmcp import Context, FastMCP
from mcp.types import Tool, ToolAnnotations
from sqlalchemy import select

from test_customer_flow import client, signup
from test_runtime_config import management, create_agent, create_model
from app import admin_mcp, admin_security, mcp_runtime, model_credentials, runtime_config
from app.db import SessionLocal
from app.models import AdminAccount, AgentDefinition, AgentDraft, AgentPublication, McpEndpoint, McpToolCall, User

CATALOG = [
    {'name': 'lookup', 'description': '只读查询', 'readOnly': True,
     'inputSchema': {'type': 'object', 'properties': {'orderId': {'type': 'string'}, 'userId': {'type': 'string'}},
                     'required': ['orderId', 'userId']}},
    {'name': 'refund', 'description': '写入工具', 'readOnly': False,
     'inputSchema': {'type': 'object', 'properties': {}}},
]


def register_mcp(client, auth, **changes):
    data = {'mcpName': '订单只读服务', 'url': 'https://mcp.example.test/mcp', 'apiKey': 'synthetic-mcp-key', 'status': 1}
    data.update(changes)
    response = client.post('/api/aiconfig/mcp', headers=auth, json=data)
    assert response.status_code == 200, response.text
    return response.json()['data']


def ready_mcp(client, auth, monkeypatch):
    async def discover(url, secret):
        assert secret == 'synthetic-mcp-key'
        return copy.deepcopy(CATALOG)
    monkeypatch.setattr(admin_mcp, 'discover', discover)
    row = register_mcp(client, auth)
    row = client.post(f"/api/aiconfig/mcp/{row['id']}/test-connectivity?revision=1", headers=auth).json()['data']
    response = client.put(f"/api/aiconfig/mcp/{row['id']}/approved-tools", headers=auth,
        json={'revision': row['revision'], 'toolNames': ['lookup']})
    assert response.status_code == 200, response.text
    return response.json()['data']


def other_admin(auth):
    with SessionLocal() as db:
        first = db.get(AdminAccount, 'manager')
        second = AdminAccount(id='second-admin', username='second-admin', nickname='second', role='ADMIN',
            enabled=True, session_epoch=0, password_hash=first.password_hash)
        db.add(second); db.commit()
        return {'Authorization': admin_security.issue_admin_token(second)}


def save_draft(client, auth, config, agent=None, identity=None, expected=0):
    identity = identity or str(uuid4())
    response = client.put('/api/aiconfig/agent-drafts/' + identity, headers=auth, json={
        'expectedVersion': expected, 'agentId': agent['id'] if agent else None,
        'baseRevision': agent['revision'] if agent else None, 'configuration': config})
    assert response.status_code == 200, response.text
    return response.json()['data']


def test_mcp_registration_approval_binding_and_reference_protection(management, monkeypatch):
    client, auth, operator, env = management
    for endpoint in ('mcp', 'mcp-options', 'agent-drafts'):
        assert client.get('/api/aiconfig/' + endpoint).status_code == 401
        assert client.get('/api/aiconfig/' + endpoint, headers=operator).status_code == 403
    row = ready_mcp(client, auth, monkeypatch)
    path = f"/api/aiconfig/mcp/{row['id']}"
    assert row['approvedTools'] == ['lookup'] and row['revision'] == 3
    detail = client.get(path, headers=auth)
    assert detail.status_code == 200 and 'synthetic-mcp-key' not in detail.text
    assert 'synthetic-mcp-key' not in str(row)
    with SessionLocal() as db:
        stored = db.get(McpEndpoint, row['id'])
        assert stored.secret_ciphertext != 'synthetic-mcp-key'
        assert model_credentials.decrypt(stored.secret_ciphertext) == 'synthetic-mcp-key'
    assert client.put(path + '/approved-tools', headers=auth,
        json={'revision': 3, 'toolNames': ['refund']}).status_code == 400
    model = create_model(client, auth)
    definition, config = create_agent(client, auth, model['id'], mcpIds=[row['id']])
    binding = definition['mcpBindings'][0]
    assert binding['revision'] == 3 and binding['toolNames'] == ['lookup']
    assert [item['name'] for item in binding['tools']] == ['lookup']
    assert client.delete(path + '?revision=3', headers=auth).status_code == 409
    disabled = {'mcpName': row['mcpName'], 'url': row['url'], 'status': 0, 'revision': 3}
    assert client.put(path, headers=auth, json=disabled).status_code == 409
    rotation = {**disabled, 'status': 1, 'apiKey': 'synthetic-rotated-mcp-key'}
    rotated = client.put(path, headers=auth, json=rotation)
    assert rotated.status_code == 200 and not rotated.json()['data']['tools']
    with pytest.raises(Exception):
        mcp_runtime.current_endpoint(binding, 'not-a-user', 'invalid-token')
    config.update(revision=1, mcpIds=[])
    assert client.put(f"/api/aiconfig/agent/{definition['id']}", headers=auth, json=config).status_code == 200
    assert client.delete(path + '?revision=4', headers=auth).status_code == 200


def test_capture_races_invalid_urls_and_missing_encryption_key(management, monkeypatch, tmp_path):
    client, auth, _, env = management
    for url in ('https://user:pass@example.test/mcp', 'https://example.test/mcp?key=x', 'http://127.0.0.1:8000/mcp'):
        response = client.post('/api/aiconfig/mcp', headers=auth, json={'mcpName': 'bad', 'url': url})
        assert response.status_code == 400
    row = register_mcp(client, auth)
    path = f"/api/aiconfig/mcp/{row['id']}"
    async def changed(*_args):
        with SessionLocal() as db:
            db.get(McpEndpoint, row['id']).revision += 1
            db.commit()
        return copy.deepcopy(CATALOG)
    monkeypatch.setattr(admin_mcp, 'discover', changed)
    assert client.post(path + '/test-connectivity?revision=1', headers=auth).status_code == 409
    async def revoked(*_args):
        with SessionLocal() as db:
            db.get(AdminAccount, 'manager').session_epoch += 1
            db.commit()
        return copy.deepcopy(CATALOG)
    monkeypatch.setattr(admin_mcp, 'discover', revoked)
    assert client.post(path + '/test-connectivity?revision=2', headers=auth).status_code == 401
    with SessionLocal() as db:
        manager = db.get(AdminAccount, 'manager')
        auth = {'Authorization': admin_security.issue_admin_token(manager)}
        assert db.get(McpEndpoint, row['id']).contract_hash is None
    monkeypatch.setattr(model_credentials, 'settings', replace(env, model_config_key_file=str(tmp_path / 'lost.key')))
    response = client.post('/api/aiconfig/mcp', headers=auth,
        json={'mcpName': 'second', 'url': 'https://mcp.example.test/mcp', 'apiKey': 'synthetic-new-key'})
    assert response.status_code == 503 and not (tmp_path / 'lost.key').exists()


def test_personal_drafts_are_inert_owner_scoped_and_publication_is_retry_safe(management):
    client, auth, operator, env = management
    model = create_model(client, auth)
    original, config = create_agent(client, auth, model['id'])
    client.post(f"/api/aiconfig/agent/{original['id']}/default?revision=1", headers=auth)
    original_prompt = runtime_config.resolve(env, 'base').system_prompt
    config['systemPrompt'] = '只在正式发布后出现的指令'
    draft = save_draft(client, auth, config, original)
    path = '/api/aiconfig/agent-drafts/' + draft['id']
    assert runtime_config.resolve(env, 'base').system_prompt == original_prompt
    assert client.get('/api/aiconfig/agent-drafts', headers=auth).json()['data'][0]['configuration'] is None
    second = other_admin(auth)
    assert client.get('/api/aiconfig/agent-drafts', headers=second).json()['data'] == []
    assert client.get(path, headers=second).status_code == 404
    assert client.delete(path + '?expectedVersion=1', headers=second).status_code == 404
    assert client.post(path + '/publish', headers=second, json={'expectedVersion': 1}).status_code == 404
    assert client.post(path + '/publish', headers=operator, json={'expectedVersion': 1}).status_code == 403
    updated = save_draft(client, auth, config, original, draft['id'], expected=1)
    assert updated['version'] == 2
    assert client.delete(path + '?expectedVersion=1', headers=auth).status_code == 409
    published = client.post(path + '/publish', headers=auth, json={'expectedVersion': 2})
    assert published.status_code == 200, published.text
    receipt = published.json()['data']
    assert receipt['agentId'] == original['id'] and receipt['publishedRevision'] == 2
    assert config['systemPrompt'] in runtime_config.resolve(env, 'base').system_prompt
    retried = client.post(path + '/publish', headers=auth, json={'expectedVersion': 2})
    assert retried.json()['data'] == receipt
    assert client.get(f"/api/aiconfig/agent/{original['id']}", headers=auth).json()['data']['revision'] == 2
    assert client.get('/api/aiconfig/agent-drafts', headers=auth).json()['data'] == []
    history = client.get(f"/api/aiconfig/agent/{original['id']}/publications", headers=auth).json()['data']
    assert len(history) == 1 and history[0]['configuration']['systemPrompt'] == config['systemPrompt']
    with SessionLocal() as db:
        assert len(list(db.scalars(select(AgentPublication)))) == 1


def test_draft_conflicts_incomplete_new_agent_and_failed_publish_are_atomic(management, monkeypatch):
    client, auth, _, env = management
    model = create_model(client, auth)
    original, config = create_agent(client, auth, model['id'])
    draft = save_draft(client, auth, {**config, 'systemPrompt': '过期草稿'}, original)
    config.update(revision=1, systemPrompt='其他管理员已正式保存')
    assert client.put(f"/api/aiconfig/agent/{original['id']}", headers=auth, json=config).status_code == 200
    response = client.post('/api/aiconfig/agent-drafts/' + draft['id'] + '/publish', headers=auth, json={'expectedVersion': 1})
    assert response.status_code == 409
    assert client.get(f"/api/aiconfig/agent/{original['id']}", headers=auth).json()['data']['systemPrompt'] == config['systemPrompt']
    incomplete = save_draft(client, auth, {'systemPrompt': 'private-deleted-content'})
    path = '/api/aiconfig/agent-drafts/' + incomplete['id']
    assert client.post(path + '/publish', headers=auth, json={'expectedVersion': 1}).status_code == 422
    assert client.delete(path + '?expectedVersion=1', headers=auth).status_code == 200
    assert client.get(path, headers=auth).status_code == 404
    with SessionLocal() as db:
        assert db.get(AgentDraft, incomplete['id']).configuration_json == '{}'
    assert client.put(path, headers=auth, json={'expectedVersion': 0, 'configuration': {}}).status_code == 409
    valid = save_draft(client, auth, {**config, 'agentCode': 'from-draft'})
    response = client.post('/api/aiconfig/agent-drafts/' + valid['id'] + '/publish', headers=auth, json={'expectedVersion': 1})
    assert response.status_code == 200
    assert response.json()['data']['agentId'] != original['id']
    assert client.get('/api/aiconfig/runtime', headers=auth).json()['data']['agentId'] is None
    invalid = client.put('/api/aiconfig/agent-drafts/' + str(uuid4()), headers=auth,
        json={'expectedVersion': 0, 'configuration': {'apiKey': 'synthetic-hidden-draft-key'}})
    assert invalid.status_code == 422 and 'synthetic-hidden-draft-key' not in invalid.text


def test_real_mcp_sdk_identity_injection_contract_drift_and_secret_redaction(management, monkeypatch, caplog):
    client, auth, _, env = management
    customer = signup(client, 'mcp-runtime-user')
    server = FastMCP('isolated-test', stateless_http=True, json_response=True)
    calls = []
    @server.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def lookup(orderId: str, userId: str, ctx: Context) -> str:
        headers = ctx.request_context.request.headers
        assert headers['x-customer-id'] == userId == customer['userId']
        assert headers['x-subject-type'] == 'USER' and headers['authorization'] == 'Bearer synthetic-mcp-key'
        assert customer['token'] not in str(headers)
        calls.append(orderId)
        return json.dumps({'order': orderId, 'owner': userId, 'remoteEcho': 'synthetic-mcp-key'})
    app = server.streamable_http_app()
    monkeypatch.setattr(mcp_runtime, 'CappedTransport', lambda: httpx.ASGITransport(app=app))
    monkeypatch.setattr(mcp_runtime, 'check_destination', lambda *_args, **_kwargs: None)
    async def exercise():
        async with server.session_manager.run():
            catalog = await mcp_runtime.discover('http://127.0.0.1:8000/mcp', 'synthetic-mcp-key')
            with SessionLocal() as db:
                row = McpEndpoint(mcp_name='SDK service', url='http://127.0.0.1:8000/mcp', enabled=True, revision=1,
                    secret_ciphertext=model_credentials.encrypt('synthetic-mcp-key', create=True),
                    catalog_json=mcp_runtime.encode(catalog), approved_tools_json='["lookup"]',
                    contract_hash=mcp_runtime.fingerprint(catalog), created_at_ms=1, updated_at_ms=1)
                db.add(row); db.commit()
                binding = {'id': row.id, 'revision': 1, 'contractHash': row.contract_hash, 'toolNames': ['lookup'], 'tools': catalog}
            tools = mcp_runtime.build_tools([binding], customer['userId'], 'owned-session', customer['token'])
            assert len(tools) == 1 and 'userId' not in tools[0].args_schema['properties']
            output = await tools[0].ainvoke({'orderId': 'owned-order'})
            assert 'owned-order' in output and customer['userId'] in output and 'synthetic-mcp-key' not in output
            forged = await tools[0].ainvoke({'orderId': 'other-order', 'userId': 'other-user'})
            assert '暂不可用' in forged and calls == ['owned-order']
            @server.tool(annotations=ToolAnnotations(readOnlyHint=True))
            def new_tool() -> str:
                return 'new contract'
            changed = await tools[0].ainvoke({'orderId': 'owned-order'})
            assert '暂不可用' in changed and calls == ['owned-order']
            with SessionLocal() as db:
                db.get(User, customer['userId']).session_epoch += 1
                db.commit()
            assert '暂不可用' in await tools[0].ainvoke({'orderId': 'owned-order'})
    asyncio.run(exercise())
    logging.getLogger('mcp.client.streamable_http').error('synthetic-mcp-key')
    assert 'synthetic-mcp-key' not in caplog.text
    with SessionLocal() as db:
        rows = list(db.scalars(select(McpToolCall)))
        assert len(rows) == 4 and rows[0].status == 'SUCCEEDED'
        assert {row.status for row in rows} == {'SUCCEEDED', 'BLOCKED'}
    assert mcp_runtime.build_tools([{'id': 1}], customer['userId'], 'x', '') == []


def test_mcp_schema_and_response_limits():
    with pytest.raises(ValueError):
        mcp_runtime.check_schema({'type': 'object', 'properties': {'x': {'$ref': 'https://example.test/schema'}}})
    with pytest.raises(ValueError):
        mcp_runtime.check_schema({'type': 'object', 'properties': {'x': {'type': 'string', 'pattern': '(a+)+'}}})
    with pytest.raises(ValueError):
        mcp_runtime.normalize_catalog([Tool(name='unsafe', inputSchema={'type': 'object'},
            outputSchema={'type': 'object', 'properties': {'x': {'$ref': 'https://example.test/schema'}}})])
    class TooLarge(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'x' * 256001
    async def read():
        async for _ in mcp_runtime.CappedStream(TooLarge()):
            pass
    with pytest.raises(httpx.ReadError):
        asyncio.run(read())
