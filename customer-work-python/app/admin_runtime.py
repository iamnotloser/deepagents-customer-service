"""First Java-aligned model/agent management slice: real customer runtime configuration."""
import time
import json

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .admin import require_permission, result
from .admin_security import has_permission
from .config import settings
from .customer import now_ms
from .db import get_db
from .model_credentials import encrypt
from .model_endpoints import base_url, check_destination
from .models import AdminAccount, AgentDefinition, McpEndpoint, ModelDeployment, RuntimeConfigEvent, RuntimeSelection
from .runtime_config import model_secret

router = APIRouter(prefix='/api/aiconfig')
model_view = require_permission('model:view', '没有模型查看权限')
model_edit = require_permission('model:edit', '没有模型管理权限')
agent_view = require_permission('agent:view', '没有智能体查看权限')
agent_edit = require_permission('agent:edit', '没有智能体管理权限')


class ModelInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    modelName: str = Field(min_length=1, max_length=120)
    deploymentCode: str = Field(min_length=1, max_length=80, pattern=r'^[a-zA-Z0-9_-]+$')
    model: str = Field(min_length=1, max_length=128)
    baseUrl: str = Field(min_length=1, max_length=512)
    apiKey: str | None = Field(default=None, max_length=4096, repr=False)
    status: int = Field(default=1, ge=0, le=1)
    revision: int | None = Field(default=None, ge=1)


class AgentInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    agentName: str = Field(min_length=1, max_length=120)
    agentCode: str = Field(min_length=1, max_length=80, pattern=r'^[a-zA-Z0-9_-]+$')
    modelId: int = Field(ge=1)
    systemPrompt: str = Field(default='', max_length=12000)
    temperature: float | None = Field(default=None, ge=0, le=2)
    topP: float | None = Field(default=None, ge=0, le=1)
    maxTokens: int | None = Field(default=None, ge=1, le=131072)
    skillIds: list[int] = Field(default_factory=list, max_length=8)
    systemToolIds: list[int] = Field(default_factory=list, max_length=2)
    knowledgeBaseIds: list[int] = Field(default_factory=list, max_length=8)
    mcpIds: list[int] = Field(default_factory=list, max_length=8)
    maxIters: int = Field(default=20, ge=2, le=100)
    status: int = Field(default=0, ge=0, le=1)
    revision: int | None = Field(default=None, ge=1)


def text(value: str) -> str:
    value = value.strip()
    try:
        value.encode('utf-8')
    except UnicodeError:
        raise HTTPException(400, '内容包含无效字符') from None
    if any(ord(char) < 32 and char not in '\n\t' for char in value):
        raise HTTPException(400, '内容包含无效控制字符')
    return value




def lock_config(db: Session, account: AdminAccount, permission: str, expected_epoch=None) -> RuntimeSelection:
    epoch = account.session_epoch if expected_epoch is None else expected_epoch
    current = db.scalar(select(AdminAccount).where(AdminAccount.id == account.id).with_for_update()
                        .execution_options(populate_existing=True))
    if not current or not current.enabled or current.session_epoch != epoch:
        raise HTTPException(401, '后台登录已失效')
    if not has_permission(current, permission):
        raise HTTPException(403, '没有配置管理权限')
    if db.get(RuntimeSelection, 1) is None:
        try:
            with db.begin_nested():
                db.add(RuntimeSelection(id=1, revision=1))
                db.flush()
        except IntegrityError:
            pass
    db.execute(update(RuntimeSelection).where(RuntimeSelection.id == 1)
               .values(revision=RuntimeSelection.revision + 1))
    return db.scalar(select(RuntimeSelection).where(RuntimeSelection.id == 1).with_for_update()
                     .execution_options(populate_existing=True))


def find(db: Session, table, identity: int, *, lock=False):
    statement = select(table).where(table.id == identity).execution_options(populate_existing=True)
    if lock:
        statement = statement.with_for_update()
    row = db.scalar(statement)
    if row is None:
        raise HTTPException(404, '配置不存在或已删除')
    return row


def version(row, expected):
    if expected is None:
        raise HTTPException(422, '请提供配置版本')
    if row.revision != expected:
        raise HTTPException(409, '配置已被修改，请刷新后重试')


def event(db: Session, account, kind: str, row, action: str):
    db.add(RuntimeConfigEvent(actor_id=account.id, resource_type=kind, resource_id=row.id,
        revision=row.revision, action=action, created_at_ms=now_ms()))


def commit(db: Session):
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, '配置编码已存在或关联配置已变更，请刷新后重试') from None


def model_json(row, selected):
    return {'id': row.id, 'modelName': row.model_name, 'deploymentCode': row.deployment_code,
        'model': row.model_key, 'baseUrl': row.base_url, 'provider': 'openai-compatible',
        'credentialSource': row.credential_source, 'apiKeyMasked': '已配置（不返回明文）' if row.credential_ciphertext or (row.credential_source == 'ENV' and settings.model_api_key) else '未配置',
        'status': int(row.enabled), 'isDefault': bool(selected and selected.default_model_id == row.id),
        'revision': row.revision, 'testStatus': row.test_status, 'testTime': row.test_time_ms,
        'latencyMs': row.latency_ms, 'updatedAtMs': row.updated_at_ms}


def agent_json(row, selected, model):
    return {'id': row.id, 'agentName': row.agent_name, 'agentCode': row.agent_code,
        'modelId': row.model_id, 'modelName': model.model_name if model else None,
        'systemPrompt': row.system_prompt, 'temperature': row.temperature, 'topP': row.top_p,
        'maxTokens': row.max_tokens, 'maxIters': row.recursion_limit, 'status': int(row.enabled),
        'runtimeRevision': row.revision, 'revision': row.revision,
        'mcpIds': [binding['id'] for binding in json.loads(row.mcp_bindings_json)],
        'mcpBindings': json.loads(row.mcp_bindings_json),
        'skillIds': [binding['id'] for binding in json.loads(row.skill_bindings_json)],
        'skillVersionIds': [binding['versionId'] for binding in json.loads(row.skill_bindings_json)],
        'skillBindings': json.loads(row.skill_bindings_json),
        'systemToolIds': [binding['id'] for binding in json.loads(row.system_tool_bindings_json)],
        'systemToolBindings': json.loads(row.system_tool_bindings_json),
        'knowledgeBaseIds': [binding['id'] for binding in json.loads(row.knowledge_bindings_json)],
        'knowledgeBaseVersionIds': [binding['versionId'] for binding in json.loads(row.knowledge_bindings_json)],
        'knowledgeBindings': json.loads(row.knowledge_bindings_json),
        'isDefault': bool(selected and selected.default_agent_id == row.id), 'updatedAtMs': row.updated_at_ms}


def paginated(db, table, column, keyword, pageNum, pageSize):
    conditions = [or_(column.contains(keyword.strip(), autoescape=True),
        (table.deployment_code if table is ModelDeployment else table.agent_code).contains(keyword.strip(), autoescape=True))] if keyword.strip() else []
    total = db.scalar(select(func.count()).select_from(table).where(*conditions))
    rows = db.scalars(select(table).where(*conditions).order_by(table.id.desc())
        .offset((pageNum - 1) * pageSize).limit(pageSize)).all()
    return total, rows


@router.get('/runtime')
def runtime(_account=Depends(model_view), db: Session = Depends(get_db)):
    selected = db.get(RuntimeSelection, 1)
    return result({'modelId': selected.default_model_id if selected else None,
        'agentId': selected.default_agent_id if selected else None,
        'revision': selected.revision if selected else 1,
        'environmentConfigured': bool(settings.model and settings.model_base_url and settings.model_api_key)})


@router.post('/runtime/environment')
def use_environment(revision: int = Query(ge=1), account=Depends(model_edit), db: Session = Depends(get_db)):
    selected = lock_config(db, account, 'model:edit')
    # lock_config increments once for every committed mutation.
    if selected.revision != revision + 1:
        raise HTTPException(409, '运行配置已变更，请刷新后重试')
    if not settings.model or not settings.model_base_url or not settings.model_api_key:
        raise HTTPException(400, '.env 模型配置不完整')
    selected.default_agent_id = selected.default_model_id = None
    event(db, account, 'RUNTIME', selected, 'ENVIRONMENT')
    commit(db)
    return result(None)


@router.get('/model')
def models(keyword: str = Query(default='', max_length=120), pageNum: int = Query(default=1, ge=1),
           pageSize: int = Query(default=10, ge=1, le=100), _account=Depends(model_view), db: Session = Depends(get_db)):
    total, rows = paginated(db, ModelDeployment, ModelDeployment.model_name, text(keyword), pageNum, pageSize)
    selected = db.get(RuntimeSelection, 1)
    return result({'list': [model_json(row, selected) for row in rows], 'total': total,
                   'pageNum': pageNum, 'pageSize': pageSize})


@router.post('/model/import-env')
def import_environment(account=Depends(model_edit), db: Session = Depends(get_db)):
    selected = lock_config(db, account, 'model:edit')
    existing = db.scalar(select(ModelDeployment).where(ModelDeployment.credential_source == 'ENV').with_for_update())
    if existing:
        db.rollback()
        return result(model_json(existing, db.get(RuntimeSelection, 1)))
    if not settings.model or not settings.model_base_url or not settings.model_api_key:
        raise HTTPException(400, '.env 模型配置不完整')
    row = ModelDeployment(deployment_code='environment-default', model_name='当前环境模型',
        model_key=text(settings.model), base_url=base_url(settings.model_base_url), credential_source='ENV',
        enabled=True, revision=1, created_at_ms=now_ms(), updated_at_ms=now_ms())
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        raise HTTPException(409, 'environment-default 编码已被占用，请先修改该编码') from None
    event(db, account, 'MODEL', row, 'IMPORT_ENV')
    commit(db)
    return result(model_json(row, selected))


def encrypted_secret(db, secret):
    if any(char.isspace() or ord(char) < 32 for char in secret):
        raise HTTPException(400, 'API Key 不能包含空白或控制字符')
    try:
        secret.encode('utf-8')
    except UnicodeError:
        raise HTTPException(400, 'API Key 格式无效') from None
    # A lost local key must not be silently replaced while old ciphertexts remain.
    has_stored = db.scalar(select(ModelDeployment.id).where(ModelDeployment.credential_source == 'STORED').limit(1).with_for_update())
    has_mcp = db.scalar(select(McpEndpoint.id).where(McpEndpoint.secret_ciphertext.is_not(None)).limit(1).with_for_update())
    return encrypt(secret, create=has_stored is None and has_mcp is None)


def model_values(data):
    values = {'model_name': text(data.modelName), 'model_key': text(data.model),
              'deployment_code': data.deploymentCode, 'base_url': base_url(data.baseUrl), 'enabled': bool(data.status)}
    if not values['model_name'] or not values['model_key']:
        raise HTTPException(400, '模型名称和接口模型名不能为空')
    return values


@router.post('/model')
def create_model(data: ModelInput, account=Depends(model_edit), db: Session = Depends(get_db)):
    selected = lock_config(db, account, 'model:edit')
    values = model_values(data)
    secret = (data.apiKey or '').strip()
    if not secret:
        raise HTTPException(400, '新建模型请填写 API Key，或使用导入环境模型')
    row = ModelDeployment(**values, credential_source='STORED', credential_ciphertext=encrypted_secret(db, secret),
        revision=1, created_at_ms=now_ms(), updated_at_ms=now_ms())
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        raise HTTPException(409, '模型部署编码已存在') from None
    event(db, account, 'MODEL', row, 'CREATE')
    commit(db)
    return result(model_json(row, selected))


@router.get('/model-options')
def model_options(_account=Depends(model_view), db: Session = Depends(get_db)):
    rows = db.scalars(select(ModelDeployment).order_by(ModelDeployment.model_name, ModelDeployment.id)).all()
    return result([{'id': row.id, 'modelName': row.model_name, 'status': int(row.enabled)} for row in rows])


@router.get('/model/{identity}')
def get_model(identity: int, _account=Depends(model_view), db: Session = Depends(get_db)):
    return result(model_json(find(db, ModelDeployment, identity), db.get(RuntimeSelection, 1)))


def model_in_use(db, selected, identity, *, deleting=False):
    if selected.default_model_id == identity:
        raise HTTPException(409, '请先切换默认模型或恢复环境配置')
    referenced = select(AgentDefinition.id).where(AgentDefinition.model_id == identity)
    if not deleting:
        referenced = referenced.where(AgentDefinition.enabled.is_(True))
    if db.scalar(referenced.limit(1).with_for_update()):
        raise HTTPException(409, '模型仍被智能体引用，请先调整智能体绑定或停用相关智能体')


@router.put('/model/{identity}')
def update_model(identity: int, data: ModelInput, account=Depends(model_edit), db: Session = Depends(get_db)):
    selected = lock_config(db, account, 'model:edit')
    row = find(db, ModelDeployment, identity, lock=True)
    version(row, data.revision)
    values = model_values(data)
    if not values['enabled']:
        model_in_use(db, selected, identity)
    new_secret = encrypted_secret(db, data.apiKey.strip()) if data.apiKey and data.apiKey.strip() else None
    for key, value in values.items():
        setattr(row, key, value)
    if new_secret:
        row.credential_ciphertext = new_secret
        row.credential_source = 'STORED'
    row.revision += 1
    row.updated_at_ms = now_ms()
    row.test_status = row.test_time_ms = row.latency_ms = None
    event(db, account, 'MODEL', row, 'UPDATE')
    commit(db)
    return result(model_json(row, selected))


@router.delete('/model/{identity}')
def delete_model(identity: int, revision: int = Query(ge=1), account=Depends(model_edit), db: Session = Depends(get_db)):
    selected = lock_config(db, account, 'model:edit')
    row = find(db, ModelDeployment, identity, lock=True)
    version(row, revision)
    model_in_use(db, selected, identity, deleting=True)
    event(db, account, 'MODEL', row, 'DELETE')
    db.delete(row)
    commit(db)
    return result(None)


@router.post('/model/{identity}/default')
def default_model(identity: int, revision: int = Query(ge=1), account=Depends(model_edit), db: Session = Depends(get_db)):
    selected = lock_config(db, account, 'model:edit')
    row = find(db, ModelDeployment, identity, lock=True)
    version(row, revision)
    if not row.enabled or not model_secret(row, settings):
        raise HTTPException(400, '请先启用模型并配置 API Key')
    selected.default_model_id = identity
    event(db, account, 'MODEL', row, 'DEFAULT')
    commit(db)
    return result(None)


def probe(url: str, model: str, secret: str) -> bool:
    check_destination(url)
    # No redirects, environment proxy credentials, provider errors or generated text are persisted.
    with httpx.Client(timeout=15, follow_redirects=False, trust_env=False) as client:
        response = client.post(url + '/chat/completions', headers={'Authorization': 'Bearer ' + secret},
            json={'model': model, 'messages': [{'role': 'user', 'content': 'Reply OK'}], 'max_tokens': 8, 'stream': False})
        response.raise_for_status()
        body = response.json()
        return bool(isinstance(body, dict) and isinstance(body.get('choices'), list) and body['choices']
            and isinstance(body['choices'][0], dict) and isinstance(body['choices'][0].get('message'), dict)
            and isinstance(body['choices'][0]['message'].get('content'), str)
            and body['choices'][0]['message']['content'].strip())


@router.post('/model/{identity}/test-connectivity')
@router.post('/model/{identity}/health-checks')
def test_model(identity: int, revision: int = Query(ge=1), account=Depends(model_edit), db: Session = Depends(get_db)):
    row = find(db, ModelDeployment, identity)
    version(row, revision)
    if not row.enabled:
        raise HTTPException(400, '请先启用模型')
    secret = model_secret(row, settings)
    if not secret:
        raise HTTPException(400, '模型 API Key 未配置')
    url, model, epoch = row.base_url, row.model_key, account.session_epoch
    # Release the transaction while awaiting the provider. Never overwrite a newer config's test result.
    db.commit()
    started = time.monotonic()
    try:
        succeeded = probe(url, model, secret)
    except Exception:
        succeeded = False
    latency = min(int((time.monotonic() - started) * 1000), 2_147_483_647)
    lock_config(db, account, 'model:edit', expected_epoch=epoch)
    row = find(db, ModelDeployment, identity, lock=True)
    version(row, revision)
    row.test_status, row.test_time_ms, row.latency_ms = 'PASS' if succeeded else 'FAIL', now_ms(), latency
    event(db, account, 'MODEL', row, 'TEST_PASS' if succeeded else 'TEST_FAIL')
    commit(db)
    return result({'testStatus': row.test_status, 'testTime': row.test_time_ms, 'latencyMs': latency,
        'message': '接口已返回有效回复；这不代表工具调用等能力已认证' if succeeded else '连接测试未通过，请检查地址、密钥、模型名与网络；服务商错误详情不予回显'})


@router.get('/agent')
def agents(keyword: str = Query(default='', max_length=120), pageNum: int = Query(default=1, ge=1),
           pageSize: int = Query(default=10, ge=1, le=100), _account=Depends(agent_view), db: Session = Depends(get_db)):
    total, rows = paginated(db, AgentDefinition, AgentDefinition.agent_name, text(keyword), pageNum, pageSize)
    selected = db.get(RuntimeSelection, 1)
    models = {m.id: m for m in db.scalars(select(ModelDeployment).where(ModelDeployment.id.in_([r.model_id for r in rows])))}
    return result({'list': [agent_json(row, selected, models.get(row.model_id)) for row in rows],
                   'total': total, 'pageNum': pageNum, 'pageSize': pageSize})


def capture_mcp_bindings(db, identities):
    from .mcp_runtime import encode
    if len(set(identities)) != len(identities) or any(identity < 1 for identity in identities):
        raise HTTPException(400, 'MCP 绑定不能重复或包含无效编号')
    bindings, count = [], 0
    for identity in sorted(identities):
        row = find(db, McpEndpoint, identity, lock=True)
        approved = json.loads(row.approved_tools_json)
        if not row.enabled or not row.contract_hash or not approved:
            raise HTTPException(400, '绑定 MCP 前，请启用、采集并批准至少一个只读工具')
        tools = [item for item in json.loads(row.catalog_json) if item['name'] in approved and item['readOnly']]
        count += len(tools)
        if count > 24:
            raise HTTPException(400, '单个智能体最多绑定 24 个 MCP 工具')
        bindings.append({'id': row.id, 'revision': row.revision, 'contractHash': row.contract_hash,
            'toolNames': approved, 'tools': tools})
    try:
        return encode(bindings)
    except ValueError:
        raise HTTPException(400, '绑定工具契约总量过大，请减少绑定') from None


def agent_values(db, data):
    from .skill_runtime import capture_bindings
    from .system_tool_runtime import capture_bindings as capture_system_tools
    from .knowledge_runtime import capture_bindings as capture_knowledge
    name, prompt = text(data.agentName), text(data.systemPrompt)
    if not name or len(prompt.encode('utf-8')) > 48000:
        raise HTTPException(400, '请填写名称，提示词最多 48000 字节')
    model = find(db, ModelDeployment, data.modelId, lock=True)
    if data.status and (not model.enabled or not model_secret(model, settings)):
        raise HTTPException(400, '启用智能体前，请先启用绑定模型并配置 API Key')
    return {'agent_name': name, 'agent_code': data.agentCode, 'model_id': data.modelId,
        'system_prompt': prompt, 'temperature': data.temperature, 'top_p': data.topP,
        'max_tokens': data.maxTokens, 'recursion_limit': data.maxIters, 'enabled': bool(data.status),
        'mcp_bindings_json': capture_mcp_bindings(db, data.mcpIds),
        'skill_bindings_json': capture_bindings(db, data.skillIds),
        'system_tool_bindings_json': capture_system_tools(db, data.systemToolIds),
        'knowledge_bindings_json': capture_knowledge(db, data.knowledgeBaseIds)}


@router.post('/agent')
def create_agent(data: AgentInput, account=Depends(agent_edit), db: Session = Depends(get_db)):
    selected = lock_config(db, account, 'agent:edit')
    row = AgentDefinition(**agent_values(db, data), revision=1, created_at_ms=now_ms(), updated_at_ms=now_ms())
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        raise HTTPException(409, '智能体编码已存在') from None
    from .skill_runtime import replace_bindings
    replace_bindings(db, row)
    from .knowledge_runtime import replace_bindings as replace_knowledge
    replace_knowledge(db, row)
    event(db, account, 'AGENT', row, 'CREATE')
    commit(db)
    return result(agent_json(row, selected, db.get(ModelDeployment, row.model_id)))


@router.get('/agent/{identity}')
def get_agent(identity: int, _account=Depends(agent_view), db: Session = Depends(get_db)):
    row = find(db, AgentDefinition, identity)
    return result(agent_json(row, db.get(RuntimeSelection, 1), db.get(ModelDeployment, row.model_id)))


@router.put('/agent/{identity}')
def update_agent(identity: int, data: AgentInput, account=Depends(agent_edit), db: Session = Depends(get_db)):
    selected = lock_config(db, account, 'agent:edit')
    row = find(db, AgentDefinition, identity, lock=True)
    version(row, data.revision)
    if selected.default_agent_id == identity and not data.status:
        raise HTTPException(409, '请先切换默认客服智能体或恢复环境配置')
    for key, value in agent_values(db, data).items():
        setattr(row, key, value)
    row.revision += 1
    row.updated_at_ms = now_ms()
    from .skill_runtime import replace_bindings
    replace_bindings(db, row)
    from .knowledge_runtime import replace_bindings as replace_knowledge
    replace_knowledge(db, row)
    event(db, account, 'AGENT', row, 'UPDATE')
    commit(db)
    return result(agent_json(row, selected, db.get(ModelDeployment, row.model_id)))


@router.delete('/agent/{identity}')
def delete_agent(identity: int, revision: int = Query(ge=1), account=Depends(agent_edit), db: Session = Depends(get_db)):
    selected = lock_config(db, account, 'agent:edit')
    row = find(db, AgentDefinition, identity, lock=True)
    version(row, revision)
    if selected.default_agent_id == identity:
        raise HTTPException(409, '请先切换默认客服智能体或恢复环境配置')
    from .skill_runtime import remove_bindings
    remove_bindings(db, identity)
    from .knowledge_runtime import remove_bindings as remove_knowledge
    remove_knowledge(db, identity)
    event(db, account, 'AGENT', row, 'DELETE')
    db.delete(row)
    commit(db)
    return result(None)


@router.post('/agent/{identity}/default')
def default_agent(identity: int, revision: int = Query(ge=1), account=Depends(agent_edit), db: Session = Depends(get_db)):
    selected = lock_config(db, account, 'agent:edit')
    row = find(db, AgentDefinition, identity, lock=True)
    version(row, revision)
    model = find(db, ModelDeployment, row.model_id, lock=True)
    if not row.enabled or not model.enabled or not model_secret(model, settings):
        raise HTTPException(400, '请先启用智能体和绑定模型，并配置 API Key')
    selected.default_agent_id = identity
    event(db, account, 'AGENT', row, 'DEFAULT')
    commit(db)
    return result(None)


@router.get('/model/{identity}/events')
def model_events(identity: int, _account=Depends(model_view), db: Session = Depends(get_db)):
    return events(db, 'MODEL', identity)


@router.get('/agent/{identity}/events')
def agent_events(identity: int, _account=Depends(agent_view), db: Session = Depends(get_db)):
    return events(db, 'AGENT', identity)


def events(db, kind, identity):
    rows = db.scalars(select(RuntimeConfigEvent).where(RuntimeConfigEvent.resource_type == kind,
        RuntimeConfigEvent.resource_id == identity).order_by(RuntimeConfigEvent.id.desc()).limit(100))
    return result([{'id': row.id, 'actorId': row.actor_id, 'action': row.action, 'revision': row.revision,
                    'createdAtMs': row.created_at_ms} for row in rows])
