from .models import ApprovalRequest, CsatSurvey, Message, MessageFeedback, Order, Ticket, TicketEvent


def ticket_view(t: Ticket) -> dict:
    return {'id': t.id, 'sessionId': t.session_id, 'userId': t.user_id, 'title': t.title,
            'category': t.category, 'priority': t.priority, 'status': t.status, 'assignee': t.assignee,
            'handoffReason': t.handoff_reason, 'resolveNote': t.resolve_note, 'reopenCount': t.reopen_count,
            'createdAtMs': t.created_at_ms, 'updatedAtMs': t.updated_at_ms}


def event_view(e: TicketEvent) -> dict:
    return {'eventType': e.event_type, 'fromStatus': e.from_status, 'toStatus': e.to_status,
            'actorType': e.actor_type, 'note': e.note, 'createdAtMs': e.created_at_ms}


def message_view(m: Message) -> dict:
    from .answer_evidence import decode
    output={'id': m.id, 'messageId': m.message_id, 'sessionId': m.session_id, 'ticketId': m.ticket_id,
            'senderType': m.sender_type, 'senderId': m.sender_id, 'content': m.content,
            'clientMsgId': m.client_msg_id, 'createdAtMs': m.created_at_ms}
    evidence=decode(m.answer_evidence_json) if m.sender_type=='BOT' else None
    if evidence:
        output.update(citations=[citation.model_dump() for citation in evidence.citations],taskPlan=[],finishReason=evidence.finishReason)
    return output


def feedback_view(f: MessageFeedback) -> dict:
    return {'messageId': f.message_id, 'sessionId': f.session_id, 'type': f.type,
            'comment': f.comment, 'createdAtMs': f.created_at_ms}


def csat_view(s: CsatSurvey) -> dict:
    answered = s.score is not None
    return {'sessionId': s.session_id, 'scopeId': s.scope_id, 'score': s.score, 'comment': s.comment,
            'invitedAtMs': s.invited_at_ms, 'submittedAtMs': s.submitted_at_ms,
            'answered': answered, 'satisfied': answered and s.score >= 4}


STATUS_LABELS = {'UNPAID': '待支付', 'PAID': '已支付', 'PENDING_SHIPMENT': '待发货',
                 'SHIPPED': '已发货', 'DELIVERED': '已签收', 'CANCELLED': '已取消', 'REFUNDED': '已退款'}

def order_view(o: Order) -> dict:
    return {'orderId': o.id, 'productId': 'DEMO-PRODUCT', 'productName': o.product_name,
            'amount': o.amount, 'status': STATUS_LABELS.get(o.status, o.status), 'receiverAddr': o.receiver_addr,
            'logisticsTrace': o.logistics_trace, 'createdAtMs': o.created_at_ms}


def refund_approval_view(a: ApprovalRequest) -> dict:
    """用户可见的退款办理事实：审批与执行状态分别返回，不推断是否到账。"""
    return {'id': a.id, 'orderId': a.order_id, 'amount': a.amount, 'approvalStatus': a.status,
            'executionStatus': a.execution_status, 'createdAtMs': a.created_at_ms,
            'decidedAtMs': a.decided_at_ms}
