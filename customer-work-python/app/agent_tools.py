"""Read-only tools whose authority comes from the authenticated customer, never the model."""
import json
from uuid import NAMESPACE_URL, uuid5

from fastapi import HTTPException
from langchain_core.tools import tool
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from .customer_after_sales import InvoiceInput, RequestInput, create_invoice, create_request
from .db import SessionLocal
from .models import AfterSalesRequest, ApprovalRequest, Complaint, InvoiceRequest, Message, Order, Ticket, User
from .presentation import STATUS_LABELS
from .security import user_from_token
from .customer import now_ms


def customer_complaint_query_tool(user_id: str):
    @tool
    def query_complaint(complaint_id: str) -> str:
        """查询本人投诉编号的真实处理状态和结果，不推测处理时限或通知。"""
        complaint_id = complaint_id.strip()
        try:
            if not complaint_id or len(complaint_id) > 40:
                raise ValueError('invalid complaint')
            complaint_id.encode('utf-8')
        except (ValueError, UnicodeEncodeError):
            return json.dumps({'error': '投诉不存在或无权查看'}, ensure_ascii=False)
        try:
            with SessionLocal() as db:
                item = db.scalar(select(Complaint).where(Complaint.id == complaint_id, Complaint.user_id == user_id))
                if not item:
                    return json.dumps({'error': '投诉不存在或无权查看'}, ensure_ascii=False)
                return json.dumps({'id': item.id, 'status': item.status, 'resolution': item.resolution,
                                   'note': '仅显示已登记的处理结果，不承诺处理时间或短信通知。'}, ensure_ascii=False)
        except SQLAlchemyError:
            return json.dumps({'error': '投诉查询暂时不可用，请稍后重试'}, ensure_ascii=False)
    return query_complaint


def customer_complaint_submit_tool(user_id: str, session_id: str, message_id: str, user_token: str):
    @tool
    def file_complaint(content: str, order_id: str = '') -> str:
        """仅在客户明确要求登记投诉并提供投诉内容时调用。order_id 可留空；登记不代表已处理或通知。"""
        content, order_id = content.strip(), order_id.strip()
        if order_id == '无':
            order_id = ''
        try:
            if not content or len(content) > 1000 or len(order_id) > 40:
                raise ValueError('invalid complaint')
            content.encode('utf-8')
            order_id.encode('utf-8')
        except (ValueError, UnicodeEncodeError):
            return json.dumps({'error': '请提供有效的投诉内容及订单号'}, ensure_ascii=False)
        complaint_id = 'CP-' + uuid5(NAMESPACE_URL, json.dumps(['complaint', session_id, message_id])).hex
        try:
            with SessionLocal() as db:
                db.scalar(select(User).where(User.id == user_id).with_for_update())
                user = user_from_token(db, user_token)
                if user.id != user_id:
                    raise HTTPException(401, '登录已失效')
                ticket = db.scalar(select(Ticket).where(Ticket.session_id == session_id, Ticket.user_id == user_id).with_for_update())
                message = db.scalar(select(Message.id).where(Message.message_id == message_id,
                    Message.session_id == session_id, Message.sender_type == 'USER', Message.sender_id == user_id))
                latest = db.scalar(select(Message.id).where(Message.session_id == session_id,
                    Message.sender_type == 'USER').order_by(Message.id.desc()).limit(1))
                if not ticket or ticket.status != 'AI_SERVING' or message is None or message != latest:
                    raise HTTPException(409, '当前消息已失效或会话已转人工，不能登记投诉')
                if order_id and not db.scalar(select(Order.id).where(Order.id == order_id, Order.user_id == user_id)):
                    raise HTTPException(404, '订单不存在或无权办理')
                existing = db.get(Complaint, complaint_id)
                if existing:
                    if (existing.user_id, existing.order_id, existing.content) != (user_id, order_id or None, content):
                        raise HTTPException(409, '当前消息已用于登记其他投诉')
                    return json.dumps({'id': existing.id, 'status': existing.status,
                                       'note': '已登记投诉，处理进度以状态为准；不承诺处理时间或短信通知。'}, ensure_ascii=False)
                item = Complaint(id=complaint_id, user_id=user_id, session_id=session_id, message_id=message_id,
                                 order_id=order_id or None, content=content, status='PROCESSING', created_at_ms=now_ms())
                db.add(item)
                db.commit()
                return json.dumps({'id': item.id, 'status': item.status,
                                   'note': '已登记投诉，处理进度以状态为准；不承诺处理时间或短信通知。'}, ensure_ascii=False)
        except HTTPException as error:
            return json.dumps({'error': str(error.detail)}, ensure_ascii=False)
        except IntegrityError:
            # Do not guess whether an uncertain concurrent commit succeeded.
            return json.dumps({'error': '投诉提交结果待核实，请查询投诉记录'}, ensure_ascii=False)
        except SQLAlchemyError:
            return json.dumps({'error': '投诉登记暂时不可用，请查询记录后再试'}, ensure_ascii=False)
    return file_complaint


def customer_order_tool(user_id: str):
    @tool
    def query_my_order(order_id: str) -> str:
        """按订单号查询本人订单的状态、金额和创建时间，不能查询其他客户的订单。"""
        order_id = order_id.strip()
        try:
            if not order_id or len(order_id) > 40:
                raise ValueError('invalid order')
            order_id.encode('utf-8')
        except (ValueError, UnicodeEncodeError):
            return json.dumps({'error': '订单不存在或无权查看'}, ensure_ascii=False)
        try:
            with SessionLocal() as db:
                order = db.scalar(select(Order).where(Order.id == order_id, Order.user_id == user_id))
                if not order:
                    return json.dumps({'error': '订单不存在或无权查看'}, ensure_ascii=False)
                return json.dumps({'orderId': order.id, 'productName': order.product_name,
                                   'amount': order.amount, 'status': STATUS_LABELS.get(order.status, order.status),
                                   'createdAtMs': order.created_at_ms}, ensure_ascii=False)
        except SQLAlchemyError:
            return json.dumps({'error': '订单查询暂时不可用，请稍后重试'}, ensure_ascii=False)
    return query_my_order


def customer_logistics_tool(user_id: str):
    @tool
    def query_order_logistics(order_id: str) -> str:
        """查询本人订单已记录的物流轨迹。无记录不代表未发货，不推测物流进度。"""
        order_id = order_id.strip()
        try:
            if not order_id or len(order_id) > 40:
                raise ValueError('invalid order')
            order_id.encode('utf-8')
        except (ValueError, UnicodeEncodeError):
            return json.dumps({'error': '订单不存在或无权查看'}, ensure_ascii=False)
        try:
            with SessionLocal() as db:
                order = db.scalar(select(Order).where(Order.id == order_id, Order.user_id == user_id))
                if not order:
                    return json.dumps({'error': '订单不存在或无权查看'}, ensure_ascii=False)
                return json.dumps({'orderId': order.id, 'logisticsTrace': order.logistics_trace or None,
                                   'note': '仅展示已记录的物流轨迹；无记录不代表未发货。'}, ensure_ascii=False)
        except SQLAlchemyError:
            return json.dumps({'error': '物流查询暂时不可用，请稍后重试'}, ensure_ascii=False)
    return query_order_logistics


def customer_price_protection_tool(user_id: str):
    @tool
    def check_price_protection(order_id: str) -> str:
        """查询本人订单金额以核实价保诉求。价格变动和规则尚未核实，不能确认资格或补差。"""
        order_id = order_id.strip()
        try:
            if not order_id or len(order_id) > 40:
                raise ValueError('invalid order')
            order_id.encode('utf-8')
        except (ValueError, UnicodeEncodeError):
            return json.dumps({'error': '订单不存在或无权查看'}, ensure_ascii=False)
        try:
            with SessionLocal() as db:
                order = db.scalar(select(Order).where(Order.id == order_id, Order.user_id == user_id))
                if not order:
                    return json.dumps({'error': '订单不存在或无权查看'}, ensure_ascii=False)
                return json.dumps({
                    'orderId': order.id,
                    'orderAmount': order.amount,
                    'note': '是否符合价保条件尚未确认，需核实价格变动与适用规则；未计算或发放补差。',
                }, ensure_ascii=False)
        except SQLAlchemyError:
            return json.dumps({'error': '价保查询暂时不可用，请稍后重试'}, ensure_ascii=False)
    return check_price_protection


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


def customer_application_tools(user_id: str, session_id: str, message_id: str, user_token: str):
    """Bind write tools to the authenticated socket and its already accepted user message."""
    def apply(kind: str, order_id: str, reason: str = '', new_spec: str = '', title: str = '') -> str:
        order_id = order_id.strip()
        if not order_id or len(order_id) > 40:
            return json.dumps({'error': '请提供有效的订单号'}, ensure_ascii=False)
        # A retry of the same accepted message and order cannot create a second application.
        request_id = uuid5(NAMESPACE_URL, json.dumps(['agent-application', session_id, message_id, order_id, kind]))
        try:
            with SessionLocal() as db:
                # Serialize against logout and other account revocations before any write.
                db.scalar(select(User).where(User.id == user_id).with_for_update())
                user = user_from_token(db, user_token)
                if user.id != user_id:
                    raise HTTPException(401, '登录已失效')
                ticket = db.scalar(select(Ticket).where(
                    Ticket.session_id == session_id, Ticket.user_id == user_id).with_for_update())
                message = db.scalar(select(Message.id).where(
                    Message.message_id == message_id, Message.session_id == session_id,
                    Message.sender_type == 'USER', Message.sender_id == user_id))
                latest_user_message = db.scalar(select(Message.id).where(
                    Message.session_id == session_id, Message.sender_type == 'USER').order_by(Message.id.desc()).limit(1))
                if not ticket or ticket.status != 'AI_SERVING' or message is None or message != latest_user_message:
                    raise HTTPException(409, '当前消息已失效或会话已转人工，不能由智能客服办理')
                if kind == 'INVOICE':
                    item = create_invoice(order_id, InvoiceInput(requestId=request_id, invoiceTitle=title), user, db)
                    visible = {'id': item['id'], 'orderId': item['orderId'], 'status': item['status'], 'type': kind}
                    visible['note'] = '仅登记申请，未实际开具或发送发票。'
                else:
                    item = create_request(order_id, RequestInput(requestId=request_id, type=kind,
                                          reason=reason, newSpec=new_spec or None), user, db)
                    visible = {key: item[key] for key in ('requestNo', 'orderId', 'status', 'type')}
                    visible['note'] = '仅登记待人工处理申请，未确认资格、回寄地址或物流安排。'
                return json.dumps(visible, ensure_ascii=False)
        except HTTPException as error:
            if error.status_code == 401:
                return json.dumps({'error': '登录已失效，请重新登录'}, ensure_ascii=False)
            if error.status_code == 404:
                return json.dumps({'error': '订单不存在或无权办理'}, ensure_ascii=False)
            return json.dumps({'error': str(error.detail)}, ensure_ascii=False)
        except ValidationError:
            return json.dumps({'error': '申请信息不完整或超出长度限制'}, ensure_ascii=False)
        except SQLAlchemyError:
            return json.dumps({'error': '申请暂时无法提交，请稍后重试'}, ensure_ascii=False)

    @tool
    def request_invoice(order_id: str, invoice_title: str) -> str:
        """仅在客户明确要求申请发票且已提供本人订单号与发票抬头时使用。只登记待处理申请，不代表开具或发送。"""
        return apply('INVOICE', order_id, title=invoice_title)

    @tool
    def request_return(order_id: str, reason: str) -> str:
        """仅在客户明确要求退货且已提供本人订单号和原因时使用。只登记待人工处理申请，不代表同意或提供回寄地址。"""
        return apply('RETURN', order_id, reason=reason)

    @tool
    def request_exchange(order_id: str, reason: str, new_spec: str) -> str:
        """仅在客户明确要求换货且已提供本人订单号、原因和目标规格时使用。只登记待人工处理申请，不代表有库存或已发货。"""
        return apply('EXCHANGE', order_id, reason=reason, new_spec=new_spec)

    return [request_invoice, request_return, request_exchange]
