"""Operator CSAT dashboard for the local single-tenant data source."""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from .admin import result
from .admin_tickets import require
from .customer import CSAT_DEFAULT_WINDOW_MS, csat_summary, now_ms
from .db import get_db
from .models import AdminAccount, CsatSurvey
from .presentation import csat_view

router = APIRouter(prefix='/api/ops/csat')


def scope_and_window(scope: str | None, start: int | None, end: int | None) -> tuple[str, int, int]:
    # The Python prototype has one trusted local scope, not Java's cross-tenant resolver.
    selected = (scope or '').strip() or 'default'
    if selected != 'default':
        raise HTTPException(403, '无权查看该运营分区')
    stop = end if end is not None else now_ms()
    begin = start if start is not None else stop - CSAT_DEFAULT_WINDOW_MS
    if begin < 0 or stop <= begin:
        raise HTTPException(400, '统计时间范围无效')
    return selected, begin, stop


@router.get('/summary')
def summary(scopeId: str | None = Query(default=None, max_length=40), windowStartMs: int | None = None,
            windowEndMs: int | None = None, _account: AdminAccount = Depends(require('csat:view')),
            db: Session = Depends(get_db)):
    scope, start, end = scope_and_window(scopeId, windowStartMs, windowEndMs)
    return result(csat_summary(scope, start, end, db))


@router.get('/list')
def surveys(scopeId: str | None = Query(default=None, max_length=40), windowStartMs: int | None = None,
            windowEndMs: int | None = None, _account: AdminAccount = Depends(require('csat:view')),
            db: Session = Depends(get_db)):
    scope, start, end = scope_and_window(scopeId, windowStartMs, windowEndMs)
    rows = db.scalars(select(CsatSurvey).where(CsatSurvey.scope_id == scope,
                      CsatSurvey.invited_at_ms >= start, CsatSurvey.invited_at_ms < end)
                      .order_by(CsatSurvey.invited_at_ms.desc(), CsatSurvey.session_id.desc())).all()
    return result([csat_view(item) for item in rows])
