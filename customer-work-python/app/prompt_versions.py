"""运行时实际生效的客服系统提示词版本记录；不保存用户消息或模型回复。"""
import hashlib
import re

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from .admin import require_permission, result
from .customer import now_ms
from .db import SessionLocal, get_db
from .models import AdminAccount, PromptVersionRecord

router = APIRouter(prefix='/api/ops/prompt-version')
can_view = require_permission('prompt-version:view', '没有提示词版本查看权限')
FINGERPRINT = re.compile(r'^[0-9a-f]{16}$')


def fingerprint(content: str) -> str:
    return hashlib.sha256(content.encode('utf-8')).hexdigest()[:16]


def record_prompt_version(content: str) -> None:
    """首次观测到该内容时登记指纹与正文；记录失败不影响客服答复。"""
    value = fingerprint(content)
    try:
        with SessionLocal() as db:
            if db.scalar(select(PromptVersionRecord.id).where(PromptVersionRecord.fingerprint == value)):
                return
            db.add(PromptVersionRecord(fingerprint=value, content=content, length=len(content),
                                       captured_at_ms=now_ms()))
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
    except SQLAlchemyError:
        return


def view(item: PromptVersionRecord) -> dict:
    return {'fingerprint': item.fingerprint, 'content': item.content, 'length': item.length,
            'capturedAtMs': item.captured_at_ms}


@router.get('/list')
def list_versions(limit: int = Query(default=30, ge=1, le=100),
                  _account: AdminAccount = Depends(can_view), db: Session = Depends(get_db)):
    rows = db.scalars(select(PromptVersionRecord)
        .order_by(PromptVersionRecord.captured_at_ms.desc(), PromptVersionRecord.id.desc()).limit(limit)).all()
    return result([view(item) for item in rows])


@router.get('/{value}')
def get_version(value: str, _account: AdminAccount = Depends(can_view), db: Session = Depends(get_db)):
    if not FINGERPRINT.match(value):
        raise HTTPException(404, '提示词版本不存在')
    item = db.scalar(select(PromptVersionRecord).where(PromptVersionRecord.fingerprint == value))
    if not item:
        raise HTTPException(404, '提示词版本不存在')
    return result(view(item))
