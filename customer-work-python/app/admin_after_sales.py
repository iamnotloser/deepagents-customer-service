"""Refund approval portion of the original after-sales HTTP contract."""
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import exists, func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from . import support
from .admin import result
from .admin_tickets import require
from .customer import now_ms
from .db import get_db
from .models import AdminAccount, AfterSalesRequest, ApprovalRequest, InvoiceRequest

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


class InvoiceIssue(BaseModel):
    invoiceNo: str = Field(min_length=1, max_length=64)
    note: str | None = Field(default=None, max_length=500)


def linked_approval():
    return exists(select(ApprovalRequest.id).where(ApprovalRequest.refund_no == AfterSalesRequest.refund_no))


@router.get('/summary')
def summary(_account: AdminAccount = Depends(require('after-sales:view')), db: Session = Depends(get_db)):
    approvals = db.scalar(select(func.count()).select_from(ApprovalRequest).where(
        ApprovalRequest.type == 'REFUND', ApprovalRequest.status == 'PENDING'))
    requests = db.scalar(select(func.count()).select_from(AfterSalesRequest).where(
        AfterSalesRequest.status == 'PENDING', ~linked_approval()))
    invoices = db.scalar(select(func.count()).select_from(InvoiceRequest).where(InvoiceRequest.status == 'PENDING'))
    return result({'approvals': approvals, 'requests': requests, 'invoices': invoices})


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
    # Record the human-confirmed external outcome; this endpoint never calls a payment provider.
    updated = db.execute(update(ApprovalRequest).where(
        ApprovalRequest.id == approval_id, ApprovalRequest.type == 'REFUND',
        ApprovalRequest.status == 'APPROVED', ApprovalRequest.execution_status.in_(['NOT_APPLICABLE', 'EXECUTE_FAILED'])
    ).values(execution_status='EXECUTED', execution_failure_reason=None,
             execution_attempts=ApprovalRequest.execution_attempts + 1, executed_by=account.id,
             executed_at_ms=now_ms(), write_back_status='PENDING' if item.refund_no else 'NONE'),
             execution_options={'synchronize_session': False})
    if updated.rowcount != 1:
        db.rollback()
        raise HTTPException(409, '审批状态不允许登记付款')
    db.commit()
    db.refresh(item)
    if item.refund_no:
        try:
            item = sync_linked(approval_id, db)
        except (HTTPException, SQLAlchemyError):
            # The external payment was already confirmed; never roll that fact back on writeback failure.
            db.rollback()
            item = get_refund(db, approval_id)
    return result(approval_view(item))


def sync_linked(approval_id: str, db: Session) -> ApprovalRequest:
    item = db.scalar(select(ApprovalRequest).where(ApprovalRequest.id == approval_id,
                     ApprovalRequest.type == 'REFUND').with_for_update())
    if not item:
        raise HTTPException(404, '退款审批单不存在')
    if item.execution_status != 'EXECUTED':
        raise HTTPException(409, '付款尚未登记')
    if not item.refund_no or item.write_back_status == 'SYNCED':
        return item
    linked = db.scalar(select(AfterSalesRequest).where(AfterSalesRequest.refund_no == item.refund_no).with_for_update())
    if not linked or linked.type != 'REFUND' or linked.order_id != item.order_id:
        raise HTTPException(409, '关联售后申请不存在或订单不一致')
    if linked.status == 'APPROVED':
        linked.status, linked.operator, linked.handle_note, linked.handled_at_ms = (
            'COMPLETED', item.executed_by, '人工登记款项已付出', now_ms())
    elif linked.status != 'COMPLETED':
        raise HTTPException(409, '售后申请状态与付款结果不一致')
    item.write_back_status = 'SYNCED'
    db.commit()
    db.refresh(item)
    return item


@router.post('/approvals/{approval_id}/sync')
def sync(approval_id: str, _account: AdminAccount = Depends(require('after-sales:approve')),
         db: Session = Depends(get_db)):
    return result(approval_view(sync_linked(approval_id, db)))


def request_view(item: AfterSalesRequest, approval_id: str | None) -> dict:
    return {'refundNo': item.refund_no, 'orderId': item.order_id, 'type': item.type, 'status': item.status,
            'amount': item.amount, 'reason': item.reason, 'newSpec': item.new_spec, 'operator': item.operator,
            'handleNote': item.handle_note, 'createdAtMs': item.created_at_ms, 'handledAtMs': item.handled_at_ms,
            'approvalId': approval_id}


def invoice_view(item: InvoiceRequest) -> dict:
    return {'id': item.id, 'orderId': item.order_id, 'invoiceTitle': item.invoice_title, 'status': item.status,
            'invoiceNo': item.invoice_no, 'operator': item.operator, 'handleNote': item.handle_note,
            'createdAtMs': item.created_at_ms, 'handledAtMs': item.handled_at_ms}


@router.get('/requests')
def requests(type: str = '', status: str = '', orderId: str = '', pageNum: int = Query(default=1, ge=1),
             pageSize: int = Query(default=20, ge=1, le=100),
             _account: AdminAccount = Depends(require('after-sales:view')), db: Session = Depends(get_db)):
    type, status, order_id = type.strip().upper(), status.strip().upper(), orderId.strip()
    if type not in ('', 'REFUND', 'RETURN', 'EXCHANGE') or status not in ('', 'PENDING', 'APPROVED', 'DENIED', 'COMPLETED'):
        raise HTTPException(400, '售后筛选条件无效')
    conditions = [column == value for column, value in ((AfterSalesRequest.type, type),
                  (AfterSalesRequest.status, status), (AfterSalesRequest.order_id, order_id)) if value]
    approval_id = (select(ApprovalRequest.id).where(ApprovalRequest.refund_no == AfterSalesRequest.refund_no)
                   .order_by(ApprovalRequest.created_at_ms.desc(), ApprovalRequest.id.desc()).limit(1).scalar_subquery())
    total = db.scalar(select(func.count()).select_from(AfterSalesRequest).where(*conditions))
    rows = db.execute(select(AfterSalesRequest, approval_id).where(*conditions)
                      .order_by(AfterSalesRequest.created_at_ms.desc(), AfterSalesRequest.refund_no.desc())
                      .offset((pageNum - 1) * pageSize).limit(pageSize)).all()
    return result({'total': total, 'items': [request_view(item, linked) for item, linked in rows]})


@router.get('/invoices')
def invoices(status: str = '', orderId: str = '', pageNum: int = Query(default=1, ge=1),
             pageSize: int = Query(default=20, ge=1, le=100),
             _account: AdminAccount = Depends(require('after-sales:view')), db: Session = Depends(get_db)):
    status, order_id = status.strip().upper(), orderId.strip()
    if status not in ('', 'PENDING', 'ISSUED', 'REJECTED'):
        raise HTTPException(400, '发票筛选条件无效')
    conditions = [column == value for column, value in ((InvoiceRequest.status, status),
                  (InvoiceRequest.order_id, order_id)) if value]
    total = db.scalar(select(func.count()).select_from(InvoiceRequest).where(*conditions))
    rows = db.scalars(select(InvoiceRequest).where(*conditions)
                      .order_by(InvoiceRequest.created_at_ms.desc(), InvoiceRequest.id.desc())
                      .offset((pageNum - 1) * pageSize).limit(pageSize)).all()
    return result({'total': total, 'items': [invoice_view(row) for row in rows]})


def transition_request(refund_no: str, action: str, data: ApprovalNote | None, account: AdminAccount, db: Session):
    transitions = {'approve': ('PENDING', 'APPROVED'), 'deny': ('PENDING', 'DENIED'),
                   'complete': ('APPROVED', 'COMPLETED')}
    source, target = transitions[action]
    note = (data.note or '').strip() if data else ''
    if action == 'deny' and not note:
        raise HTTPException(400, '请填写拒绝原因')
    item = db.scalar(select(AfterSalesRequest).where(AfterSalesRequest.refund_no == refund_no).with_for_update())
    if not item:
        raise HTTPException(404, '售后申请不存在')
    changed = db.execute(update(AfterSalesRequest).where(AfterSalesRequest.refund_no == refund_no,
        AfterSalesRequest.status == source, ~linked_approval()).values(status=target, operator=account.id,
        handle_note=note or None, handled_at_ms=now_ms()), execution_options={'synchronize_session': False})
    if changed.rowcount != 1:
        db.rollback()
        raise HTTPException(409, '申请状态已变化或须在退款审批中处理')
    db.commit()
    db.refresh(item)
    return result(request_view(item, None))


@router.post('/requests/{refund_no}/approve')
def approve_request(refund_no: str, data: ApprovalNote | None = None,
                    account: AdminAccount = Depends(require('after-sales:handle')), db: Session = Depends(get_db)):
    return transition_request(refund_no, 'approve', data, account, db)


@router.post('/requests/{refund_no}/deny')
def deny_request(refund_no: str, data: ApprovalNote, account: AdminAccount = Depends(require('after-sales:handle')),
                 db: Session = Depends(get_db)):
    return transition_request(refund_no, 'deny', data, account, db)


@router.post('/requests/{refund_no}/complete')
def complete_request(refund_no: str, data: ApprovalNote | None = None,
                     account: AdminAccount = Depends(require('after-sales:handle')), db: Session = Depends(get_db)):
    return transition_request(refund_no, 'complete', data, account, db)


def transition_invoice(invoice_id: int, target: str, invoice_no: str | None, note: str,
                       account: AdminAccount, db: Session):
    item = db.get(InvoiceRequest, invoice_id)
    if not item:
        raise HTTPException(404, '发票申请不存在')
    changed = db.execute(update(InvoiceRequest).where(InvoiceRequest.id == invoice_id, InvoiceRequest.status == 'PENDING')
                         .values(status=target, invoice_no=invoice_no, operator=account.id, handle_note=note or None,
                                 handled_at_ms=now_ms()), execution_options={'synchronize_session': False})
    if changed.rowcount != 1:
        db.rollback()
        raise HTTPException(409, '发票申请已处理')
    db.commit()
    db.refresh(item)
    return result(invoice_view(item))


@router.post('/invoices/{invoice_id}/issue')
def issue_invoice(invoice_id: int, data: InvoiceIssue,
                  account: AdminAccount = Depends(require('after-sales:handle')), db: Session = Depends(get_db)):
    number = data.invoiceNo.strip()
    if not number:
        raise HTTPException(400, '请填写发票号码')
    return transition_invoice(invoice_id, 'ISSUED', number, (data.note or '').strip(), account, db)


@router.post('/invoices/{invoice_id}/reject')
def reject_invoice(invoice_id: int, data: ApprovalNote,
                   account: AdminAccount = Depends(require('after-sales:handle')), db: Session = Depends(get_db)):
    note = (data.note or '').strip()
    if not note:
        raise HTTPException(400, '请填写驳回原因')
    return transition_invoice(invoice_id, 'REJECTED', None, note, account, db)
