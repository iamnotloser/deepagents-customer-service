"""Read-only tools whose authority comes from the authenticated customer, never the model."""
import json

from langchain_core.tools import tool
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from .db import SessionLocal
from .models import AfterSalesRequest, ApprovalRequest, InvoiceRequest, Order, Ticket


def customer_progress_tool(user_id: str):
    @tool
    def query_order_after_sales(order_id: str) -> str:
        """查询当前客户自有订单的退款、退换货及发票进度；order_id 是订单号。

        审批通过不代表退款到账，发票登记不代表系统实际开票或发送。
        返回真实记录；空列表表示无记录，不要推测时间、资格或结果。
        """
        order_id = order_id.strip()
        if not order_id or len(order_id) > 40:
            return json.dumps({'error': '订单不存在或无权查看'}, ensure_ascii=False)
        try:
            with SessionLocal() as db:
                owned = db.scalar(select(Order.id).where(Order.id == order_id, Order.user_id == user_id))
                if not owned:
                    return json.dumps({'error': '订单不存在或无权查看'}, ensure_ascii=False)
                requests = db.scalars(select(AfterSalesRequest).where(AfterSalesRequest.order_id == order_id)
                                      .order_by(AfterSalesRequest.created_at_ms.desc(), AfterSalesRequest.refund_no.desc())
                                      .limit(20)).all()
                invoices = db.scalars(select(InvoiceRequest).where(InvoiceRequest.order_id == order_id)
                                      .order_by(InvoiceRequest.created_at_ms.desc(), InvoiceRequest.id.desc())
                                      .limit(20)).all()
                sessions = select(Ticket.session_id).where(Ticket.user_id == user_id)
                approvals = db.scalars(select(ApprovalRequest).where(
                    ApprovalRequest.order_id == order_id, ApprovalRequest.type == 'REFUND',
                    ApprovalRequest.refund_no.is_(None), ApprovalRequest.session_id.in_(sessions))
                    .order_by(ApprovalRequest.created_at_ms.desc(), ApprovalRequest.id.desc()).limit(20)).all()
                result = {
                    'orderId': order_id,
                    'afterSales': [{'requestNo': item.refund_no, 'type': item.type, 'status': item.status,
                                    'createdAtMs': item.created_at_ms} for item in requests],
                    'refundApprovals': [{'id': item.id, 'status': item.status, 'amount': item.amount,
                                         'executionStatus': item.execution_status, 'createdAtMs': item.created_at_ms}
                                        for item in approvals],
                    'invoices': [{'id': item.id, 'status': item.status, 'createdAtMs': item.created_at_ms}
                                 for item in invoices],
                    'note': '状态仅为系统记录；审批通过不代表退款到账，发票登记不代表系统实际开票或发送。',
                    'limitPerCategory': 20,
                }
                return json.dumps(result, ensure_ascii=False)
        except SQLAlchemyError:
            return json.dumps({'error': '售后进度暂时不可用，请稍后重试'}, ensure_ascii=False)
    return query_order_after_sales
