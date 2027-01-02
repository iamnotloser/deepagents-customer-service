"""Evidence chain for one customer-service model call: question, model facts, answer and business result."""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .admin import require_permission, result
from .admin_call_stats import AGENT_CODE, answer_links,message_texts, parse_ms, scoped, span_of, to_text
from .db import get_db
from .models import (AdminAccount, ApprovalRequest, CsatSurvey, ModelCallObservation, Ticket, TicketEvent, User,
    AgentTurnObservation,ToolExecutionObservation,KnowledgeRetrievalObservation)

router = APIRouter(prefix='/api/system/ai-audit')
can_view = require_permission('ai-audit:view', '没有 AI 审计权限')

STATUSES = {'STARTED', 'SUCCEEDED', 'FAILED'}
CAPTURE_WARNINGS = ['只记录模型调用的开始、结束、状态与自报 Token，未采集提示词、工具调用与模型错误详情',
                    '业务结果取自已提交的工单、退款审批与满意度事实，不推断未登记的处理']


@router.get('/page')
def page(keyword: str = '', sessionId: str = '', status: str = '', startTime: str = '', endTime: str = '',
         pageNum: int = Query(default=1, ge=1), pageSize: int = Query(default=10, ge=1, le=100),
         _account: AdminAccount = Depends(can_view), db: Session = Depends(get_db)):
    if status and status not in STATUSES:
        raise HTTPException(400, '无效的调用状态')
    items = []
    if keyword.strip():
        items.append(User.username.contains(keyword.strip(), autoescape=True))
    if sessionId.strip():
        items.append(ModelCallObservation.session_id == sessionId.strip())
    if status:
        items.append(ModelCallObservation.status == status)
    start, end = parse_ms(startTime, '开始时间'), parse_ms(endTime, '结束时间')
    if start is not None:
        items.append(ModelCallObservation.started_at_ms >= start)
    if end is not None:
        items.append(ModelCallObservation.started_at_ms <= end)
    total = db.scalar(scoped(func.count(), items=items)) or 0
    records = db.execute(scoped(ModelCallObservation, Ticket.user_id, User.username, Ticket.status, items=items)
                         .order_by(ModelCallObservation.started_at_ms.desc(), ModelCallObservation.id.desc())
                         .offset((pageNum - 1) * pageSize).limit(pageSize)).all()
    texts = message_texts(db, [record[0] for record in records])
    return result({'pageNum': pageNum, 'pageSize': pageSize, 'total': total, 'list': [
        {'id': observation.id, 'sessionId': observation.session_id, 'username': username,
         'question': texts[observation.id][0], 'answerPreview': texts[observation.id][1][:120],
         'modelName': observation.model_name, 'startTime': to_text(observation.started_at_ms),
         'durationMs': span_of(observation), 'inputTokens': observation.input_tokens,
         'outputTokens': observation.output_tokens, 'totalTokens': observation.total_tokens,
         'status': observation.status, 'ticketStatus': ticket_status}
        for observation, _user_id, username, ticket_status in records]})


@router.get('/{callId}')
def detail(callId: str, _account: AdminAccount = Depends(can_view), db: Session = Depends(get_db)):
    observation = db.get(ModelCallObservation, callId)
    if observation is None or observation.id!=callId:
        raise HTTPException(404, '调用记录不存在')
    ticket = db.scalar(select(Ticket).where(Ticket.session_id == observation.session_id))
    if ticket is None:
        raise HTTPException(409, '调用记录缺少对应工单，无法还原业务结果')
    username = db.scalar(select(User.username).where(User.id == ticket.user_id))
    question, answer = message_texts(db, [observation])[observation.id]
    link=answer_links(db,[observation])[observation.id]
    if not link['question'] or link['question'].sender_id!=ticket.user_id or link['question'].ticket_id!=ticket.id:
        raise HTTPException(409,'调用记录的问题归属不一致')
    turn=db.get(AgentTurnObservation,observation.message_id)
    if turn and (turn.message_id!=observation.message_id or turn.session_id!=ticket.session_id or turn.user_id!=ticket.user_id):
        raise HTTPException(409,'调用轮次归属不一致')
    tool_total=db.scalar(select(func.count()).select_from(ToolExecutionObservation).where(ToolExecutionObservation.message_id==observation.message_id)) if turn else 0
    tools=db.scalars(select(ToolExecutionObservation).where(ToolExecutionObservation.message_id==observation.message_id)
        .order_by(ToolExecutionObservation.started_at_ms,ToolExecutionObservation.id).limit(200)).all() if turn else []
    recalls=db.scalars(select(KnowledgeRetrievalObservation).where(KnowledgeRetrievalObservation.message_id==observation.message_id,
        KnowledgeRetrievalObservation.session_id==ticket.session_id,KnowledgeRetrievalObservation.user_id==ticket.user_id)
        .order_by(KnowledgeRetrievalObservation.started_at_ms,KnowledgeRetrievalObservation.id).limit(200)).all()
    warnings=['模型、工具和检索按本轮客户问题关联；多个模型片段可能共享同一轮工具记录',
        '工具日志只记录执行状态与耗时，不保留参数、结果正文或模型内部推理',
        '工具正常返回不等于业务办理成功；业务结果按会话展示，不声明由本轮触发']
    if not turn: warnings.append('旧记录没有完整轮次采集标记，空列表不代表未执行')
    if link['kind']=='LEGACY_INFERRED': warnings.append('旧回复按消息顺序推定关联，未保存明确回复关系')
    if turn and (turn.tool_capture_status!='COMPLETE' or turn.knowledge_capture_status!='COMPLETE'): warnings.append('本轮采集未完成或存在缺失')
    events = db.scalars(select(TicketEvent).where(TicketEvent.ticket_id == ticket.id).order_by(TicketEvent.id)).all()
    approvals = db.scalars(select(ApprovalRequest).where(ApprovalRequest.session_id == observation.session_id)
                           .order_by(ApprovalRequest.created_at_ms)).all()
    csat = db.get(CsatSurvey, observation.session_id)
    return result({
        'id': observation.id, 'sessionId': observation.session_id, 'username': username,
        'agentCode': AGENT_CODE, 'question': question, 'answer': answer, 'modelName': observation.model_name,
        'startTime': to_text(observation.started_at_ms), 'endTime': to_text(observation.finished_at_ms),
        'durationMs': span_of(observation), 'status': observation.status,
        'inputTokens': observation.input_tokens, 'outputTokens': observation.output_tokens,
        'totalTokens': observation.total_tokens,
        'ticket': {'id': ticket.id, 'status': ticket.status, 'category': ticket.category,
                   'priority': ticket.priority, 'assignee': ticket.assignee, 'resolveNote': ticket.resolve_note,
                   'updatedAt': to_text(ticket.updated_at_ms)},
        'events': [{'eventType': event.event_type, 'fromStatus': event.from_status, 'toStatus': event.to_status,
                    'actorType': event.actor_type, 'actorId': event.actor_id, 'note': event.note,
                    'createdAt': to_text(event.created_at_ms)} for event in events],
        'approvals': [{'id': item.id, 'type': item.type, 'status': item.status, 'reason': item.reason,
                       'decidedBy': item.operator, 'decisionNote': item.decision_note,
                       'executionStatus': item.execution_status, 'createdAt': to_text(item.created_at_ms),
                       'decidedAt': to_text(item.decided_at_ms)} for item in approvals],
        'csat': None if csat is None else {'score': csat.score, 'comment': csat.comment,
                                           'invitedAt': to_text(csat.invited_at_ms),
                                           'submittedAt': to_text(csat.submitted_at_ms) or None},
        'turnCapture':None if turn is None else {'messageId':turn.message_id,'status':turn.status,'agentId':turn.agent_id,
            'agentRevision':turn.agent_revision,'promptFingerprint':turn.prompt_fingerprint,'toolCaptureStatus':turn.tool_capture_status,
            'knowledgeCaptureStatus':turn.knowledge_capture_status},
        'answerAssociation':{'status':link['kind'],'messageId':link['answer'].message_id if link['answer'] else None},
        'toolsTotal':tool_total,'toolsTruncated':tool_total>len(tools),
        'tools':[{'id':row.id,'name':row.tool_name,'kind':row.tool_kind,'status':row.status,
            'startedAt':to_text(row.started_at_ms),'durationMs':None if row.finished_at_ms is None else max(0,row.finished_at_ms-row.started_at_ms)} for row in tools],
        'knowledge':[{'id':row.id,'kind':row.retrieval_kind,'status':row.status,'hitCount':row.hit_count,'targetCount':row.target_count,
            'errorCode':row.error_code,'durationMs':max(0,row.finished_at_ms-row.started_at_ms)} for row in recalls],
        'captureWarnings': warnings})
