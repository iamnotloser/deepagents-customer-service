"""Customer-initiated return and exchange requests for owned orders."""
import json
from typing import Literal
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .customer import now_ms
from .db import get_db
from .models import AfterSalesRequest, Order, User
from .security import current_user

router = APIRouter(prefix='/api/customer/user/orders')


class RequestInput(BaseModel):
    requestId: UUID
    type: Literal['RETURN', 'EXCHANGE']
    reason: str = Field(min_length=1, max_length=1000)
    newSpec: str | None = Field(default=None, max_length=200)


def owned_order(db: Session, order_id: str, user_id: str) -> Order:
    order = db.scalar(select(Order).where(Order.id == order_id, Order.user_id == user_id))
    if not order:
        raise HTTPException(404, '订单不存在')
    return order


def view(item: AfterSalesRequest) -> dict:
    return {'requestNo': item.refund_no, 'orderId': item.order_id, 'type': item.type,
            'status': item.status, 'reason': item.reason, 'newSpec': item.new_spec,
            'handleNote': item.handle_note, 'createdAtMs': item.created_at_ms,
            'handledAtMs': item.handled_at_ms}


@router.get('/{order_id}/after-sales')
def list_requests(order_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    owned_order(db, order_id, user.id)
    rows = db.scalars(select(AfterSalesRequest).where(AfterSalesRequest.order_id == order_id)
                      .order_by(AfterSalesRequest.created_at_ms.desc(), AfterSalesRequest.refund_no.desc())).all()
    return [view(item) for item in rows]


@router.post('/{order_id}/after-sales')
def create_request(order_id: str, data: RequestInput, user: User = Depends(current_user), db: Session = Depends(get_db)):
    owned_order(db, order_id, user.id)
    reason = data.reason.strip()
    spec = (data.newSpec or '').strip() or None
    if not reason:
        raise HTTPException(400, '请填写申请原因')
    if data.type == 'EXCHANGE' and not spec:
        raise HTTPException(400, '请填写换货规格')
    if data.type == 'RETURN' and spec:
        raise HTTPException(400, '退货申请不能填写换货规格')
    # The client-generated UUID is scoped to the authenticated user, and is stable on retries.
    request_no = 'AS-' + uuid5(NAMESPACE_URL, json.dumps([user.id, str(data.requestId)], ensure_ascii=True)).hex

    def existing_result():
        existing = db.get(AfterSalesRequest, request_no)
        if not existing:
            return None
        if (existing.order_id, existing.type, existing.reason, existing.new_spec) != (order_id, data.type, reason, spec):
            raise HTTPException(409, '该请求编号已用于其他申请')
        return view(existing)

    existing = existing_result()
    if existing:
        return existing
    item = AfterSalesRequest(refund_no=request_no, order_id=order_id, type=data.type, status='PENDING',
                             reason=reason, new_spec=spec, created_at_ms=now_ms(), handled_at_ms=0)
    db.add(item)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = existing_result()
        if existing:
            return existing
        raise
    db.refresh(item)
    return view(item)
