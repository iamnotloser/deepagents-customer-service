"""Business outcome board derived from recorded calls, tickets, handoff events and CSAT facts."""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from .admin import require_permission, result
from .admin_call_stats import AGENT_CODE
from .db import get_db
from .models import AdminAccount, CsatSurvey, Message, ModelCallObservation, Ticket, TicketEvent

router = APIRouter(prefix='/api/business-outcomes')
can_view = require_permission('business-outcome:view', '没有业务结果查看权限')

DEFINITIONS = {
    'observedSession': '窗口内至少有一条模型调用记录的会话',
    'successfulSession': '该会话全部模型调用均为 SUCCEEDED',
    'autoResolvedProxy': '技术调用全部成功且没有转人工事实；这是代理指标，不代表用户确认解决',
    'handoffSession': '工单存在 REQUEST_HANDOFF 事件',
    'userConfirmed': '工单存在 CONFIRM 事件；分母为坐席提交完成（MARK_RESOLVED）的会话',
    'repeatQuestion': '同一窗口内问题文本去除首尾空白后重复出现的次数',
    'csat': '会话级满意度邀请与提交记录',
    'token': '模型显式上报的 Token 合计，缺失不计入',
    'cost': '未配置模型价格，成本不可用',
}
TOKEN_COMPLETE = {'status': 'COMPLETE', 'reason': '全部调用都上报了 Token'}
TOKEN_PARTIAL = {'status': 'PARTIAL', 'reason': '部分调用未上报 Token'}
TOKEN_EMPTY = {'status': 'UNAVAILABLE', 'reason': '窗口内没有 Token 事实'}
COST_UNAVAILABLE = {'status': 'UNAVAILABLE', 'reason': '本版没有模型价格配置，不计算成本'}


def check_window(from_ms: int, to_ms: int) -> tuple[int, int]:
    if from_ms < 0 or to_ms <= from_ms:
        raise HTTPException(400, '统计时间范围无效')
    return from_ms, to_ms


def rate(part: int, total: int) -> float:
    return part / total if total else 0.0


def collect(db: Session, start: int, end: int, agent_code: str) -> list[dict]:
    """窗口内的会话事实：一条模型调用算一次提问，工单事件提供转人工与确认，满意度取会话级记录。"""
    if agent_code and agent_code != AGENT_CODE:
        return []
    observations = db.scalars(select(ModelCallObservation).where(
        ModelCallObservation.started_at_ms >= start, ModelCallObservation.started_at_ms <= end)).all()
    if not observations:
        return []
    sessions = sorted({item.session_id for item in observations})
    tickets = {ticket.session_id: ticket for ticket in db.scalars(
        select(Ticket).where(Ticket.session_id.in_(sessions)))}
    ticket_sessions = {ticket.id: ticket.session_id for ticket in tickets.values()}
    events: dict[str, set[str]] = {}
    if ticket_sessions:
        for event in db.scalars(select(TicketEvent).where(TicketEvent.ticket_id.in_(list(ticket_sessions)))):
            events.setdefault(ticket_sessions[event.ticket_id], set()).add(event.event_type)
    texts = {message.message_id: message.content for message in db.scalars(
        select(Message).where(Message.message_id.in_([item.message_id for item in observations])))}
    surveys = {item.session_id: item for item in db.scalars(
        select(CsatSurvey).where(CsatSurvey.session_id.in_(sessions)))}

    grouped: dict[str, list[ModelCallObservation]] = {}
    for item in observations:
        grouped.setdefault(item.session_id, []).append(item)

    records = []
    for session_id in sessions:
        calls = grouped[session_id]
        known = [call.total_tokens for call in calls if call.total_tokens is not None]
        successful = all(call.status == 'SUCCEEDED' for call in calls)
        handed_off = 'REQUEST_HANDOFF' in events.get(session_id, set())
        survey = surveys.get(session_id)
        records.append({
            'sessionId': session_id, 'agentCodes': AGENT_CODE,
            'firstCallAtMs': min(call.started_at_ms for call in calls),
            'lastCallAtMs': max(call.started_at_ms for call in calls),
            'callCount': len(calls), 'successful': successful, 'handedOff': handed_off,
            'autoResolvedProxy': successful and not handed_off,
            'totalTokens': sum(known) if known else None,
            'tokenAvailability': TOKEN_COMPLETE if known and len(known) == len(calls)
            else TOKEN_PARTIAL if known else TOKEN_EMPTY,
            'modelCost': None, 'costCurrency': None, 'costAvailability': COST_UNAVAILABLE,
            'csatScore': survey.score if survey else None,
            '_questions': [texts.get(call.message_id) for call in calls],
            '_confirmed': 'CONFIRM' in events.get(session_id, set()),
            '_confirmRequested': 'MARK_RESOLVED' in events.get(session_id, set()),
            '_survey': survey,
        })
    return records


def summarize(records: list[dict], start: int, end: int) -> dict:
    total = len(records)
    successful = sum(1 for record in records if record['successful'])
    proxy = sum(1 for record in records if record['autoResolvedProxy'])
    handoff = sum(1 for record in records if record['handedOff'])
    confirm_requested = sum(1 for record in records if record['_confirmRequested'])
    confirmed = sum(1 for record in records if record['_confirmed'])
    questions = [text.strip() for record in records for text in record['_questions'] if text]
    invited = [record['_survey'] for record in records if record['_survey']]
    responded = [survey for survey in invited if survey.score is not None]
    scores = [survey.score for survey in responded]
    tokens_known = [record['totalTokens'] for record in records if record['totalTokens'] is not None]
    return {
        'tenantId': 'default', 'agentCode': AGENT_CODE, 'fromMs': start, 'toMs': end,
        'generatedAtMs': end, 'dataSource': 'local-model-call-observations',
        'totalSessions': total, 'successfulSessions': successful,
        'successfulSessionRate': rate(successful, total),
        'autoResolvedProxySessions': proxy, 'autoResolvedProxyRate': rate(proxy, total),
        'handoffSessions': handoff, 'handoffRate': rate(handoff, total),
        'confirmRequestedSessions': confirm_requested, 'userConfirmedSessions': confirmed,
        'userConfirmedRate': rate(confirmed, confirm_requested) if confirm_requested else None,
        'askedQuestions': len(questions), 'repeatedQuestions': len(questions) - len(set(questions)),
        'repeatedQuestionRate': (len(questions) - len(set(questions))) / len(questions) if questions else None,
        'totalCalls': sum(record['callCount'] for record in records),
        'totalTokens': sum(tokens_known) if tokens_known else None,
        'tokenAvailability': TOKEN_COMPLETE if len(tokens_known) == sum(r['callCount'] for r in records)
        and tokens_known else TOKEN_PARTIAL if tokens_known else TOKEN_EMPTY,
        'csatInvitedSessions': len(invited), 'csatRespondedSessions': len(responded),
        'csatResponseRate': rate(len(responded), len(invited)),
        'csatUnansweredRate': rate(len(invited) - len(responded), len(invited)) if invited else None,
        'averageCsat': round(sum(scores) / len(scores), 2) if scores else None,
        'csatSatisfiedRate': rate(sum(1 for score in scores if score >= 4), len(scores)),
        'totalCost': None, 'costCurrency': None, 'costPerAutoResolvedSession': None,
        'costAvailability': COST_UNAVAILABLE, 'costPerAutoResolvedAvailability': COST_UNAVAILABLE,
        'definitions': DEFINITIONS,
    }


@router.get('/summary')
def summary(fromMs: int, toMs: int, agentCode: str = '',
            _account: AdminAccount = Depends(can_view), db: Session = Depends(get_db)):
    start, end = check_window(fromMs, toMs)
    return result(summarize(collect(db, start, end, agentCode), start, end))


@router.get('/sessions')
def sessions(fromMs: int, toMs: int, agentCode: str = '', page: int = Query(default=1, ge=1),
             size: int = Query(default=20, ge=1, le=100),
             _account: AdminAccount = Depends(can_view), db: Session = Depends(get_db)):
    start, end = check_window(fromMs, toMs)
    records = collect(db, start, end, agentCode)
    ordered = sorted(records, key=lambda item: item['lastCallAtMs'], reverse=True)
    page_records = ordered[(page - 1) * size: page * size]
    return result({'total': len(ordered), 'page': page, 'size': size,
                   'records': [{key: value for key, value in record.items() if not key.startswith('_')}
                               for record in page_records]})
