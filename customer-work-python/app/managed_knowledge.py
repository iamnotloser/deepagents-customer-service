"""Local PUSH knowledge ingestion and publication to the customer search copy."""
import hashlib
import json
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .admin import require_permission, result
from .customer import now_ms
from .db import get_db
from .models import (AdminAccount, ManagedKnowledgeBase, ManagedKnowledgeDocument,
                     ManagedKnowledgeProjection, ManagedKnowledgeProjectionDocument, ManagedKnowledgeRevision,
                     ManagedKnowledgeSource, ManagedKnowledgeSyncRun, ManagedKnowledgeVersion,
                     ManagedKnowledgeVersionDocument)

MAX_PREVIEW_CHARS = 4000

router = APIRouter(prefix='/api/ops/managed-knowledge')
can_view = require_permission('knowledge-base:view', '没有知识库查看权限')
can_edit = require_permission('knowledge-base:edit', '没有知识库管理权限')
can_sync = require_permission('knowledge-base:source-sync', '没有知识源同步权限')
MAX_DOCUMENTS = 1000
MAX_CONTENT_BYTES = 10_000_000
MAX_ACTIVE_DOCUMENTS = 10000


class Acl(BaseModel):
    mode: Literal['PUBLIC', 'RESTRICTED'] = 'PUBLIC'
    allowedSubjectTypes: list[Literal['USER', 'ADMIN_USER', 'IP', 'API_KEY']] = Field(default_factory=list, max_length=4)
    allowedSubjectIds: list[str] = Field(default_factory=list, max_length=100)
    allowedChannels: list[str] = Field(default_factory=list, max_length=100)


class BaseCreate(BaseModel):
    requestId: UUID
    name: str = Field(min_length=1, max_length=128)


class StatusUpdate(BaseModel):
    expectedRevision: int = Field(ge=1)
    status: Literal[0,1]


class SourceCreate(BaseModel):
    requestId: UUID
    sourceCode: str = Field(min_length=1, max_length=128, pattern=r'^[A-Za-z0-9][A-Za-z0-9._-]*$')
    sourceName: str = Field(min_length=1, max_length=128)
    status: Literal[0, 1] = 1
    freshnessSlaMinutes: int = Field(default=1440, ge=1, le=525600)
    qualityThreshold: Decimal = Field(default=Decimal('0.8000'), ge=0, le=1, max_digits=5, decimal_places=4)
    defaultAcl: Acl = Field(default_factory=Acl)


class Change(BaseModel):
    operation: Literal['UPSERT', 'DELETE']
    externalId: str = Field(min_length=1, max_length=512)
    sourceVersion: str | None = Field(default=None, max_length=255)
    title: str | None = Field(default=None, max_length=512)
    sourceUri: str | None = Field(default=None, max_length=2048)
    content: str | None = Field(default=None, max_length=1_000_000)
    sourceUpdatedAt: datetime | None = None
    acl: Acl | None = None


class Sync(BaseModel):
    requestId: str = Field(min_length=1, max_length=128)
    expectedCheckpoint: str | None = Field(default=None, max_length=512)
    checkpoint: str = Field(min_length=1, max_length=512)
    fullSnapshot: bool = False
    expectedDocumentCount: int | None = Field(default=None, ge=0, le=MAX_ACTIVE_DOCUMENTS)
    documents: list[Change] = Field(max_length=MAX_DOCUMENTS)


def digest(value: str) -> str:
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def canonical(value) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(',', ':'))


def clean(value: str | None, *, required: bool = False) -> str | None:
    text = (value or '').strip()
    if required and not text:
        raise HTTPException(400, '必填内容不能为空')
    try:
        text.encode('utf-8')
    except UnicodeEncodeError:
        raise HTTPException(400, '内容包含无效字符') from None
    return text or None


def clean_acl(acl: Acl) -> dict:
    types = sorted(set(acl.allowedSubjectTypes))
    ids = sorted(set(clean(item, required=True) for item in acl.allowedSubjectIds))
    channels = sorted(set(clean(item, required=True) for item in acl.allowedChannels))
    if any(len(item) > 128 for item in [*ids, *channels]):
        raise HTTPException(400, 'ACL 主体或渠道过长')
    if acl.mode == 'RESTRICTED' and not (types or ids or channels):
        raise HTTPException(400, '受限 ACL 至少需要一个限制条件')
    if acl.mode == 'PUBLIC' and (types or ids or channels):
        raise HTTPException(400, '公开 ACL 不能包含限制条件')
    return {'mode': acl.mode, 'allowedSubjectTypes': types, 'allowedSubjectIds': ids, 'allowedChannels': channels}


def lock_account(db: Session, account: AdminAccount, permission: str) -> AdminAccount:
    from .admin_runtime import lock_config
    lock_config(db,account,permission)
    return db.get(AdminAccount,account.id)


def lock_base(db: Session, base_id: int) -> ManagedKnowledgeBase:
    base = db.scalar(select(ManagedKnowledgeBase).where(ManagedKnowledgeBase.id == base_id).with_for_update()
        .execution_options(populate_existing=True))
    if not base:
        raise HTTPException(404, '知识库不存在')
    return base


def base_view(item: ManagedKnowledgeBase) -> dict:
    return {'id': item.id, 'name': item.name, 'status': item.status, 'revision': item.revision,
            'createdAtMs': item.created_at_ms, 'updatedAtMs': item.updated_at_ms}


def source_view(item: ManagedKnowledgeSource) -> dict:
    return {'id': item.id, 'knowledgeBaseId': item.base_id, 'sourceCode': item.code, 'sourceName': item.name,
            'sourceType': 'PUSH', 'status': item.status, 'defaultAcl': json.loads(item.acl_json),
            'freshnessSlaMinutes': item.freshness_sla_minutes, 'qualityThreshold': format(item.quality_threshold, '.4f'),
            'currentCheckpoint': item.checkpoint, 'lastSuccessfulSyncAtMs': item.last_success_at_ms,
            'revision': item.revision}


def run_view(item: ManagedKnowledgeSyncRun, version: ManagedKnowledgeVersion, published: bool = False) -> dict:
    return {'id': item.id, 'sourceId': item.source_id, 'requestId': item.request_id,
            'syncMode': 'FULL' if item.full_snapshot else 'INCREMENTAL', 'status': 'SUCCEEDED',
            'checkpointBefore': item.checkpoint_before, 'checkpointAfter': item.checkpoint_after,
            'receivedCount': item.received_count, 'upsertedCount': item.upserted_count,
            'deletedCount': item.deleted_count, 'unchangedCount': item.unchanged_count,
            'activeDocumentCount': item.active_document_count, 'duplicateContentCount': item.duplicate_content_count,
            'qualityScore': str(item.quality_score), 'knowledgeBaseVersionId': item.version_id,
            'snapshotHash': version.snapshot_hash, 'published': published, 'createdAtMs': item.created_at_ms}


def projection_view(item: ManagedKnowledgeProjection, version: ManagedKnowledgeVersion | None) -> dict:
    return {'id': item.id, 'baseId': item.base_id, 'versionId': item.version_id,
            'versionNo': version.version_no if version else None,
            'projectedDocumentCount': item.projected_document_count,
            'skippedDocumentCount': item.skipped_document_count, 'projectedBy': item.projected_by,
            'projectedAtMs': item.projected_at_ms, 'revision': item.revision}


def is_public_revision(revision: ManagedKnowledgeRevision | None) -> bool:
    if not revision or revision.operation != 'UPSERT' or revision.content is None:
        return False
    try:
        return json.loads(revision.acl_json).get('mode') == 'PUBLIC'
    except (ValueError, AttributeError):
        return False


def projectable(document: ManagedKnowledgeDocument, source: ManagedKnowledgeSource,
                revision: ManagedKnowledgeRevision, current: ManagedKnowledgeRevision | None) -> bool:
    # 只在快照修订与当前修订都仍为公开可用时才投影到客服检索副本。
    return (source.status == 1 and not document.deleted and is_public_revision(revision)
            and is_public_revision(current))


def version_rows(db: Session, base_id: int, version_id: int, *, lock=False) -> tuple[ManagedKnowledgeVersion, list]:
    query=select(ManagedKnowledgeVersion).where(ManagedKnowledgeVersion.id==version_id,ManagedKnowledgeVersion.base_id==base_id)
    version=db.scalar(query.with_for_update() if lock else query)
    if not version:
        raise HTTPException(404, '知识库版本不存在')
    query = (select(ManagedKnowledgeVersionDocument, ManagedKnowledgeDocument,
                             ManagedKnowledgeSource, ManagedKnowledgeRevision)
        .join(ManagedKnowledgeDocument, ManagedKnowledgeDocument.id == ManagedKnowledgeVersionDocument.document_id)
        .join(ManagedKnowledgeSource, ManagedKnowledgeSource.id == ManagedKnowledgeDocument.source_id)
        .join(ManagedKnowledgeRevision, ManagedKnowledgeRevision.id == ManagedKnowledgeVersionDocument.revision_id)
        .where(ManagedKnowledgeVersionDocument.version_id == version.id, ManagedKnowledgeSource.base_id == base_id)
        .order_by(ManagedKnowledgeSource.id, ManagedKnowledgeDocument.external_key))
    rows=db.execute(query.with_for_update().execution_options(populate_existing=True) if lock else query).all()
    return version, rows


def row_current_revision(db: Session, document: ManagedKnowledgeDocument, *, lock=False) -> ManagedKnowledgeRevision | None:
    if not document.current_revision_id: return None
    query=select(ManagedKnowledgeRevision).where(ManagedKnowledgeRevision.id==document.current_revision_id)
    return db.scalar(query.with_for_update().execution_options(populate_existing=True) if lock else query)


def row_projectable(db: Session, document: ManagedKnowledgeDocument, source: ManagedKnowledgeSource,
                    revision: ManagedKnowledgeRevision, *, lock=False) -> bool:
    return projectable(document, source, revision, row_current_revision(db, document,lock=lock))


@router.post('/bases')
def create_base(data: BaseCreate, account: AdminAccount = Depends(can_edit), db: Session = Depends(get_db)):
    account = lock_account(db, account, 'knowledge-base:edit')
    name = clean(data.name, required=True)
    key = digest(canonical(['base', account.id, str(data.requestId)]))
    payload_hash = digest(canonical({'name': name}))
    existing = db.scalar(select(ManagedKnowledgeBase).where(ManagedKnowledgeBase.creation_key == key).with_for_update())
    if existing:
        if existing.creation_hash != payload_hash:
            raise HTTPException(409, '请求编号已用于其他知识库')
        return result(base_view(existing))
    timestamp = now_ms()
    item = ManagedKnowledgeBase(name=name, status=1, creation_key=key, creation_hash=payload_hash,
                                revision=1, created_at_ms=timestamp, updated_at_ms=timestamp)
    db.add(item)
    db.commit()
    return result(base_view(item))


@router.get('/bases')
def list_bases(_account: AdminAccount = Depends(can_view), db: Session = Depends(get_db)):
    return result([base_view(item) for item in db.scalars(select(ManagedKnowledgeBase).order_by(ManagedKnowledgeBase.id)).all()])


@router.patch('/bases/{base_id}/status')
def set_base_status(base_id:int,data:StatusUpdate,account:AdminAccount=Depends(can_edit),db:Session=Depends(get_db)):
    lock_account(db,account,'knowledge-base:edit')
    base=lock_base(db,base_id)
    if base.revision!=data.expectedRevision:
        raise HTTPException(409,'知识库已变化，请刷新后重试')
    base.status=data.status; base.revision+=1; base.updated_at_ms=now_ms()
    db.commit()
    return result(base_view(base))


@router.patch('/bases/{base_id}/sources/{source_id}/status')
def set_source_status(base_id:int,source_id:int,data:StatusUpdate,account:AdminAccount=Depends(can_edit),db:Session=Depends(get_db)):
    lock_account(db,account,'knowledge-base:edit')
    base=lock_base(db,base_id)
    source=db.scalar(select(ManagedKnowledgeSource).where(ManagedKnowledgeSource.id==source_id,
        ManagedKnowledgeSource.base_id==base_id).with_for_update().execution_options(populate_existing=True))
    if not source: raise HTTPException(404,'知识源不存在')
    if source.revision!=data.expectedRevision:
        raise HTTPException(409,'知识源已变化，请刷新后重试')
    source.status=data.status; source.revision+=1; source.updated_at_ms=now_ms()
    base.revision+=1; base.updated_at_ms=source.updated_at_ms
    db.commit()
    return result(source_view(source))


@router.post('/bases/{base_id}/sources')
def create_source(base_id: int, data: SourceCreate, account: AdminAccount = Depends(can_edit), db: Session = Depends(get_db)):
    account = lock_account(db, account, 'knowledge-base:edit')
    base = lock_base(db, base_id)
    if base.status != 1:
        raise HTTPException(409, '知识库已停用')
    name = clean(data.sourceName, required=True)
    acl = clean_acl(data.defaultAcl)
    values = {'code': data.sourceCode, 'name': name, 'status': data.status, 'acl': acl,
              'freshness': data.freshnessSlaMinutes, 'quality': str(data.qualityThreshold)}
    key = digest(canonical(['source', account.id, base_id, str(data.requestId)]))
    payload_hash = digest(canonical(values))
    existing = db.scalar(select(ManagedKnowledgeSource).where(ManagedKnowledgeSource.creation_key == key).with_for_update())
    if existing:
        if existing.creation_hash != payload_hash:
            raise HTTPException(409, '请求编号已用于其他知识源')
        return result(source_view(existing))
    timestamp = now_ms()
    item = ManagedKnowledgeSource(base_id=base_id, code=data.sourceCode, name=name, status=data.status,
        creation_key=key, creation_hash=payload_hash, acl_json=canonical(acl), freshness_sla_minutes=data.freshnessSlaMinutes,
        quality_threshold=data.qualityThreshold, revision=1, created_at_ms=timestamp, updated_at_ms=timestamp)
    db.add(item)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, '知识源编号已存在') from None
    return result(source_view(item))


@router.get('/bases/{base_id}/sources')
def list_sources(base_id: int, _account: AdminAccount = Depends(can_view), db: Session = Depends(get_db)):
    if not db.get(ManagedKnowledgeBase, base_id):
        raise HTTPException(404, '知识库不存在')
    items = db.scalars(select(ManagedKnowledgeSource).where(ManagedKnowledgeSource.base_id == base_id)
                       .order_by(ManagedKnowledgeSource.id)).all()
    return result([source_view(item) for item in items])


def prepare_sync(data: Sync, default_acl: Acl) -> tuple[dict, list[dict]]:
    request_id = clean(data.requestId, required=True)
    before = clean(data.expectedCheckpoint)
    after = clean(data.checkpoint, required=True)
    if before == after:
        raise HTTPException(400, 'checkpoint 必须向前推进')
    changes = []
    seen = set()
    total_bytes = 0
    for change in data.documents:
        external_id = clean(change.externalId, required=True)
        if external_id in seen:
            raise HTTPException(400, '同一批次不能重复文档编号')
        seen.add(external_id)
        if data.fullSnapshot and change.operation == 'DELETE':
            raise HTTPException(400, '全量同步只接受 UPSERT')
        title = clean(change.title)
        uri = clean(change.sourceUri)
        source_version = clean(change.sourceVersion)
        acl = clean_acl(change.acl or default_acl)
        content = change.content
        if change.operation == 'UPSERT':
            if not title or not content or not content.strip():
                raise HTTPException(400, '文档标题和内容不能为空')
            try:
                total_bytes += len(content.encode('utf-8'))
            except UnicodeEncodeError:
                raise HTTPException(400, '文档包含无效字符') from None
        else:
            content = None
        if total_bytes > MAX_CONTENT_BYTES:
            raise HTTPException(400, '单次同步文档内容超过大小限制')
        changes.append({'operation': change.operation, 'externalId': external_id, 'title': title,
                        'sourceUri': uri, 'sourceVersion': source_version, 'content': content,
                        'sourceUpdatedAt': change.sourceUpdatedAt.isoformat() if change.sourceUpdatedAt else None,
                        'acl': acl})
    normalized = {'requestId': request_id, 'expectedCheckpoint': before, 'checkpoint': after,
                  'fullSnapshot': data.fullSnapshot, 'expectedDocumentCount': data.expectedDocumentCount,
                  'documents': changes}
    return normalized, changes


def add_revision(db: Session, document: ManagedKnowledgeDocument, change: dict) -> None:
    previous = row_current_revision(db,document,lock=True)
    deleted = change['operation'] == 'DELETE'
    revision = ManagedKnowledgeRevision(document_id=document.id, parent_revision_id=document.current_revision_id,
        operation=change['operation'], title=(previous.title if deleted and previous else change['title']),
        content=None if deleted else change['content'], content_hash=None if deleted else digest(change['content']),
        source_uri=(previous.source_uri if deleted and previous else change['sourceUri']),
        source_version=change['sourceVersion'], source_updated_at=change['sourceUpdatedAt'],
        acl_json=(previous.acl_json if deleted and previous else canonical(change['acl'])), created_at_ms=now_ms())
    db.add(revision)
    db.flush()
    document.current_revision_id = revision.id
    document.deleted = deleted


def matches_revision(revision: ManagedKnowledgeRevision | None, change: dict) -> bool:
    return bool(revision and revision.operation == 'UPSERT' and
        (revision.title, revision.content_hash, revision.source_uri, revision.source_version,
         revision.source_updated_at, revision.acl_json) ==
        (change['title'], digest(change['content']), change['sourceUri'], change['sourceVersion'],
         change['sourceUpdatedAt'], canonical(change['acl'])))


def active_rows(db: Session, base_id: int) -> list:
    rows = db.execute(select(ManagedKnowledgeDocument, ManagedKnowledgeSource, ManagedKnowledgeRevision)
        .join(ManagedKnowledgeSource, ManagedKnowledgeSource.id == ManagedKnowledgeDocument.source_id)
        .join(ManagedKnowledgeRevision, ManagedKnowledgeRevision.id == ManagedKnowledgeDocument.current_revision_id)
        .where(ManagedKnowledgeSource.base_id == base_id, ManagedKnowledgeDocument.deleted.is_(False))
        .order_by(ManagedKnowledgeSource.id, ManagedKnowledgeDocument.external_key).limit(MAX_ACTIVE_DOCUMENTS + 1)
        .with_for_update().execution_options(populate_existing=True)).all()
    identities = db.scalars(select(ManagedKnowledgeDocument.id)
        .join(ManagedKnowledgeSource, ManagedKnowledgeSource.id == ManagedKnowledgeDocument.source_id)
        .where(ManagedKnowledgeSource.base_id == base_id, ManagedKnowledgeDocument.deleted.is_(False))
        .limit(MAX_ACTIVE_DOCUMENTS+1).with_for_update()).all()
    count=len(identities)
    if count > MAX_ACTIVE_DOCUMENTS:
        raise HTTPException(400, '知识库文档数量超过当前上限')
    if count != len(rows):
        raise HTTPException(409, '知识文档版本不完整，无法创建快照')
    if any(revision.document_id != document.id or revision.operation != 'UPSERT' for document, _, revision in rows):
        raise HTTPException(409, '知识文档版本不一致，无法创建快照')
    return rows


@router.post('/bases/{base_id}/sources/{source_id}/sync')
def sync(base_id: int, source_id: int, data: Sync, account: AdminAccount = Depends(can_sync),
         db: Session = Depends(get_db)):
    lock_account(db, account, 'knowledge-base:source-sync')
    base = lock_base(db, base_id)
    source = db.scalar(select(ManagedKnowledgeSource).where(ManagedKnowledgeSource.id == source_id,
        ManagedKnowledgeSource.base_id == base_id).with_for_update())
    if not source:
        raise HTTPException(404, '知识源不存在')
    request_id = clean(data.requestId, required=True)
    payload_hash = digest(canonical(data.model_dump(mode='json')))
    request_key = digest(request_id)
    existing = db.scalar(select(ManagedKnowledgeSyncRun).where(ManagedKnowledgeSyncRun.source_id == source_id,
                                                                 ManagedKnowledgeSyncRun.request_key == request_key).with_for_update())
    if existing:
        if existing.request_id != request_id or existing.payload_hash != payload_hash:
            raise HTTPException(409, '请求编号已用于其他同步内容')
        version = db.scalar(select(ManagedKnowledgeVersion).where(ManagedKnowledgeVersion.id==existing.version_id).with_for_update())
        if not version or version.base_id != base_id:
            raise HTTPException(409, '同步记录对应的版本不存在')
        return result(run_view(existing, version))
    try:
        default_acl = Acl.model_validate_json(source.acl_json)
        clean_acl(default_acl)
        normalized, changes = prepare_sync(data, default_acl)
    except ValueError:
        raise HTTPException(409, '知识源 ACL 配置无效') from None
    if base.status != 1 or source.status != 1:
        raise HTTPException(409, '知识库或知识源已停用')
    if (source.checkpoint or None) != normalized['expectedCheckpoint']:
        raise HTTPException(409, '检查点已变化，请刷新后重试')
    current = db.scalars(select(ManagedKnowledgeDocument).where(ManagedKnowledgeDocument.source_id == source_id)
        .with_for_update().execution_options(populate_existing=True)).all()
    if len(current) > MAX_ACTIVE_DOCUMENTS:
        raise HTTPException(400, '知识源文档数量超过当前上限')
    by_key = {item.external_key: item for item in current}
    present = set()
    upserted = deleted = unchanged = 0
    for change in changes:
        key = digest(change['externalId'])
        present.add(key)
        document = by_key.get(key)
        if document and document.external_id != change['externalId']:
            raise HTTPException(409, '文档编号冲突')
        if change['operation'] == 'DELETE':
            if not document or document.deleted:
                unchanged += 1
                continue
            add_revision(db, document, change)
            deleted += 1
        else:
            previous = row_current_revision(db,document,lock=True) if document else None
            if document and not document.deleted and matches_revision(previous, change):
                unchanged += 1
                continue
            if document is None:
                document = ManagedKnowledgeDocument(source_id=source_id, external_id=change['externalId'],
                                                    external_key=key, deleted=False)
                db.add(document)
                db.flush()
                by_key[key] = document
            add_revision(db, document, change)
            upserted += 1
    if data.fullSnapshot:
        for document in current:
            if not document.deleted and document.external_key not in present:
                add_revision(db, document, {'operation': 'DELETE', 'title': None, 'content': None,
                    'sourceUri': None, 'sourceVersion': None, 'sourceUpdatedAt': None, 'acl': clean_acl(default_acl)})
                deleted += 1
    db.flush()
    rows = active_rows(db, base_id)
    source_rows = [revision for _, owner, revision in rows if owner.id == source_id]
    active_count = len(source_rows)
    duplicate_count = active_count - len({revision.content_hash for revision in source_rows})
    uniqueness = Decimal(1) if not active_count else Decimal(active_count - duplicate_count) / Decimal(active_count)
    expected = data.expectedDocumentCount
    coverage = Decimal(1) if not expected else min(Decimal(1), Decimal(active_count) / Decimal(expected))
    score = min(uniqueness, coverage).quantize(Decimal('0.0001'), rounding=ROUND_HALF_UP)
    if score < source.quality_threshold:
        db.rollback()
        raise HTTPException(400, '同步未通过质量门槛，原有文档和检查点未改变')
    snapshot = [{'sourceId': owner.id, 'externalId': document.external_id, 'title': revision.title,
                 'contentHash': revision.content_hash, 'sourceUri': revision.source_uri,
                 'sourceVersion': revision.source_version, 'sourceUpdatedAt': revision.source_updated_at,
                 'acl': json.loads(revision.acl_json)} for document, owner, revision in rows]
    next_number = (db.scalar(select(ManagedKnowledgeVersion.version_no).where(ManagedKnowledgeVersion.base_id==base_id)
        .order_by(ManagedKnowledgeVersion.version_no.desc()).limit(1).with_for_update()) or 0)+1
    timestamp = now_ms()
    version = ManagedKnowledgeVersion(base_id=base_id, version_no=next_number,
                                      snapshot_hash=digest(canonical(snapshot)), document_count=len(rows), created_at_ms=timestamp)
    db.add(version)
    db.flush()
    db.add_all([ManagedKnowledgeVersionDocument(version_id=version.id, document_id=document.id, revision_id=revision.id)
                for document, _, revision in rows])
    run = ManagedKnowledgeSyncRun(source_id=source_id, request_id=normalized['requestId'], request_key=request_key,
        payload_hash=payload_hash, checkpoint_before=source.checkpoint, checkpoint_after=normalized['checkpoint'],
        full_snapshot=data.fullSnapshot, received_count=len(changes), upserted_count=upserted, deleted_count=deleted,
        unchanged_count=unchanged, active_document_count=active_count, duplicate_content_count=duplicate_count,
        quality_score=score, version_id=version.id, created_at_ms=timestamp)
    db.add(run)
    source.checkpoint = normalized['checkpoint']
    source.revision += 1
    source.updated_at_ms = timestamp
    source.last_success_at_ms = timestamp
    base.revision += 1
    base.updated_at_ms = timestamp
    db.commit()
    return result(run_view(run, version))


@router.get('/bases/{base_id}/versions')
def versions(base_id: int, _account: AdminAccount = Depends(can_view), db: Session = Depends(get_db)):
    from .knowledge_vectors import index_options
    if not db.get(ManagedKnowledgeBase, base_id):
        raise HTTPException(404, '知识库不存在')
    projection = db.scalar(select(ManagedKnowledgeProjection).where(ManagedKnowledgeProjection.base_id == base_id))
    published_id = projection.version_id if projection else None
    rows = db.scalars(select(ManagedKnowledgeVersion).where(ManagedKnowledgeVersion.base_id == base_id)
                      .order_by(ManagedKnowledgeVersion.version_no.desc()).limit(100)).all()
    indexes,mode=index_options(db,[item.id for item in rows])
    return result([{'id': item.id, 'versionNo': item.version_no, 'documentCount': item.document_count,
                    'snapshotHash': item.snapshot_hash, 'createdAtMs': item.created_at_ms,
                    'published': item.id == published_id,'retrievalMode':mode,'vectorIndex':indexes.get(item.id)} for item in rows])


@router.get('/bases/{base_id}/sources/{source_id}/runs')
def runs(base_id: int, source_id: int, _account: AdminAccount = Depends(can_view), db: Session = Depends(get_db)):
    source = db.scalar(select(ManagedKnowledgeSource).where(ManagedKnowledgeSource.id == source_id,
                                                             ManagedKnowledgeSource.base_id == base_id))
    if not source:
        raise HTTPException(404, '知识源不存在')
    projection = db.scalar(select(ManagedKnowledgeProjection).where(ManagedKnowledgeProjection.base_id == base_id))
    published_id = projection.version_id if projection else None
    rows = db.execute(select(ManagedKnowledgeSyncRun, ManagedKnowledgeVersion)
        .join(ManagedKnowledgeVersion, ManagedKnowledgeVersion.id == ManagedKnowledgeSyncRun.version_id)
        .where(ManagedKnowledgeSyncRun.source_id == source_id).order_by(ManagedKnowledgeSyncRun.id.desc()).limit(100)).all()
    return result([run_view(run, version, version.id == published_id) for run, version in rows])


@router.get('/bases/{base_id}/versions/{version_id}/publish-check')
def publish_check(base_id: int, version_id: int, _account: AdminAccount = Depends(can_view),
                  db: Session = Depends(get_db)):
    if not db.get(ManagedKnowledgeBase, base_id):
        raise HTTPException(404, '知识库不存在')
    version, rows = version_rows(db, base_id, version_id)
    searchable = sum(1 for _, document, source, revision in rows
                     if row_projectable(db, document, source, revision))
    return result({'versionId': version.id, 'versionNo': version.version_no,
                   'searchableDocumentCount': searchable, 'skippedDocumentCount': len(rows) - searchable,
                   'ready': searchable > 0})


@router.post('/bases/{base_id}/versions/{version_id}/publish')
def publish(base_id: int, version_id: int, account: AdminAccount = Depends(can_edit),
            db: Session = Depends(get_db)):
    account = lock_account(db, account, 'knowledge-base:edit')
    base = lock_base(db, base_id)
    if base.status != 1:
        raise HTTPException(409, '知识库已停用')
    version, rows = version_rows(db, base_id, version_id,lock=True)
    selected = []
    for _, document, source, revision in rows:
        if row_projectable(db, document, source, revision,lock=True):
            selected.append((document, source, revision))
    timestamp = now_ms()
    projection = db.scalar(select(ManagedKnowledgeProjection)
                           .where(ManagedKnowledgeProjection.base_id == base_id).with_for_update())
    if projection is None:
        projection = ManagedKnowledgeProjection(base_id=base_id, version_id=version.id,
            projected_document_count=len(selected), skipped_document_count=len(rows) - len(selected),
            projected_by=account.id, projected_at_ms=timestamp, revision=1)
        db.add(projection)
        db.flush()
    else:
        projection.version_id = version.id
        projection.projected_document_count = len(selected)
        projection.skipped_document_count = len(rows) - len(selected)
        projection.projected_by = account.id
        projection.projected_at_ms = timestamp
        projection.revision += 1
        db.execute(delete(ManagedKnowledgeProjectionDocument)
                   .where(ManagedKnowledgeProjectionDocument.projection_id == projection.id))
    db.add_all([ManagedKnowledgeProjectionDocument(projection_id=projection.id, source_id=source.id,
        external_id=document.external_id, revision_id=revision.id, title=revision.title or document.external_id,
        content=revision.content, content_hash=revision.content_hash, source_name=source.name)
        for document, source, revision in selected])
    db.commit()
    return result(projection_view(projection, version))


@router.get('/bases/{base_id}/projections')
def projections(base_id: int, _account: AdminAccount = Depends(can_view), db: Session = Depends(get_db)):
    if not db.get(ManagedKnowledgeBase, base_id):
        raise HTTPException(404, '知识库不存在')
    projection = db.scalar(select(ManagedKnowledgeProjection).where(ManagedKnowledgeProjection.base_id == base_id))
    if not projection:
        return result([])
    return result([projection_view(projection, db.get(ManagedKnowledgeVersion, projection.version_id))])


@router.get('/bases/{base_id}/versions/{version_id}/documents')
def version_documents(base_id: int, version_id: int, pageNum: int = Query(default=1, ge=1),
                      pageSize: int = Query(default=20, ge=1, le=100),
                      _account: AdminAccount = Depends(can_view), db: Session = Depends(get_db)):
    if not db.get(ManagedKnowledgeBase, base_id):
        raise HTTPException(404, '知识库不存在')
    _, rows = version_rows(db, base_id, version_id)
    start = (pageNum - 1) * pageSize
    page_rows = rows[start:start + pageSize]
    items = []
    for link, document, source, revision in page_rows:
        try:
            acl_mode = json.loads(revision.acl_json).get('mode')
        except (ValueError, AttributeError):
            acl_mode = None
        items.append({'documentId': document.id, 'sourceId': source.id, 'externalId': document.external_id,
                      'revisionId': revision.id, 'operation': revision.operation, 'title': revision.title,
                      'contentHash': revision.content_hash, 'sourceUri': revision.source_uri,
                      'sourceVersion': revision.source_version, 'aclMode': acl_mode,
                      'projectable': row_projectable(db, document, source, revision)})
    return result({'pageNum': pageNum, 'pageSize': pageSize, 'total': len(rows), 'list': items})


@router.get('/bases/{base_id}/versions/{version_id}/documents/{revision_id}/preview')
def preview_document(base_id: int, version_id: int, revision_id: int,
                     _account: AdminAccount = Depends(can_view), db: Session = Depends(get_db)):
    if not db.get(ManagedKnowledgeBase, base_id):
        raise HTTPException(404, '知识库不存在')
    version, rows = version_rows(db, base_id, version_id)
    for _, document, source, revision in rows:
        if revision.id == revision_id:
            content = revision.content or ''
            return result({'versionId': version.id, 'revisionId': revision.id, 'documentId': document.id,
                'sourceId': source.id, 'externalId': document.external_id, 'title': revision.title or '',
                'content': content[:MAX_PREVIEW_CHARS], 'truncated': len(content) > MAX_PREVIEW_CHARS,
                'sourceVersion': revision.source_version, 'sourceUri': revision.source_uri,
                'aclMode': json.loads(revision.acl_json).get('mode') if revision.acl_json else None,
                'projectable': row_projectable(db, document, source, revision)})
    raise HTTPException(404, '版本中没有该文档修订')
