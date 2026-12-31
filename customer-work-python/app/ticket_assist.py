"""Read-only, evidence-based fallback for the original operator assist panel."""
import hashlib
import struct

from sqlalchemy import select
from sqlalchemy.orm import Session

from .customer import now_ms
from .models import Message, Ticket

HISTORY_LIMIT = 30
MAX_TRANSCRIPT_UNITS = 12000
LABELS = {'USER': '用户', 'BOT': '机器人', 'AGENT': '坐席', 'SYSTEM': '系统'}


def _units(text: str) -> int:
    return len(text.encode('utf-16-le')) // 2


def _truncate(text: str, limit: int) -> str:
    if _units(text) <= limit:
        return text
    return text.encode('utf-16-le')[:limit * 2].decode('utf-16-le', errors='ignore') + '…'


def _version(messages: list[Message]) -> str:
    digest = hashlib.sha256()
    for message in messages:
        digest.update(struct.pack('>qq', message.id, message.created_at_ms))
        for field in (message.message_id, message.sender_type, message.content):
            encoded = (field or '').encode('utf-8')
            digest.update(struct.pack('>I', len(encoded)))
            digest.update(encoded)
    return 'summary-v1:' + digest.hexdigest()


def _suggestion(text: str) -> tuple[str, str]:
    if any(word in text for word in ('退款', '退货', '退钱')):
        return ('核对已发布的退款政策及订单状态；未核实前不承诺退款资格或到账时间，资金操作遵守人工审批。',
                '我会先核对您的订单和退款进度。请提供订单号及当前遇到的问题，具体处理条件和到账时间以核实结果为准。')
    if any(word in text for word in ('物流', '快递', '到哪了', '发货')):
        return ('以实际物流记录为依据；尚未查询时不声明已发货、已签收或预计到达时间。',
                '我会为您核对物流状态。请提供订单号或运单号，查到明确记录后再向您说明。')
    if any(word in text for word in ('投诉', '差评', '举报', '态度')):
        return ('注意情绪安抚，避免争辩和推诿；处理时效及升级路径以已发布规范为准。',
                '很抱歉这次体验让您不满意。请告诉我具体经过和希望得到的处理，我会为您核对并记录。')
    if any(word in text for word in ('发票', '开票')):
        return ('核对已发布的开票规则与订单记录；未完成受理前不声明已开票或承诺发送时间。',
                '我会先核对订单的开票情况。请确认需要的发票类型，具体开票条件和发送方式以核实结果为准。')
    return ('先澄清诉求，再核对已发布知识；缺少依据时保留待核实事项。',
            '请您补充一下具体遇到的问题和希望得到的帮助，我会根据可核实的信息为您处理。')


def read_assist(db: Session, ticket: Ticket) -> dict:
    history = list(reversed(db.scalars(select(Message).where(Message.session_id == ticket.session_id)
                                       .order_by(Message.id.desc()).limit(HISTORY_LIMIT)).all()))
    sources, remaining, truncated = [], MAX_TRANSCRIPT_UNITS, False
    for message in reversed(history):
        prefix = _units(LABELS.get(message.sender_type, '未知')) + 1 + bool(sources)
        if remaining <= prefix:
            truncated = True
            break
        content = message.content or ''
        available = remaining - prefix
        partial = _units(content) > available
        excerpt = (content.encode('utf-16-le')[-available * 2:].decode('utf-16-le', errors='ignore')
                   if partial else content)
        sources.append({'id': message.id, 'messageId': message.message_id, 'senderType': message.sender_type,
                        'excerpt': excerpt, 'createdAtMs': message.created_at_ms, 'truncated': partial})
        remaining -= prefix + _units(excerpt)
        if partial:
            truncated = True
            break
    sources.reverse()
    last_user = next((source['excerpt'] for source in reversed(sources)
                      if source['senderType'] == 'USER' and source['excerpt'].strip()), '')
    transcript = '\n'.join(f"{LABELS.get(source['senderType'], '未知')}：{source['excerpt']}" for source in sources)
    one_line = ('用户最新诉求：' + _truncate(last_user, 120) if last_user else
                _truncate(transcript, 120) if transcript.strip() else '暂无会话历史')
    next_step, suggested_reply = _suggestion(last_user)
    return {'ticketId': ticket.id, 'summary': {'oneLineSummary': one_line, 'userIntent': _truncate(last_user, 120),
            'emotion': None, 'triedSolutions': [], 'pendingIssues': [], 'suggestedNextStep': next_step,
            'suggestedReply': suggested_reply, 'fromModel': False,
            'evidence': {'version': _version(history), 'generatedAtMs': now_ms(), 'historyLimit': HISTORY_LIMIT,
                         'truncated': truncated, 'sources': sources}}}
