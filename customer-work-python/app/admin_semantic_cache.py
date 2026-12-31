"""Operator view over semantic cache entries; eviction only, answers are never edited here."""
from fastapi import APIRouter, Depends, Query
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .admin import require_permission, result
from .db import get_db
from .models import AdminAccount, SemanticCacheEntry

router = APIRouter(prefix='/api/ops/semantic-cache')
can_view = require_permission('semantic-cache:view', '没有语义缓存查看权限')
can_evict = require_permission('semantic-cache:evict', '没有语义缓存管理权限')


def entry_view(entry: SemanticCacheEntry) -> dict:
    return {'id': entry.id, 'scopeId': entry.scope_id, 'intent': entry.intent, 'question': entry.question,
            'questionVector': None, 'answer': entry.answer, 'hitCount': entry.hit_count,
            'createdAtMs': entry.created_at_ms, 'lastHitAtMs': entry.last_hit_at_ms}


@router.get('/scopes')
def scopes(limit: int = Query(default=100, ge=1, le=200),
           _account: AdminAccount = Depends(can_view), db: Session = Depends(get_db)):
    rows = db.execute(select(SemanticCacheEntry.scope_id, func.count()).group_by(SemanticCacheEntry.scope_id)
                      .order_by(func.count().desc()).limit(limit)).all()
    return result([{'scopeId': scope, 'entries': count} for scope, count in rows])


@router.get('/list')
def entries(scopeId: str = Query(default='default', max_length=40), limit: int = Query(default=50, ge=1, le=200),
            _account: AdminAccount = Depends(can_view), db: Session = Depends(get_db)):
    rows = db.scalars(select(SemanticCacheEntry).where(SemanticCacheEntry.scope_id == scopeId)
                      .order_by(SemanticCacheEntry.hit_count.desc(), SemanticCacheEntry.last_hit_at_ms.desc(),
                                SemanticCacheEntry.id.desc()).limit(limit)).all()
    return result([entry_view(row) for row in rows])


@router.delete('/scope/{scope_id}')
def clear(scope_id: str, _account: AdminAccount = Depends(can_evict), db: Session = Depends(get_db)):
    removed = db.execute(delete(SemanticCacheEntry).where(SemanticCacheEntry.scope_id == scope_id)).rowcount
    db.commit()
    return result(int(removed))


@router.delete('/{entry_id}')
def evict(entry_id: int, _account: AdminAccount = Depends(can_evict), db: Session = Depends(get_db)):
    entry = db.get(SemanticCacheEntry, entry_id)
    if entry is None:
        return result(False)
    db.delete(entry)
    db.commit()
    return result(True)
