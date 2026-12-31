"""Customer complaints: owned read access and audited human resolution."""
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from .admin import result
from .admin_tickets import require
from .customer import now_ms
from .db import get_db
from .models import AdminAccount, Complaint, User
from .security import current_user

router = APIRouter()


def view(item: Complaint) -> dict:
    return {'id': item.id, 'sessionId': item.session_id, 'orderId': item.order_id,
            'content': item.content, 'status': item.status, 'createdAtMs': item.created_at_ms,
            'handledAtMs': item.handled_at_ms, 'handledBy': item.handled_by, 'resolution': item.resolution}


@router.get('/api/customer/user/complaints')
def customer_list(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(Complaint).where(Complaint.user_id == user.id)
                      .order_by(Complaint.created_at_ms.desc(), Complaint.id.desc()).limit(100)).all()
    return [view(row) for row in rows]


@router.get('/api/customer/user/complaints/{complaint_id}')
def customer_detail(complaint_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    item = db.scalar(select(Complaint).where(Complaint.id == complaint_id, Complaint.user_id == user.id))
    if not item:
        raise HTTPException(404, '投诉不存在或无权查看')
    return view(item)


@router.get('/api/complaints/admin')
def admin_list(status: str = '', pageNum: int = Query(default=1, ge=1),
               pageSize: int = Query(default=20, ge=1, le=100),
               _account: AdminAccount = Depends(require('user-ticket:view')), db: Session = Depends(get_db)):
    if status not in ('', 'PROCESSING', 'RESOLVED'):
        raise HTTPException(400, '无效的投诉状态')
    conditions = [Complaint.status == status] if status else []
    total = db.scalar(select(func.count()).select_from(Complaint).where(*conditions))
    rows = db.scalars(select(Complaint).where(*conditions).order_by(Complaint.created_at_ms.desc(), Complaint.id.desc())
                      .offset((pageNum - 1) * pageSize).limit(pageSize)).all()
    return result({'total': total, 'items': [view(row) for row in rows]})


class Resolution(BaseModel):
    note: str = Field(min_length=1, max_length=1000)


@router.post('/api/complaints/admin/{complaint_id}/resolve')
def resolve(complaint_id: str, data: Resolution,
            account: AdminAccount = Depends(require('user-ticket:resolve')), db: Session = Depends(get_db)):
    note = data.note.strip()
    if not note:
        raise HTTPException(400, '请填写处理结果')
    try:
        note.encode('utf-8')
    except UnicodeEncodeError:
        raise HTTPException(400, '处理结果包含无效字符') from None
    changed = db.execute(update(Complaint).where(Complaint.id == complaint_id, Complaint.status == 'PROCESSING')
                         .values(status='RESOLVED', resolution=note, handled_at_ms=now_ms(), handled_by=account.id))
    if changed.rowcount != 1:
        db.rollback()
        if not db.get(Complaint, complaint_id):
            raise HTTPException(404, '投诉不存在')
        raise HTTPException(409, '投诉已处理，请刷新后查看')
    db.commit()
    return result(view(db.get(Complaint, complaint_id)))
