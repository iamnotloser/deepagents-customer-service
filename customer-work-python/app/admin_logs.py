"""Read-only operation log composed from the audit facts this build already keeps."""
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from .admin import require_permission, result
from .db import get_db
from .models import AdminAccount, AfterSalesRequest, ApprovalRequest, FaqChangeEvent, InvoiceRequest, OrderActionAudit, TicketEvent

router = APIRouter(prefix='/api/system')
can_view = require_permission('operation-log:view', '没有操作日志权限')

TIME_FORMAT = '%Y-%m-%d %H:%M:%S'
ORDER_ACTIONS = {'MODIFY_ADDRESS': '修改收货地址', 'CANCEL': '取消订单'}
TICKET_ACTIONS = {'CLAIM': '接单', 'REPLY': '回复客户', 'HOLD': '挂起工单', 'RESUME': '恢复工单',
                  'TRANSFER': '转派工单', 'MARK_RESOLVED': '提交完成', 'CLOSE': '关闭工单',
                  'PRIORITY_CHANGE': '调整优先级', 'CATEGORY_CHANGE': '调整分类'}
AFTER_SALES_TYPES = {'REFUND': '退款', 'RETURN': '退货', 'EXCHANGE': '换货'}
AFTER_SALES_STATES = {'APPROVED': '通过', 'DENIED': '拒绝', 'COMPLETED': '完成'}
INVOICE_STATES = {'ISSUED': '发票开具', 'REJECTED': '发票驳回'}


def create_time(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000).strftime(TIME_FORMAT)


def fact(operator: str | None, operation: str, target: str | None, event_id: str, created_at_ms: int,
         method: str = 'POST') -> dict:
    return {'operator': operator, 'operation': operation, 'target': target, 'eventId': event_id,
            'created_at_ms': created_at_ms, 'method': method}


def collect(db: Session) -> list[dict]:
    """租户内只有一份数据，操作记录直接来自已提交的订单审计、工单事件、审批和售后处理结果。"""
    facts = [fact(audit.admin_id, ORDER_ACTIONS.get(audit.action, audit.action), audit.order_id,
                  f'ORDER-{audit.id}', audit.created_at_ms)
             for audit in db.scalars(select(OrderActionAudit))]
    facts += [fact(event.actor_id, TICKET_ACTIONS.get(event.event_type, event.event_type), event.ticket_id,
                   f'TICKET-{event.id}', event.created_at_ms)
              for event in db.scalars(select(TicketEvent).where(TicketEvent.actor_type == 'AGENT'))]
    facts += [fact(item.operator, '退款审批' + ('通过' if item.status == 'APPROVED' else '拒绝'),
                   item.order_id or item.refund_no, f'APPROVAL-{item.id}', item.decided_at_ms)
              for item in db.scalars(select(ApprovalRequest).where(ApprovalRequest.decided_at_ms > 0))]
    facts += [fact(item.operator, AFTER_SALES_TYPES.get(item.type, item.type) + '申请'
                   + AFTER_SALES_STATES.get(item.status, item.status), item.refund_no,
                   f'AFTER-SALES-{item.refund_no}', item.handled_at_ms)
              for item in db.scalars(select(AfterSalesRequest).where(AfterSalesRequest.handled_at_ms > 0))]
    facts += [fact(item.operator, INVOICE_STATES.get(item.status, '发票处理'), item.order_id,
                   f'INVOICE-{item.id}', item.handled_at_ms)
              for item in db.scalars(select(InvoiceRequest).where(InvoiceRequest.handled_at_ms > 0))]
    facts += [fact(event.actor_id, {'CREATE': '新建 FAQ', 'UPDATE': '修改 FAQ', 'DELETE': '删除 FAQ'}.get(event.action, event.action),
                   str(event.faq_id), f'FAQ-{event.id}', event.created_at_ms)
              for event in db.scalars(select(FaqChangeEvent))]

    operators = {item['operator'] for item in facts if item['operator']}
    names = dict(db.execute(select(AdminAccount.id, AdminAccount.username)
                            .where(AdminAccount.id.in_(operators))).all()) if operators else {}
    facts.sort(key=lambda item: item['created_at_ms'], reverse=True)
    return [{'id': index + 1, 'userId': None, 'username': names.get(item['operator']) or item['operator'],
             'operation': item['operation'], 'method': item['method'], 'target': item['target'],
             'params': None, 'result': 1, 'errorMsg': None, 'ip': None, 'eventId': item['eventId'],
             'auditStatus': 'COMPLETED', 'retentionUntil': None,
             'createTime': create_time(item['created_at_ms'])}
            for index, item in enumerate(facts)]


@router.get('/log')
def page(keyword: str = '', pageNum: int = Query(default=1, ge=1),
         pageSize: int = Query(default=10, ge=1, le=100),
         _account: AdminAccount = Depends(can_view), db: Session = Depends(get_db)):
    rows = collect(db)
    if keyword.strip():
        rows = [row for row in rows if keyword.strip() in (row['username'] or '')]
    start = (pageNum - 1) * pageSize
    return result({'pageNum': pageNum, 'pageSize': pageSize, 'total': len(rows),
                   'list': rows[start:start + pageSize]})
