"""Personal drafts are isolated from runtime; publication is atomic, versioned and retry-safe."""
import json
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .admin import result
from .admin_runtime import (AgentInput, agent_edit, agent_json, agent_values, agent_view,
    commit, event, find, lock_config, version)
from .customer import now_ms
from .db import get_db
from .mcp_runtime import encode
from .models import AgentDefinition, AgentDraft, AgentPublication, ModelDeployment

router = APIRouter(prefix='/api/aiconfig')


class DraftConfiguration(AgentInput):
    agentName: str = Field(default='', max_length=120)
    agentCode: str = Field(default='', max_length=80, pattern=r'^[a-zA-Z0-9_-]*$')
    modelId: int | None = Field(default=None, ge=1)


class DraftInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expectedVersion: int = Field(ge=0, le=2147483647)
    agentId: int | None = Field(default=None, ge=1)
    baseRevision: int | None = Field(default=None, ge=1, le=2147483647)
    configuration: DraftConfiguration


class PublishInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expectedVersion: int = Field(ge=1, le=2147483647)


def owned(db, identity, account, *, include_deleted=False):
    row = db.scalar(select(AgentDraft).where(AgentDraft.id == str(identity), AgentDraft.owner_id == account.id)
                    .with_for_update().execution_options(populate_existing=True))
    if not row or (row.deleted_at_ms is not None and not include_deleted):
        raise HTTPException(404, '草稿不存在')
    return row


def draft_json(row, include=True):
    return {'id': row.id, 'agentId': row.agent_id, 'baseRevision': row.base_revision,
        'title': row.title, 'version': row.version, 'updatedAtMs': row.updated_at_ms,
        'state': 'PUBLISHED' if row.published_at_ms is not None else 'DRAFT',
        'configuration': json.loads(row.configuration_json) if include else None}


@router.get('/agent-drafts')
def list_drafts(account=Depends(agent_edit), db: Session = Depends(get_db)):
    rows = db.scalars(select(AgentDraft).where(AgentDraft.owner_id == account.id,
        AgentDraft.published_at_ms.is_(None), AgentDraft.deleted_at_ms.is_(None))
        .order_by(AgentDraft.updated_at_ms.desc(), AgentDraft.id))
    return result([draft_json(row, False) for row in rows])


@router.get('/agent-drafts/{identity}')
def get_draft(identity: UUID, account=Depends(agent_edit), db: Session = Depends(get_db)):
    return result(draft_json(owned(db, identity, account)))


@router.put('/agent-drafts/{identity}')
def save_draft(identity: UUID, data: DraftInput, account=Depends(agent_edit), db: Session = Depends(get_db)):
    lock_config(db, account, 'agent:edit')
    if (data.agentId is None) != (data.baseRevision is None):
        raise HTTPException(400, '已有智能体草稿必须携带原配置版本')
    if data.agentId is not None:
        find(db, AgentDefinition, data.agentId, lock=True)
    try:
        configuration = encode(data.configuration.model_dump(exclude={'revision'}))
    except (ValueError, UnicodeError):
        raise HTTPException(400, '草稿配置包含无效内容或超过 60000 字节') from None
    title = data.configuration.agentName.strip() or '未命名智能体'
    if data.expectedVersion == 0:
        if db.scalar(select(AgentDraft.id).where(AgentDraft.id == str(identity)).with_for_update()):
            raise HTTPException(409, '草稿编号已被使用，请从我的草稿恢复或重新创建')
        count = db.scalar(select(func.count()).select_from(AgentDraft).where(AgentDraft.owner_id == account.id,
            AgentDraft.published_at_ms.is_(None), AgentDraft.deleted_at_ms.is_(None)))
        if count >= 50:
            raise HTTPException(400, '个人未发布草稿最多 50 份，请先整理现有草稿')
        row = AgentDraft(id=str(identity), owner_id=account.id, agent_id=data.agentId,
            base_revision=data.baseRevision, title=title, version=1, configuration_json=configuration,
            updated_at_ms=now_ms())
        db.add(row)
    else:
        row = owned(db, identity, account)
        if row.version != data.expectedVersion or row.published_at_ms is not None:
            raise HTTPException(409, '草稿已变化或已发布，请刷新后重试')
        if row.agent_id != data.agentId or row.base_revision != data.baseRevision:
            raise HTTPException(409, '草稿关联的智能体或原版本不能修改，请另建草稿')
        row.configuration_json, row.title, row.updated_at_ms = configuration, title, now_ms()
        row.version += 1
    commit(db)
    return result(draft_json(row))


@router.delete('/agent-drafts/{identity}')
def delete_draft(identity: UUID, expectedVersion: int = Query(ge=1, le=2147483647),
                 account=Depends(agent_edit), db: Session = Depends(get_db)):
    lock_config(db, account, 'agent:edit')
    row = owned(db, identity, account)
    if row.version != expectedVersion:
        raise HTTPException(409, '草稿已被修改，请刷新后重试')
    row.deleted_at_ms = now_ms()
    row.configuration_json, row.title = '{}', '已删除草稿'
    commit(db)
    return result(None)


def publication_json(row):
    return {'id': row.id, 'draftId': row.draft_id, 'draftVersion': row.draft_version,
        'agentId': row.agent_id, 'publishedRevision': row.agent_revision, 'actorId': row.actor_id,
        'publishedAtMs': row.created_at_ms, 'configuration': json.loads(row.snapshot_json)}


@router.post('/agent-drafts/{identity}/publish')
def publish(identity: UUID, data: PublishInput, account=Depends(agent_edit), db: Session = Depends(get_db)):
    selected = lock_config(db, account, 'agent:edit')
    draft = owned(db, identity, account, include_deleted=True)
    receipt = db.scalar(select(AgentPublication).where(AgentPublication.draft_id == draft.id,
        AgentPublication.draft_version == data.expectedVersion).with_for_update())
    if receipt:
        db.rollback()
        return result(publication_json(receipt))
    if draft.deleted_at_ms is not None:
        raise HTTPException(404, '草稿不存在')
    if draft.version != data.expectedVersion or draft.published_at_ms is not None:
        raise HTTPException(409, '草稿已变化或已发布，请刷新后重试')
    try:
        configuration = AgentInput.model_validate(json.loads(draft.configuration_json))
    except ValidationError:
        raise HTTPException(422, '草稿配置不完整，请填写名称、编码和模型后再发布') from None
    values = agent_values(db, configuration)  # Revalidate model and every MCP binding at publication time.
    same_code = select(AgentDefinition.id).where(AgentDefinition.agent_code == configuration.agentCode)
    if draft.agent_id is not None:
        same_code = same_code.where(AgentDefinition.id != draft.agent_id)
    if db.scalar(same_code.with_for_update()):
        raise HTTPException(409, '智能体编码已被使用，请修改草稿后重试')
    if draft.agent_id is None:
        row = AgentDefinition(**values, revision=1, created_at_ms=now_ms(), updated_at_ms=now_ms())
        db.add(row)
        db.flush()
    else:
        row = find(db, AgentDefinition, draft.agent_id, lock=True)
        version(row, draft.base_revision)
        if selected.default_agent_id == row.id and not configuration.status:
            raise HTTPException(409, '请先切换默认客服，再发布停用配置')
        for key, value in values.items():
            setattr(row, key, value)
        row.revision += 1
        row.updated_at_ms = now_ms()
    from .skill_runtime import replace_bindings
    replace_bindings(db, row)
    from .knowledge_runtime import replace_bindings as replace_knowledge
    replace_knowledge(db, row)
    snapshot = agent_json(row, selected, db.get(ModelDeployment, row.model_id))
    try:
        encoded = encode(snapshot)
    except ValueError:
        raise HTTPException(400, '发布配置快照过大，请缩减提示词或工具绑定') from None
    receipt = AgentPublication(draft_id=draft.id, draft_version=draft.version, actor_id=account.id,
        agent_id=row.id, agent_revision=row.revision, snapshot_json=encoded, created_at_ms=now_ms())
    draft.published_at_ms = now_ms()
    db.add(receipt)
    event(db, account, 'AGENT', row, 'PUBLISH_DRAFT')
    commit(db)
    return result(publication_json(receipt))


@router.get('/agent/{identity}/publications')
def publications(identity: int, _account=Depends(agent_view), db: Session = Depends(get_db)):
    rows = db.scalars(select(AgentPublication).where(AgentPublication.agent_id == identity)
        .order_by(AgentPublication.id.desc()).limit(100))
    return result([publication_json(row) for row in rows])
