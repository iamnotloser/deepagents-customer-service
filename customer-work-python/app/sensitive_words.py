"""本地敏感词词库、客服输入输出处置与命中流水。"""
import json
import re
import unicodedata
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .admin import require_permission, result
from .customer import now_ms
from .db import get_db
from .models import AdminAccount, SensitiveWord, SensitiveWordHitLog

router = APIRouter(prefix='/api/contentguard')
CATEGORIES = ('POLITICS', 'PORN', 'ABUSE', 'COMPETITOR', 'CUSTOM')
ACTIONS = ('BLOCK', 'MASK', 'REVIEW')
SEVERITY = {'REVIEW': 1, 'MASK': 2, 'BLOCK': 3}
BLOCKED_OUTPUT = '抱歉，该回复包含不适合展示的内容，已被拦截。'
BLOCKED_INPUT_MESSAGE = '消息包含敏感内容，已被拦截，请修改后重试'
CHINA_TZ = timezone(timedelta(hours=8))

can_view = require_permission('sensitive-word:view', '没有敏感词查看权限')
can_add = require_permission('sensitive-word:add', '没有敏感词新增权限')
can_edit = require_permission('sensitive-word:edit', '没有敏感词编辑权限')
can_delete = require_permission('sensitive-word:delete', '没有敏感词删除权限')
can_view_hit_log = require_permission('sensitive-hit-log:view', '没有命中看板查看权限')


class SensitiveWordInput(BaseModel):
    word: str = Field(max_length=128)
    category: str = Field(max_length=32)
    action: str = Field(max_length=16)
    enabled: bool = True


def word_view(item: SensitiveWord) -> dict:
    return {'id': item.id, 'word': item.word, 'category': item.category, 'action': item.action,
            'enabled': bool(item.enabled), 'createdAtMs': item.created_at_ms, 'updatedAtMs': item.updated_at_ms}


def hit_log_view(item: SensitiveWordHitLog) -> dict:
    return {'id': item.id, 'direction': item.direction, 'action': item.action,
            'words': json.loads(item.words_json), 'categories': json.loads(item.categories_json),
            'hitCount': item.hit_count, 'agentName': item.agent_name, 'sessionId': item.session_id,
            'userId': item.user_id, 'snippet': item.snippet, 'createdAtMs': item.created_at_ms}


def normalize_word(value: str) -> str:
    return unicodedata.normalize('NFKC', value).lower()


def validate_word_input(data: SensitiveWordInput) -> tuple[str, str, str]:
    word = data.word.strip()
    if not word:
        raise HTTPException(400, '敏感词不能为空')
    if len(word) > 128:
        raise HTTPException(400, '敏感词不能超过 128 个字符')
    if data.category not in CATEGORIES:
        raise HTTPException(400, '敏感词类目不正确')
    if data.action not in ACTIONS:
        raise HTTPException(400, '敏感词处置动作不正确')
    return word, data.category, data.action


def ensure_unique(db: Session, word: str, account_id: int | None = None) -> None:
    query = select(SensitiveWord.id).where(SensitiveWord.word == word)
    if account_id is not None:
        query = query.where(SensitiveWord.id != account_id)
    if db.scalar(query):
        raise HTTPException(409, '该敏感词已存在')


@router.get('/sensitive-word/categories')
def categories(_account: AdminAccount = Depends(can_view)):
    return result(list(CATEGORIES))


@router.get('/sensitive-word/actions')
def actions(_account: AdminAccount = Depends(can_view)):
    return result(list(ACTIONS))


@router.get('/sensitive-word/page')
def page_words(pageNum: int = Query(default=1, ge=1), pageSize: int = Query(default=10, ge=1, le=100),
               keyword: str | None = None, category: str | None = None, action: str | None = None,
               status: int | None = Query(default=None, ge=0, le=1),
               _account: AdminAccount = Depends(can_view), db: Session = Depends(get_db)):
    conditions = []
    if keyword and keyword.strip():
        conditions.append(func.lower(SensitiveWord.word).contains(keyword.strip().lower()))
    if category:
        conditions.append(SensitiveWord.category == category)
    if action:
        conditions.append(SensitiveWord.action == action)
    if status is not None:
        conditions.append(SensitiveWord.enabled.is_(status == 1))
    total = db.scalar(select(func.count()).select_from(SensitiveWord).where(*conditions))
    rows = db.scalars(select(SensitiveWord).where(*conditions)
        .order_by(SensitiveWord.updated_at_ms.desc(), SensitiveWord.id.desc())
        .offset((pageNum - 1) * pageSize).limit(pageSize)).all()
    return result({'pageNum': pageNum, 'pageSize': pageSize, 'total': total,
                   'list': [word_view(item) for item in rows]})


@router.post('/sensitive-word')
def create_word(data: SensitiveWordInput, _account: AdminAccount = Depends(can_add),
                db: Session = Depends(get_db)):
    word, category, action = validate_word_input(data)
    ensure_unique(db, word)
    timestamp = now_ms()
    db.add(SensitiveWord(word=word, category=category, action=action, enabled=data.enabled,
                         created_at_ms=timestamp, updated_at_ms=timestamp))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, '该敏感词已存在') from None
    return result(None)


@router.put('/sensitive-word/{word_id}')
def update_word(word_id: int, data: SensitiveWordInput, _account: AdminAccount = Depends(can_edit),
                db: Session = Depends(get_db)):
    item = db.get(SensitiveWord, word_id)
    if not item:
        raise HTTPException(404, '敏感词不存在')
    word, category, action = validate_word_input(data)
    ensure_unique(db, word, word_id)
    item.word = word
    item.category = category
    item.action = action
    item.enabled = data.enabled
    item.updated_at_ms = now_ms()
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, '该敏感词已存在') from None
    return result(None)


@router.put('/sensitive-word/{word_id}/enabled')
def toggle_word(word_id: int, enabled: bool, _account: AdminAccount = Depends(can_edit),
                db: Session = Depends(get_db)):
    item = db.get(SensitiveWord, word_id)
    if not item:
        raise HTTPException(404, '敏感词不存在')
    item.enabled = enabled
    item.updated_at_ms = now_ms()
    db.commit()
    return result(None)


@router.delete('/sensitive-word/{word_id}')
def delete_word(word_id: int, _account: AdminAccount = Depends(can_delete), db: Session = Depends(get_db)):
    item = db.get(SensitiveWord, word_id)
    if not item:
        raise HTTPException(404, '敏感词不存在')
    db.delete(item)
    db.commit()
    return result(None)


@router.post('/sensitive-word/import')
def import_words(lines: list[str], _account: AdminAccount = Depends(can_add), db: Session = Depends(get_db)):
    if len(lines) > 2000:
        raise HTTPException(400, '单次导入不能超过 2000 行')
    parsed: dict[str, tuple[str, str]] = {}
    for index, raw in enumerate(lines, 1):
        line = raw.strip()
        if not line:
            continue
        parts = [part.strip() for part in line.split(',')]
        if len(parts) > 3:
            raise HTTPException(400, f'第 {index} 行格式不正确')
        word = parts[0]
        category = parts[1] if len(parts) > 1 and parts[1] else 'CUSTOM'
        action = parts[2] if len(parts) > 2 and parts[2] else 'BLOCK'
        if not word or len(word) > 128:
            raise HTTPException(400, f'第 {index} 行敏感词为空或超过 128 个字符')
        if category not in CATEGORIES:
            raise HTTPException(400, f'第 {index} 行类目不正确')
        if action not in ACTIONS:
            raise HTTPException(400, f'第 {index} 行动作不正确')
        parsed[word] = (category, action)
    if not parsed:
        return result(0)
    existing = {item.word: item for item in db.scalars(
        select(SensitiveWord).where(SensitiveWord.word.in_(list(parsed.keys())))).all()}
    timestamp = now_ms()
    for word, (category, action) in parsed.items():
        item = existing.get(word)
        if item:
            item.category = category
            item.action = action
            item.updated_at_ms = timestamp
        else:
            db.add(SensitiveWord(word=word, category=category, action=action, enabled=True,
                                 created_at_ms=timestamp, updated_at_ms=timestamp))
    db.commit()
    return result(len(parsed))


@router.get('/sensitive-word/export')
def export_words(_account: AdminAccount = Depends(can_view), db: Session = Depends(get_db)):
    rows = db.scalars(select(SensitiveWord).order_by(SensitiveWord.id)).all()
    return result([f'{item.word},{item.category},{item.action}' for item in rows])


def hit_log_conditions(keyword: str | None, direction: str | None, action: str | None,
                       session_id: str | None, start_ms: int | None, end_ms: int | None) -> list:
    conditions = []
    if keyword and keyword.strip():
        conditions.append(func.lower(SensitiveWordHitLog.words_text).contains(keyword.strip().lower()))
    if direction:
        conditions.append(SensitiveWordHitLog.direction == direction)
    if action:
        conditions.append(SensitiveWordHitLog.action == action)
    if session_id and session_id.strip():
        conditions.append(SensitiveWordHitLog.session_id == session_id.strip())
    if start_ms is not None:
        conditions.append(SensitiveWordHitLog.created_at_ms >= start_ms)
    if end_ms is not None:
        conditions.append(SensitiveWordHitLog.created_at_ms <= end_ms)
    return conditions


@router.get('/hit-log/page')
def page_hit_logs(pageNum: int = Query(default=1, ge=1), pageSize: int = Query(default=10, ge=1, le=100),
                  keyword: str | None = None, direction: str | None = None, action: str | None = None,
                  sessionId: str | None = None, startMs: int | None = None, endMs: int | None = None,
                  _account: AdminAccount = Depends(can_view_hit_log), db: Session = Depends(get_db)):
    conditions = hit_log_conditions(keyword, direction, action, sessionId, startMs, endMs)
    total = db.scalar(select(func.count()).select_from(SensitiveWordHitLog).where(*conditions))
    rows = db.scalars(select(SensitiveWordHitLog).where(*conditions)
        .order_by(SensitiveWordHitLog.created_at_ms.desc(), SensitiveWordHitLog.id.desc())
        .offset((pageNum - 1) * pageSize).limit(pageSize)).all()
    return result({'pageNum': pageNum, 'pageSize': pageSize, 'total': total,
                   'list': [hit_log_view(item) for item in rows]})


@router.get('/hit-log/stats')
def hit_log_stats(keyword: str | None = None, direction: str | None = None, action: str | None = None,
                  sessionId: str | None = None, startMs: int | None = None, endMs: int | None = None,
                  _account: AdminAccount = Depends(can_view_hit_log), db: Session = Depends(get_db)):
    conditions = hit_log_conditions(keyword, direction, action, sessionId, startMs, endMs)
    rows = db.scalars(select(SensitiveWordHitLog).where(*conditions)
        .order_by(SensitiveWordHitLog.created_at_ms)).all()
    action_totals: dict[str, int] = {}
    direction_totals: dict[str, int] = {}
    word_totals: dict[str, int] = {}
    trend_totals: dict[str, int] = {}
    granularity = 'hour' if (startMs is not None and endMs is not None
                             and endMs - startMs <= 48 * 3600 * 1000) else 'day'
    for item in rows:
        action_totals[item.action] = action_totals.get(item.action, 0) + item.hit_count
        direction_totals[item.direction] = direction_totals.get(item.direction, 0) + item.hit_count
        for word in json.loads(item.words_json):
            word_totals[word] = word_totals.get(word, 0) + 1
        moment = datetime.fromtimestamp(item.created_at_ms / 1000, tz=CHINA_TZ)
        label = moment.strftime('%Y-%m-%d %H:00' if granularity == 'hour' else '%Y-%m-%d')
        trend_totals[label] = trend_totals.get(label, 0) + item.hit_count
    return result({
        'total': sum(item.hit_count for item in rows),
        'byAction': [{'label': key, 'total': action_totals[key]} for key in ACTIONS if key in action_totals],
        'byDirection': [{'label': key, 'total': direction_totals[key]}
                        for key in ('INBOUND', 'OUTBOUND') if key in direction_totals],
        'topWords': [{'label': word, 'total': total}
                     for word, total in sorted(word_totals.items(), key=lambda row: (-row[1], row[0]))[:10]],
        'trend': [{'label': label, 'total': trend_totals[label]} for label in sorted(trend_totals)],
        'trendGranularity': granularity,
    })


def find_word_hits(text: str, words: list[SensitiveWord]) -> list[tuple[SensitiveWord, int, int]]:
    normalized = normalize_word(text)
    hits = []
    for item in words:
        needle = normalize_word(item.word).strip()
        if not needle:
            continue
        start = normalized.find(needle)
        while start != -1:
            hits.append((item, start, start + len(needle)))
            start = normalized.find(needle, start + len(needle))
    return hits


def mask_text(text: str, hits: list[tuple[SensitiveWord, int, int]]) -> str:
    normalized = normalize_word(text)
    chars = list(text if len(normalized) == len(text) else normalized)
    for _item, start, end in hits:
        for index in range(max(0, start), min(len(chars), end)):
            chars[index] = '*'
    return ''.join(chars)


def evaluate_text(db: Session, text: str, direction: str, session_id: str | None = None,
                  user_id: str | None = None) -> tuple[str | None, str | None]:
    """按词库处置一段文本并记录命中流水；返回 (处置动作, 处理后的文本)，拦截时文本为 None。"""
    words = db.scalars(select(SensitiveWord).where(SensitiveWord.enabled.is_(True))
                       .order_by(SensitiveWord.word)).all()
    hits = find_word_hits(text, words)
    if not hits:
        return None, text
    action = max((item.action for item, *_ in hits), key=lambda value: SEVERITY.get(value, 0))
    hit_words = list(dict.fromkeys(item.word for item, *_ in hits))
    hit_categories = list(dict.fromkeys(item.category for item, *_ in hits))
    if action == 'BLOCK':
        processed = None
    elif action == 'MASK':
        processed = mask_text(text, hits)
    else:
        processed = text
    db.add(SensitiveWordHitLog(
        direction=direction, action=action, words_json=json.dumps(hit_words, ensure_ascii=False),
        words_text=','.join(hit_words), categories_json=json.dumps(hit_categories, ensure_ascii=False),
        hit_count=len(hit_words), agent_name='客服助手' if direction == 'OUTBOUND' else None,
        session_id=session_id, user_id=user_id, snippet=text[:200], created_at_ms=now_ms()))
    db.commit()
    return action, processed
