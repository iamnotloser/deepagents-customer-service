"""MCP registration, encrypted bearer credentials, catalog capture and reference-safe changes."""
import json
import re

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .admin import require_permission, result
from .admin_runtime import commit, encrypted_secret, event, find, lock_config, text, version
from .customer import now_ms
from .db import get_db
from .mcp_runtime import discover, encode, fingerprint, validate_url
from .model_credentials import decrypt
from .models import AgentDefinition, McpEndpoint, McpToolCall

router = APIRouter(prefix='/api/aiconfig')
can_view = require_permission('mcp:view', '没有 MCP 查看权限')
can_edit = require_permission('mcp:edit', '没有 MCP 管理权限')


class McpInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    mcpName: str = Field(min_length=1, max_length=120)
    url: str = Field(min_length=1, max_length=512)
    description: str = Field(default='', max_length=1000)
    apiKey: str | None = Field(default=None, max_length=4096, repr=False)
    clearCredential: bool = False
    status: int = Field(default=0, ge=0, le=1)
    revision: int | None = Field(default=None, ge=1)


class ToolApproval(BaseModel):
    model_config = ConfigDict(extra='forbid')
    revision: int = Field(ge=1)
    toolNames: list[str] = Field(max_length=24)


def view(row):
    return {'id': row.id, 'mcpName': row.mcp_name, 'mcpType': 'STREAMABLE_HTTP', 'url': row.url,
        'description': row.description, 'status': int(row.enabled), 'revision': row.revision,
        'credentialConfigured': bool(row.secret_ciphertext), 'contractHash': row.contract_hash,
        'testedAtMs': row.tested_at_ms, 'tools': json.loads(row.catalog_json),
        'approvedTools': json.loads(row.approved_tools_json), 'allowedSubjectTypes': ['USER']}


def values(data):
    name = text(data.mcpName)
    if not name:
        raise HTTPException(400, 'MCP 名称不能为空')
    if data.apiKey and not re.fullmatch(r'[A-Za-z0-9._~+/=-]+', data.apiKey.strip()):
        raise HTTPException(400, 'Bearer Key 只能包含可打印 ASCII 字符且不能含空白')
    if data.clearCredential and data.apiKey and data.apiKey.strip():
        raise HTTPException(400, '不能同时清除和更换密钥')
    return {'mcp_name': name, 'url': validate_url(text(data.url)),
            'description': text(data.description), 'enabled': bool(data.status)}


@router.get('/mcp')
def page(keyword: str = Query(default='', max_length=120), pageNum: int = Query(default=1, ge=1),
         pageSize: int = Query(default=10, ge=1, le=100), _account=Depends(can_view), db: Session = Depends(get_db)):
    query = select(McpEndpoint).order_by(McpEndpoint.id.desc())
    if keyword.strip():
        query = query.where(McpEndpoint.mcp_name.contains(text(keyword), autoescape=True))
    # Small local registry; names, schemas and approved tool names contain no connection credentials.
    total = db.scalar(select(func.count()).select_from(query.order_by(None).subquery()))
    rows = db.scalars(query.offset((pageNum - 1) * pageSize).limit(pageSize)).all()
    return result({'list': [view(row) for row in rows],
        'total': total, 'pageNum': pageNum, 'pageSize': pageSize})


@router.get('/mcp-options')
def options(_account=Depends(can_view), db: Session = Depends(get_db)):
    return result([view(row) for row in db.scalars(select(McpEndpoint).order_by(McpEndpoint.mcp_name))])


@router.post('/mcp')
def create(data: McpInput, account=Depends(can_edit), db: Session = Depends(get_db)):
    lock_config(db, account, 'mcp:edit')
    fields = values(data)
    if db.scalar(select(McpEndpoint.id).where(McpEndpoint.mcp_name == fields['mcp_name']).with_for_update()):
        raise HTTPException(409, 'MCP 名称已存在')
    secret = encrypted_secret(db, data.apiKey.strip()) if data.apiKey and data.apiKey.strip() else None
    row = McpEndpoint(**fields, secret_ciphertext=secret, revision=1, catalog_json='[]',
        approved_tools_json='[]', created_at_ms=now_ms(), updated_at_ms=now_ms())
    db.add(row)
    db.flush()
    event(db, account, 'MCP', row, 'CREATE')
    commit(db)
    return result(view(row))


def references(db, identity):
    rows = db.scalars(select(AgentDefinition).with_for_update()).all()
    return [row for row in rows if any(b['id'] == identity for b in json.loads(row.mcp_bindings_json))]


@router.get('/mcp/{identity}')
def detail(identity: int, _account=Depends(can_view), db: Session = Depends(get_db)):
    return result(view(find(db, McpEndpoint, identity)))


@router.put('/mcp/{identity}')
def update(identity: int, data: McpInput, account=Depends(can_edit), db: Session = Depends(get_db)):
    lock_config(db, account, 'mcp:edit')
    row = find(db, McpEndpoint, identity, lock=True)
    version(row, data.revision)
    fields = values(data)
    if not fields['enabled'] and any(agent.enabled for agent in references(db, identity)):
        raise HTTPException(409, '启用中的智能体仍引用该 MCP，请先调整绑定')
    rotated = bool(data.clearCredential or (data.apiKey and data.apiKey.strip()))
    secret = encrypted_secret(db, data.apiKey.strip()) if data.apiKey and data.apiKey.strip() else None
    changed_endpoint = row.url != fields['url'] or rotated
    for key, value in fields.items():
        setattr(row, key, value)
    if rotated:
        row.secret_ciphertext = secret
    if changed_endpoint:
        row.catalog_json, row.approved_tools_json, row.contract_hash, row.tested_at_ms = '[]', '[]', None, None
    row.revision += 1
    row.updated_at_ms = now_ms()
    event(db, account, 'MCP', row, 'UPDATE')
    commit(db)
    return result(view(row))


@router.delete('/mcp/{identity}')
def delete(identity: int, revision: int = Query(ge=1), account=Depends(can_edit), db: Session = Depends(get_db)):
    lock_config(db, account, 'mcp:edit')
    row = find(db, McpEndpoint, identity, lock=True)
    version(row, revision)
    if references(db, identity):
        raise HTTPException(409, '智能体仍引用该 MCP，请先移除绑定')
    event(db, account, 'MCP', row, 'DELETE')
    db.delete(row)
    commit(db)
    return result(None)


@router.post('/mcp/{identity}/test-connectivity')
@router.post('/mcp/{identity}/debug/tools')
async def capture(identity: int, revision: int = Query(ge=1), account=Depends(can_edit), db: Session = Depends(get_db)):
    row = find(db, McpEndpoint, identity)
    version(row, revision)
    url, secret, epoch = row.url, decrypt(row.secret_ciphertext) if row.secret_ciphertext else '', account.session_epoch
    db.commit()
    try:
        catalog = await discover(url, secret)
        digest, encoded = fingerprint(catalog), encode(catalog)
    except Exception:
        raise HTTPException(502, 'MCP 连接或工具采集失败，请检查地址、密钥及受支持的工具契约') from None
    lock_config(db, account, 'mcp:edit', expected_epoch=epoch)
    row = find(db, McpEndpoint, identity, lock=True)
    version(row, revision)
    if row.contract_hash != digest:
        row.approved_tools_json = '[]'  # New or changed contracts always require explicit approval.
        row.revision += 1
    row.catalog_json, row.contract_hash, row.tested_at_ms = encoded, digest, now_ms()
    event(db, account, 'MCP', row, 'CAPTURE')
    commit(db)
    return result(view(row))


@router.put('/mcp/{identity}/approved-tools')
def approve(identity: int, data: ToolApproval, account=Depends(can_edit), db: Session = Depends(get_db)):
    lock_config(db, account, 'mcp:edit')
    row = find(db, McpEndpoint, identity, lock=True)
    version(row, data.revision)
    readonly = {item['name'] for item in json.loads(row.catalog_json) if item['readOnly']}
    if len(set(data.toolNames)) != len(data.toolNames) or set(data.toolNames) - readonly:
        raise HTTPException(400, '只能批准已采集且标记为只读的工具，工具名不能重复')
    encoded = encode(sorted(data.toolNames))
    if row.approved_tools_json == encoded:
        db.rollback()
        return result(view(row))
    row.approved_tools_json = encoded
    row.revision += 1
    row.updated_at_ms = now_ms()
    event(db, account, 'MCP', row, 'APPROVE_TOOLS')
    commit(db)
    return result(view(row))


@router.get('/mcp/{identity}/calls')
def calls(identity: int, _account=Depends(can_view), db: Session = Depends(get_db)):
    rows = db.scalars(select(McpToolCall).where(McpToolCall.mcp_id == identity)
        .order_by(McpToolCall.started_at_ms.desc()).limit(100))
    return result([{'id': row.id, 'toolName': row.tool_name, 'revision': row.mcp_revision,
        'status': row.status, 'errorCode': row.error_code, 'sessionId': row.session_id,
        'startedAtMs': row.started_at_ms, 'finishedAtMs': row.finished_at_ms} for row in rows])
