"""Refund approval portion of the original after-sales HTTP contract."""
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from . import support
from .admin import result
from .admin_tickets import require
from .customer import now_ms
from .db import get_db
from .models import AdminAccount, ApprovalRequest

router = APIRouter(prefix='/api/ticket/after-sales')


def approval_view(item: ApprovalRequest) -> dict:
    return {**support.approval_view(item), 'refundNo': item.refund_no, 'writeBackStatus': item.write_back_status}


def get_refund(db: Session, approval_id: str) -> ApprovalRequest:
    item = db.get(ApprovalRequest, approval_id)
    if not item or item.type != 'REFUND':
        raise HTTPException(404, '退款审批单不存在')
    return item


class ApprovalNote(BaseModel):
    note: str | None = Field(default=None, max_length=500)


@router.get('/summary')
def summary(_account: AdminAccount = Depends(require('after-sales:view'))):
    # Java's summary combines three sources; do not report unsupported sources as empty.
    raise HTTPException(503, '售后申请和发票数据尚未接入，待办总数暂不可用')


@router.get('/approvals')
def approvals(status: str = '', orderId: str = '', pageNum: int = Query(default=1, ge=1),
              pageSize: int = Query(default=20, ge=1, le=100),
              _account: AdminAccount = Depends(require('after-sales:view')), db: Session = Depends(get_db)):
    status, order_id = status.strip().upper(), orderId.strip()
    if status not in ('', 'PENDING', 'APPROVED', 'DENIED', 'WRITE_BACK_PENDING'):
        raise HTTPException(400, '无效的审批状态')
    conditions = [ApprovalRequest.type == 'REFUND']
    if status == 'WRITE_BACK_PENDING':
        conditions.extend([ApprovalRequest.execution_status == 'EXECUTED', ApprovalRequest.write_back_status == 'PENDING'])
    elif status:
        conditions.append(ApprovalRequest.status == status)
    if order_id:
        conditions.append(ApprovalRequest.order_id == order_id)
    total = db.scalar(select(func.count()).select_from(ApprovalRequest).where(*conditions))
    rows = db.scalars(select(ApprovalRequest).where(*conditions)
                      .order_by(ApprovalRequest.created_at_ms.desc(), ApprovalRequest.id.desc())
                      .offset((pageNum - 1) * pageSize).limit(pageSize)).all()
    return result({'total': total, 'items': [approval_view(row) for row in rows]})


@router.post('/approvals/{approval_id}/approve')
def approve(approval_id: str, data: ApprovalNote | None = None,
            account: AdminAccount = Depends(require('after-sales:approve')), db: Session = Depends(get_db)):
    support.decide_refund_for(approval_id, 'approve', support.ApprovalDecision(note=(data.note or '') if data else ''), account.id, db)
    return result(approval_view(get_refund(db, approval_id)))


@router.post('/approvals/{approval_id}/deny')
def deny(approval_id: str, data: ApprovalNote, account: AdminAccount = Depends(require('after-sales:approve')),
         db: Session = Depends(get_db)):
    support.decide_refund_for(approval_id, 'deny', support.ApprovalDecision(note=data.note or ''), account.id, db)
    return result(approval_view(get_refund(db, approval_id)))


@router.post('/approvals/{approval_id}/confirm-execution')
def confirm_execution(approval_id: str, account: AdminAccount = Depends(require('after-sales:approve')),
                      db: Session = Depends(get_db)):
    item = get_refund(db, approval_id)
    if item.refund_no is not None:
        raise HTTPException(503, '关联售后工单尚未接入，不能登记付款')
    # Record the human-confirmed external outcome; this endpoint never calls a payment provider.
    updated = db.execute(update(ApprovalRequest).where(
        ApprovalRequest.id == approval_id, ApprovalRequest.type == 'REFUND', ApprovalRequest.refund_no.is_(None),
        ApprovalRequest.status == 'APPROVED', ApprovalRequest.execution_status.in_(['NOT_APPLICABLE', 'EXECUTE_FAILED'])
    ).values(execution_status='EXECUTED', execution_failure_reason=None,
             execution_attempts=ApprovalRequest.execution_attempts + 1, executed_by=account.id,
             executed_at_ms=now_ms(), write_back_status='NONE'), execution_options={'synchronize_session': False})
    if updated.rowcount != 1:
        db.rollback()
        raise HTTPException(409, '审批状态不允许登记付款')
    db.commit()
    db.refresh(item)
    return result(approval_view(item))


@router.post('/approvals/{approval_id}/sync')
def sync(approval_id: str, _account: AdminAccount = Depends(require('after-sales:approve')),
         db: Session = Depends(get_db)):
    item = get_refund(db, approval_id)
    if item.execution_status != 'EXECUTED':
        raise HTTPException(409, '付款尚未登记')
    if item.write_back_status == 'PENDING' or item.refund_no is not None:
        raise HTTPException(503, '关联售后工单尚未接入，不能同步')
    return result(approval_view(item))


@router.get('/requests')
@router.get('/invoices')
def unsupported(_account: AdminAccount = Depends(require('after-sales:view'))):
    raise HTTPException(503, '售后申请或发票数据尚未接入')
