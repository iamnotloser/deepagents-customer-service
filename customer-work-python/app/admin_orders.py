"""Read-only order directory for the local, single-tenant demo data source."""
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from .admin import result
from .admin_tickets import require
from .customer import now_ms
from .db import get_db
from .models import AdminAccount, Order, OrderActionAudit, User
from .presentation import STATUS_LABELS

router = APIRouter(prefix='/api/ticket/orders')



def order_view(order: Order, username: str | None) -> dict:
    return {'orderId': order.id, 'userId': order.user_id, 'username': username,
            'productId': 'DEMO-PRODUCT', 'productName': order.product_name,
            'amount': order.amount, 'status': STATUS_LABELS.get(order.status, order.status),
            'receiverAddr': order.receiver_addr, 'createdAtMs': order.created_at_ms}


@router.get('/page')
def page(userId: str = Query(default='', max_length=40), username: str = Query(default='', max_length=80),
         orderId: str = Query(default='', max_length=40), status: str = Query(default='', max_length=30),
         pageNum: int = Query(default=1, ge=1), pageSize: int = Query(default=10, ge=1, le=100),
         _account: AdminAccount = Depends(require('user-order:view')), db: Session = Depends(get_db)):
    user_id, username, order_id, status = userId.strip(), username.strip(), orderId.strip(), status.strip()
    filters = []
    if user_id:
        filters.append(Order.user_id == user_id)
    if username:
        filters.append(User.username.contains(username, autoescape=True))
    if order_id:
        filters.append(Order.id == order_id)
    if status:
        original = [key for key, label in STATUS_LABELS.items() if label == status]
        filters.append(Order.status.in_([status, *original]))
    total = db.scalar(select(func.count()).select_from(Order).join(User, User.id == Order.user_id).where(*filters))
    rows = db.execute(select(Order, User.username).join(User, User.id == Order.user_id).where(*filters)
                      .order_by(Order.created_at_ms.desc(), Order.id.desc())
                      .offset((pageNum - 1) * pageSize).limit(pageSize)).all()
    return result({'total': total, 'items': [order_view(order, name) for order, name in rows]})


@router.get('/{order_id}')
def detail(order_id: str, _account: AdminAccount = Depends(require('user-order:view')), db: Session = Depends(get_db)):
    row = db.execute(select(Order, User.username).join(User, User.id == Order.user_id).where(Order.id == order_id)).first()
    if not row:
        raise HTTPException(404, '订单不存在')
    return result({**order_view(row[0], row[1]), 'logisticsTrace': row[0].logistics_trace})


class AddressInput(BaseModel):
    newAddress: str = Field(min_length=1, max_length=500)


class CancelInput(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


CANCELLABLE = ('UNPAID', 'PAID', 'PENDING_SHIPMENT', '待支付', '已支付', '待发货')
ADDRESS_EDITABLE = (*CANCELLABLE, 'SHIPPED', '已发货')


@router.post('/{order_id}/modify-address')
def modify_address(order_id: str, data: AddressInput,
                   account: AdminAccount = Depends(require('user-order:edit')), db: Session = Depends(get_db)):
    address = data.newAddress.strip()
    if not address:
        raise HTTPException(400, '请填写收货地址')
    order = db.scalar(select(Order).where(Order.id == order_id).with_for_update())
    if not order:
        raise HTTPException(404, '订单不存在')
    if order.receiver_addr == address:
        return result(None)
    changed = db.execute(update(Order).where(Order.id == order_id, Order.status.in_(ADDRESS_EDITABLE))
                         .values(receiver_addr=address), execution_options={'synchronize_session': False})
    if changed.rowcount != 1:
        db.rollback()
        raise HTTPException(409, '订单状态不允许修改地址')
    db.add(OrderActionAudit(order_id=order_id, admin_id=account.id, action='MODIFY_ADDRESS',
                            note=None, created_at_ms=now_ms()))
    db.commit()
    return result(None)


@router.post('/{order_id}/cancel')
def cancel_order(order_id: str, data: CancelInput | None = None,
                 account: AdminAccount = Depends(require('user-order:edit')), db: Session = Depends(get_db)):
    reason = (data.reason or '').strip() if data else ''
    changed = db.execute(update(Order).where(Order.id == order_id, Order.status.in_(CANCELLABLE))
                         .values(status='CANCELLED'), execution_options={'synchronize_session': False})
    if changed.rowcount == 1:
        db.add(OrderActionAudit(order_id=order_id, admin_id=account.id, action='CANCEL',
                                note=reason or None, created_at_ms=now_ms()))
        db.commit()
        return result(None)
    if not db.get(Order, order_id):
        raise HTTPException(404, '订单不存在')
    raise HTTPException(409, '订单状态不允许取消')
