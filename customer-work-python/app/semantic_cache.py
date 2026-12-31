"""Legacy semantic-cache implementation; runtime reuse is disabled pending isolation and intent controls."""
import json
import logging
import math
import re
import time

from langchain_openai import OpenAIEmbeddings
from sqlalchemy import delete, select

from .config import settings
from .db import SessionLocal
from .models import SemanticCacheEntry

logger = logging.getLogger(__name__)

# 历史过滤规则不构成隐私保障，只有恢复隔离与意图校验后才能重新启用。
SCOPE = 'default'
INTENT = 'consult'
PERSONAL = re.compile(r'\d{6,}')
MIN_QUESTION_CHARS = 4


def now_ms() -> int:
    return time.time_ns() // 1_000_000


def enabled() -> bool:
    # Shared model-generated answers can contain private context or skip actions.
    # Configuration cannot override this gate until isolation and intent checks exist.
    return False

def eligible(question: str, answer: str = '') -> bool:
    text = question.strip()
    return (len(text) >= MIN_QUESTION_CHARS and not PERSONAL.search(text)
            and not PERSONAL.search(answer))


async def embed(text: str) -> list[float]:
    client = OpenAIEmbeddings(model=settings.embedding_model, base_url=settings.model_base_url,
                              api_key=settings.model_api_key)
    return [float(value) for value in await client.aembed_query(text)]


def similarity(left: list[float], right: list[float]) -> float:
    if not left or len(left) != len(right):
        return 0.0
    product = sum(a * b for a, b in zip(left, right))
    norm = math.sqrt(sum(a * a for a in left)) * math.sqrt(sum(b * b for b in right))
    return product / norm if norm else 0.0


async def lookup(question: str) -> str | None:
    """命中返回缓存答案并累加命中次数；未启用、向量服务不可用或未达阈值都按未命中处理。"""
    if not enabled() or not eligible(question):
        return None
    try:
        vector = await embed(question.strip())
    except Exception:
        logger.warning('语义缓存检索跳过：向量服务不可用')
        return None
    current = now_ms()
    with SessionLocal() as db:
        entries = db.scalars(select(SemanticCacheEntry).where(SemanticCacheEntry.scope_id == SCOPE)).all()
        best, best_score = None, 0.0
        for entry in entries:
            if entry.expires_at_ms <= current:
                continue
            score = similarity(vector, json.loads(entry.embedding))
            if score > best_score:
                best, best_score = entry, score
        if best is None or best_score < settings.semantic_cache_threshold:
            return None
        best.hit_count += 1
        best.last_hit_at_ms = current
        db.commit()
        return best.answer


async def store(question: str, answer: str) -> None:
    if not enabled() or not eligible(question, answer):
        return
    try:
        vector = await embed(question.strip())
    except Exception:
        logger.warning('语义缓存写入跳过：向量服务不可用')
        return
    current = now_ms()
    expires = current + settings.semantic_cache_ttl_days * 24 * 60 * 60 * 1000
    text = question.strip()[:500]
    with SessionLocal() as db:
        db.execute(delete(SemanticCacheEntry).where(SemanticCacheEntry.expires_at_ms <= current))
        entry = db.scalar(select(SemanticCacheEntry).where(SemanticCacheEntry.scope_id == SCOPE,
                                                           SemanticCacheEntry.question == text))
        if entry is None:
            db.add(SemanticCacheEntry(scope_id=SCOPE, intent=INTENT, question=text, answer=answer,
                                      embedding=json.dumps(vector), model_name=settings.embedding_model,
                                      hit_count=0, created_at_ms=current, last_hit_at_ms=0, expires_at_ms=expires))
        else:
            entry.answer, entry.embedding, entry.model_name = answer, json.dumps(vector), settings.embedding_model
            entry.created_at_ms, entry.last_hit_at_ms, entry.expires_at_ms = current, 0, expires
        db.commit()
