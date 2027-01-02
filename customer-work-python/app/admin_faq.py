"""Local FAQ management; edits immediately affect the demonstration customer agent."""
import hashlib
import json
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .admin import require_permission, result
from .customer import now_ms
from .db import get_db
from .models import AdminAccount, FaqChangeEvent, Knowledge

router = APIRouter(prefix='/api/ops/local-faq')
can_view = require_permission('local-faq:view', '没有 FAQ 查看权限')
can_edit = require_permission('local-faq:edit', '没有 FAQ 管理权限')


def lock_editing_account(db: Session, account: AdminAccount) -> AdminAccount:
    from .admin_runtime import lock_config
    lock_config(db,account,'local-faq:edit')
    return db.get(AdminAccount,account.id)


class FaqInput(BaseModel):
    question: str = Field(min_length=1, max_length=300)
    answer: str = Field(min_length=1, max_length=20000)
    keywords: str | None = Field(default=None, max_length=255)
    source: str | None = Field(default=None, max_length=255)
    enabled: bool = False


class CreateFaq(FaqInput):
    requestId: UUID


class UpdateFaq(FaqInput):
    revision: int = Field(ge=1)


def normalize(data: FaqInput) -> dict:
    value = {'question': data.question.strip(), 'answer': data.answer.strip(),
             'keywords': (data.keywords or '').strip() or None, 'source': (data.source or '').strip() or None,
             'enabled': data.enabled}
    if not value['question'] or not value['answer']:
        raise HTTPException(400, '问题和答案不能为空')
    try:
        for key in ('question', 'answer', 'keywords', 'source'):
            if value[key] is not None:
                encoded = value[key].encode('utf-8')
                if key == 'answer' and len(encoded) > 60000:
                    raise HTTPException(400, '答案字节数过长')
    except UnicodeEncodeError:
        raise HTTPException(400, '内容包含无效字符') from None
    return value


def view(item: Knowledge) -> dict:
    return {'id': item.id, 'question': item.question, 'answer': item.answer, 'keywords': item.keywords,
            'source': item.source, 'enabled': item.enabled, 'revision': item.revision,
            'updatedAtMs': item.updated_at_ms}


@router.get('')
def page(keyword: str = Query(default='', max_length=300), pageNum: int = Query(default=1, ge=1),
         pageSize: int = Query(default=10, ge=1, le=100),
         _account: AdminAccount = Depends(can_view), db: Session = Depends(get_db)):
    conditions = [Knowledge.deleted_at_ms.is_(None)]
    if keyword.strip():
        try:
            keyword.encode('utf-8')
        except UnicodeEncodeError:
            raise HTTPException(400, '搜索内容包含无效字符') from None
        conditions.append(or_(Knowledge.question.contains(keyword.strip(), autoescape=True),
                              Knowledge.keywords.contains(keyword.strip(), autoescape=True)))
    total = db.scalar(select(func.count()).select_from(Knowledge).where(*conditions))
    rows = db.scalars(select(Knowledge).where(*conditions).order_by(Knowledge.id.desc())
                      .offset((pageNum - 1) * pageSize).limit(pageSize)).all()
    return result({'pageNum': pageNum, 'pageSize': pageSize, 'total': total, 'list': [view(row) for row in rows]})


@router.post('')
def create(data: CreateFaq, account: AdminAccount = Depends(can_edit), db: Session = Depends(get_db)):
    account = lock_editing_account(db, account)
    values = normalize(data)
    creation_key = str(uuid5(NAMESPACE_URL, json.dumps(['faq-create', account.id, str(data.requestId)])))
    digest = hashlib.sha256(json.dumps(values, ensure_ascii=True, sort_keys=True).encode()).hexdigest()
    def existing():
        item = db.scalar(select(Knowledge).where(Knowledge.creation_key == creation_key).with_for_update())
        if item and (item.creation_hash != digest or item.deleted_at_ms is not None):
            raise HTTPException(409, '请求编号已用于其他或已删除的 FAQ')
        return item
    item = existing()
    if item:
        return result(view(item))
    item = Knowledge(**values, revision=1, updated_at_ms=now_ms(), creation_key=creation_key, creation_hash=digest)
    db.add(item)
    try:
        db.flush()
        from .faq_versions import snapshot
        snapshot(db,item)
        db.add(FaqChangeEvent(faq_id=item.id, actor_id=account.id, action='CREATE', revision=1, created_at_ms=now_ms()))
        db.commit()
    except IntegrityError:
        db.rollback()
        item = existing()
        if item:
            return result(view(item))
        raise
    return result(view(item))


@router.put('/{faq_id}')
def edit(faq_id: int, data: UpdateFaq, account: AdminAccount = Depends(can_edit), db: Session = Depends(get_db)):
    account = lock_editing_account(db, account)
    from .faq_versions import snapshot
    old=db.scalar(select(Knowledge).where(Knowledge.id==faq_id).with_for_update().execution_options(populate_existing=True))
    if old and old.deleted_at_ms is None: snapshot(db,old)
    values = normalize(data)
    changed = db.execute(update(Knowledge).where(Knowledge.id == faq_id, Knowledge.revision == data.revision,
        Knowledge.deleted_at_ms.is_(None)).values(**values, revision=Knowledge.revision + 1, updated_at_ms=now_ms()),
        execution_options={'synchronize_session': False})
    if changed.rowcount != 1:
        db.rollback()
        item = db.get(Knowledge, faq_id)
        if not item or item.deleted_at_ms is not None:
            raise HTTPException(404, 'FAQ 不存在')
        raise HTTPException(409, 'FAQ 已被修改，请刷新后重新编辑')
    db.add(FaqChangeEvent(faq_id=faq_id, actor_id=account.id, action='UPDATE',
                          revision=data.revision + 1, created_at_ms=now_ms()))
    snapshot(db,db.scalar(select(Knowledge).where(Knowledge.id==faq_id).with_for_update().execution_options(populate_existing=True)))
    db.commit()
    return result(view(db.get(Knowledge, faq_id)))


@router.delete('/{faq_id}')
def remove(faq_id: int, revision: int = Query(ge=1), account: AdminAccount = Depends(can_edit),
           db: Session = Depends(get_db)):
    account = lock_editing_account(db, account)
    from .faq_versions import snapshot
    old=db.scalar(select(Knowledge).where(Knowledge.id==faq_id).with_for_update().execution_options(populate_existing=True))
    if old and old.deleted_at_ms is None: snapshot(db,old)
    changed = db.execute(update(Knowledge).where(Knowledge.id == faq_id, Knowledge.revision == revision,
        Knowledge.deleted_at_ms.is_(None)).values(deleted_at_ms=now_ms(), enabled=False,
                                                   revision=Knowledge.revision + 1, updated_at_ms=now_ms()),
        execution_options={'synchronize_session': False})
    if changed.rowcount != 1:
        db.rollback()
        item = db.get(Knowledge, faq_id)
        if not item or item.deleted_at_ms is not None:
            raise HTTPException(404, 'FAQ 不存在')
        raise HTTPException(409, 'FAQ 已被修改，请刷新后重试')
    db.add(FaqChangeEvent(faq_id=faq_id, actor_id=account.id, action='DELETE',
                          revision=revision + 1, created_at_ms=now_ms()))
    db.commit()
    return result(None)
