"""Operator view over recorded model invocations; only observed facts are reported."""
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import false, func, select
from sqlalchemy.orm import Session

from .admin import require_permission, result
from .db import get_db
from .models import AdminAccount, Message, ModelCallObservation, Ticket, User,AgentTurnObservation

router = APIRouter(prefix='/api/agent-call-stats')

# 本版只有客服端一条 Agent 链路，前端的来源、会话类型和智能体编码都以固定事实下发。
AGENT_CODE = 'customer-service'
AGENT_NAME = '智能客服'
TIME_FORMAT = '%Y-%m-%d %H:%M:%S'
PREVIEW_CHARS = 120
SOURCES = {'APP', 'ADMIN'}
SESSION_TYPES = {'CHAT', 'VIBE_CODING', 'EVALUATION'}
EXPERIMENT_ARMS = {'CONTROL', 'TREATMENT'}
GRANULARITIES = {'day', 'hour'}

# 未采集的制品版本以空串下发，前端统一显示为“—”，不伪造版本号。
VERSION_BINDING = {'datasetVersion': '', 'datasetFingerprint': '', 'modelVersion': '', 'promptVersion': '',
                   'agentVersion': '', 'knowledgeBaseVersion': '', 'toolVersion': '', 'judgeVersion': '',
                   'rubricVersion': ''}
CAPTURE_WARNINGS = ['只记录一次模型调用的开始、结束、状态与模型自报 Token，未采集提示词、回答原文快照和工具/检索明细',
                    '未配置模型价格，成本状态固定为 UNAVAILABLE']


can_view = require_permission('agent-call-stats:view', '没有调用统计权限')
can_delete = require_permission('agent-call-stats:delete', '没有调用统计权限')


def to_text(ms: int | None) -> str:
    return '' if ms is None else datetime.fromtimestamp(ms / 1000).strftime(TIME_FORMAT)


def parse_ms(text: str, field: str) -> int | None:
    if not text:
        return None
    try:
        return int(datetime.strptime(text.strip(), TIME_FORMAT).timestamp() * 1000)
    except ValueError:
        raise HTTPException(400, f'{field} 需要 yyyy-MM-dd HH:mm:ss 格式') from None


def validate(value: str, allowed: set[str], field: str, default: str = '') -> str:
    if value and value not in allowed:
        raise HTTPException(400, f'无效的{field}')
    return value or default


def span_of(observation: ModelCallObservation) -> int | None:
    if observation.finished_at_ms is None:
        return None
    return max(observation.finished_at_ms - observation.started_at_ms, 0)


def conditions(source: str, agent_code: str, session_type: str, request_id: str, session_id: str,
               trace_id: str, runtime_revision: str, experiment_id: int | None, experiment_arm: str,
               username: str, start_ms: int | None, end_ms: int | None) -> list:
    """Filters this build can honour; anything it never captured matches no row instead of being ignored."""
    items = []
    if source and source != 'APP':
        items.append(false())
    if agent_code and agent_code != AGENT_CODE:
        items.append(false())
    if session_type and session_type != 'CHAT':
        items.append(false())
    if trace_id or runtime_revision or experiment_arm or experiment_id is not None:
        items.append(false())
    if request_id:
        items.append(ModelCallObservation.id == request_id)
    if session_id:
        items.append(ModelCallObservation.session_id == session_id)
    if username:
        items.append(User.username == username)
    if start_ms is not None:
        items.append(ModelCallObservation.started_at_ms >= start_ms)
    if end_ms is not None:
        items.append(ModelCallObservation.started_at_ms <= end_ms)
    return items


def scoped(*columns, items: list):
    return (select(*columns).select_from(ModelCallObservation)
            .join(Ticket, Ticket.session_id == ModelCallObservation.session_id)
            .join(User, User.id == Ticket.user_id)
            .where(*items))


def message_texts(db: Session, observations: list[ModelCallObservation]) -> dict[str, tuple[str, str]]:
    return {identity:(link['question'].content if link['question'] else '',link['answer'].content if link['answer'] else '')
        for identity,link in answer_links(db,observations).items()}


def answer_links(db,observations):
    """Explicit reply links first; legacy association never crosses the next user question."""
    links={observation.id:{'question':None,'answer':None,'kind':'NOT_RECORDED'} for observation in observations}
    if not observations:
        return links
    questions = {message.message_id: message for message in db.scalars(
        select(Message).where(Message.message_id.in_([item.message_id for item in observations])))}
    messages=db.scalars(select(Message).where(Message.session_id.in_({item.session_id for item in observations}))
        .order_by(Message.id)).all()
    recorded_turns=set(db.scalars(select(AgentTurnObservation.message_id).where(
        AgentTurnObservation.message_id.in_([item.message_id for item in observations]))))
    for observation in observations:
        question = questions.get(observation.message_id)
        if question is None or question.sender_type!='USER' or question.session_id!=observation.session_id:
            continue
        linked=next((item for item in messages if item.sender_type=='BOT' and item.reply_to_message_id==question.message_id
            and item.session_id==question.session_id and item.ticket_id==question.ticket_id and item.id>question.id),None)
        next_question=next((item.id for item in messages if item.session_id==question.session_id and item.sender_type=='USER' and item.id>question.id),None)
        legacy=next((item for item in messages if item.sender_type=='BOT' and item.reply_to_message_id is None
            and item.session_id==question.session_id and item.ticket_id==question.ticket_id and item.id>question.id
            and (next_question is None or item.id<next_question)),None)
        if question.message_id in recorded_turns: legacy=None
        links[observation.id]={'question':question,'answer':linked or legacy,'kind':'RECORDED' if linked else 'LEGACY_INFERRED' if legacy else 'NOT_PERSISTED'}
    return links


def row_view(observation: ModelCallObservation, user_id: str, username: str,
             question: str, answer: str) -> dict:
    span = span_of(observation)
    return {'id': observation.id, 'requestId': observation.id, 'userId': user_id, 'username': username,
            'agentCode': AGENT_CODE, 'agentName': AGENT_NAME, 'sessionId': observation.session_id,
            'sessionType': 'CHAT', 'traceId': None, 'runtimeRevision': None, 'experimentId': None,
            'experimentRevision': None, 'experimentArm': None, 'experimentDeploymentId': None,
            'experimentBucket': None, 'question': question, 'answerPreview': answer[:PREVIEW_CHARS],
            'startTime': to_text(observation.started_at_ms), 'endTime': to_text(observation.finished_at_ms),
            'durationMs': span, 'modelMs': span, 'toolMs': 0, 'mcpMs': 0, 'skillMs': 0,
            'inputTokens': observation.input_tokens, 'outputTokens': observation.output_tokens,
            'totalTokens': observation.total_tokens, 'cachedTokens': None, 'modelReportedMs': None,
            'modelCostAmount': None, 'modelCostCurrency': None, 'modelCostStatus': 'UNAVAILABLE',
            'modelSegmentCount': 1, 'settledCostSegmentCount': 0, 'unsettledCostSegmentCount': 1}


def segment_view(observation: ModelCallObservation) -> dict:
    missing_usage = (observation.total_tokens is None and observation.input_tokens is None
                     and observation.output_tokens is None)
    if observation.status == 'SUCCEEDED':
        error = None
    elif observation.status == 'STARTED':
        error = '调用尚未结束'
    else:
        error = '模型调用失败，未采集错误详情'
    return {'seq': 1, 'kind': 'MODEL', 'name': observation.model_name,
            'startTime': to_text(observation.started_at_ms), 'durationMs': span_of(observation) or 0,
            'inputTokens': observation.input_tokens, 'outputTokens': observation.output_tokens,
            'cachedTokens': None, 'modelReportedMs': None, 'provider': None, 'deploymentId': None,
            'modelName': observation.model_name, 'priceId': None, 'currency': None, 'inputUnitPrice': None,
            'outputUnitPrice': None, 'cachedUnitPrice': None, 'pricingStatus': None, 'costAmount': None,
            'costCurrency': None, 'costStatus': 'USAGE_MISSING' if missing_usage else 'UNPRICED',
            'success': observation.status == 'SUCCEEDED', 'errorMsg': error}


@router.get('/page')
def page(source: str = '', username: str = '', agentCode: str = '', sessionType: str = '', requestId: str = '',
         sessionId: str = '', traceId: str = '', runtimeRevision: str = '', experimentId: int | None = None,
         experimentArm: str = '', startTime: str = '', endTime: str = '',
         pageNum: int = Query(default=1, ge=1),
         pageSize: int = Query(default=20, ge=1, le=100),
         _account: AdminAccount = Depends(can_view),
         db: Session = Depends(get_db)):
    items = conditions(validate(source, SOURCES, '调用来源'), agentCode,
                       validate(sessionType, SESSION_TYPES, '会话类型'), requestId, sessionId, traceId,
                       runtimeRevision, experimentId, validate(experimentArm, EXPERIMENT_ARMS, '实验臂'),
                       username, parse_ms(startTime, '开始时间'), parse_ms(endTime, '结束时间'))
    total = db.scalar(scoped(func.count(), items=items)) or 0
    records = db.execute(scoped(ModelCallObservation, Ticket.user_id, User.username, items=items)
                         .order_by(ModelCallObservation.started_at_ms.desc(), ModelCallObservation.id.desc())
                         .offset((pageNum - 1) * pageSize).limit(pageSize)).all()
    texts = message_texts(db, [record[0] for record in records])
    return result({'total': total, 'rows': [row_view(observation, user_id, username_value, *texts[observation.id])
                                            for observation, user_id, username_value in records]})


@router.get('/summary')
def summary(source: str = '', username: str = '', agentCode: str = '', sessionType: str = '', requestId: str = '',
            sessionId: str = '', traceId: str = '', runtimeRevision: str = '', experimentId: int | None = None,
            experimentArm: str = '', startTime: str = '', endTime: str = '',
            _account: AdminAccount = Depends(can_view),
            db: Session = Depends(get_db)):
    items = conditions(validate(source, SOURCES, '调用来源'), agentCode,
                       validate(sessionType, SESSION_TYPES, '会话类型'), requestId, sessionId, traceId,
                       runtimeRevision, experimentId, validate(experimentArm, EXPERIMENT_ARMS, '实验臂'),
                       username, parse_ms(startTime, '开始时间'), parse_ms(endTime, '结束时间'))
    span = ModelCallObservation.finished_at_ms - ModelCallObservation.started_at_ms
    total, avg_span, max_span, tokens, inputs = db.execute(scoped(
        func.count(), func.coalesce(func.avg(span), 0), func.coalesce(func.max(span), 0),
        func.coalesce(func.sum(ModelCallObservation.total_tokens), 0),
        func.coalesce(func.sum(ModelCallObservation.input_tokens), 0), items=items)).one()
    total = int(total)
    average = int(round(float(avg_span)))
    total_tokens = int(tokens)
    return result({'totalCalls': total, 'avgDurationMs': average, 'maxDurationMs': int(max_span or 0),
                   'avgModelMs': average, 'avgToolMs': 0, 'avgMcpMs': 0, 'avgSkillMs': 0,
                   'totalTokens': total_tokens,
                   'avgTotalTokens': int(round(total_tokens / total)) if total else 0,
                   'inputTokens': int(inputs), 'cachedTokens': 0, 'cacheHitRate': 0})


@router.get('/trend')
def trend(source: str = '', username: str = '', agentCode: str = '', sessionType: str = '', requestId: str = '',
          sessionId: str = '', traceId: str = '', runtimeRevision: str = '', experimentId: int | None = None,
          experimentArm: str = '', startTime: str = '', endTime: str = '',
          granularity: str = 'day',
          _account: AdminAccount = Depends(can_view),
          db: Session = Depends(get_db)):
    bucket_format = '%Y-%m-%d' if validate(granularity, GRANULARITIES, '统计粒度', 'day') == 'day' else '%Y-%m-%d %H:00'
    items = conditions(validate(source, SOURCES, '调用来源'), agentCode,
                       validate(sessionType, SESSION_TYPES, '会话类型'), requestId, sessionId, traceId,
                       runtimeRevision, experimentId, validate(experimentArm, EXPERIMENT_ARMS, '实验臂'),
                       username, parse_ms(startTime, '开始时间'), parse_ms(endTime, '结束时间'))
    records = db.execute(scoped(ModelCallObservation.started_at_ms,
                                ModelCallObservation.finished_at_ms - ModelCallObservation.started_at_ms,
                                ModelCallObservation.total_tokens, items=items)).all()
    buckets: dict[str, dict[str, int]] = {}
    for started, span, tokens in records:
        label = datetime.fromtimestamp(started / 1000).strftime(bucket_format)
        bucket = buckets.setdefault(label, {'count': 0, 'duration': 0, 'timed': 0, 'tokens': 0})
        bucket['count'] += 1
        bucket['tokens'] += tokens or 0
        if span is not None:
            bucket['duration'] += max(span, 0)
            bucket['timed'] += 1
    points = []
    for label in sorted(buckets):
        bucket = buckets[label]
        average = int(round(bucket['duration'] / bucket['timed'])) if bucket['timed'] else 0
        points.append({'bucket': label, 'count': bucket['count'], 'avgDurationMs': average,
                       'avgModelMs': average, 'avgToolMs': 0, 'avgMcpMs': 0, 'avgSkillMs': 0,
                       'totalTokens': bucket['tokens']})
    return result(points)


@router.get('/{callId}/replay-manifest')
def replay_manifest(callId: str, source: str = '',
                    _account: AdminAccount = Depends(can_view),
                    db: Session = Depends(get_db)):
    observation = find_observation(db, callId, source)
    question, answer = message_texts(db, [observation])[observation.id]
    row = row_view(observation, '', '', question, answer)
    return result({'schemaVersion': 1, 'mode': 'MOCK_DEFAULT', 'executable': False,
                   'executionBlockedReason': '未采集提示词、工具调用与检索快照，只能查看已记录事实，不执行重放',
                   'source': 'APP', 'callLogId': observation.id, 'traceId': None, 'requestId': observation.id,
                   'agentCode': AGENT_CODE, 'sessionType': 'CHAT', 'question': question, 'recordedAnswer': answer,
                   'startTime': row['startTime'], 'runtimeRevision': None, 'runtimeContentHash': None,
                   'experimentId': None, 'experimentRevision': None, 'experimentArm': None,
                   'experimentDeploymentId': None, 'experimentBucket': None,
                   'versionBinding': dict(VERSION_BINDING), 'segments': [segment_view(observation)],
                   'replaySnapshot': {'schemaVersion': 1, 'modelCalls': [], 'ragRetrievals': [], 'toolCalls': []},
                   'supportedModes': [], 'captureWarnings': CAPTURE_WARNINGS})


@router.get('/{callId}')
def detail(callId: str, source: str = '',
           _account: AdminAccount = Depends(can_view),
           db: Session = Depends(get_db)):
    observation = find_observation(db, callId, source)
    record = db.execute(scoped(Ticket.user_id, User.username,
                               items=[ModelCallObservation.id == callId])).one()
    question, answer = message_texts(db, [observation])[observation.id]
    row = row_view(observation, record.user_id, record.username, question, answer)
    return result({**row, 'answer': answer, 'runtimeContentHash': None,
                   'versionBinding': dict(VERSION_BINDING), 'segments': [segment_view(observation)]})


@router.delete('/{callId}')
def remove(callId: str, source: str = '', _account: AdminAccount = Depends(can_delete)):
    # 客服端记录是运行数据，后台只查不写；本版不存在后台来源的调用记录，因此没有可删除的行。
    if validate(source, SOURCES, '调用来源') != 'ADMIN':
        raise HTTPException(403, '客服端调用记录不可在后台删除')
    return result(False)


def find_observation(db: Session, call_id: str, source: str) -> ModelCallObservation:
    source = validate(source, SOURCES, '调用来源')
    if source == 'ADMIN':
        raise HTTPException(404, '调用记录不存在')
    observation = db.get(ModelCallObservation, call_id)
    if observation is None:
        raise HTTPException(404, '调用记录不存在')
    return observation
