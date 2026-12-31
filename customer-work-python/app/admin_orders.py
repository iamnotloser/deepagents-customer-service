"""Read-only order directory for the local, single-tenant demo data source."""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .admin import result
from .admin_tickets import require
from .db import get_db
from .models import AdminAccount, Order, User

router = APIRouter(prefix='/api/ticket/orders')
STATUS_LABELS = {'UNPAID': '待支付', 'PAID': '已支付', 'PENDING_SHIPMENT': '待发货',
                 'SHIPPED': '已发货', 'DELIVERED': '已签收', 'CANCELLED': '已取消', 'REFUNDED': '已退款'}


def order_view(order: Order, username: str | None) -> dict:
    return {'orderId': order.id, 'userId': order.user_id, 'username': username,
            'productId': 'DEMO-PRODUCT', 'productName': order.product_name,
            'amount': order.amount, 'status': STATUS_LABELS.get(order.status, order.status),
            'receiverAddr': None, 'createdAtMs': order.created_at_ms}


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
    return result({**order_view(row[0], row[1]), 'logisticsTrace': None})
