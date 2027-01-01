"""Bounded, explainable literal FAQ recall; not semantic/vector search."""
import json
import re
import unicodedata

from langchain_core.tools import tool
from sqlalchemy import case, func, or_, select
from sqlalchemy.exc import SQLAlchemyError

from .db import SessionLocal
from .models import Knowledge, ManagedKnowledgeProjectionDocument

STOP = set('的了是在我你他她它们有和就不人都一上也很到说要去会着没看好自这那个吗呢吧啊把被给什么怎样还能可以过呀')
SEPARATORS = re.compile(r'[,，、;；\s]+')


def is_han(c: str) -> bool:
    n = ord(c)
    return 0x3400 <= n <= 0x4dbf or 0x4e00 <= n <= 0x9fff or 0xf900 <= n <= 0xfaff or 0x20000 <= n <= 0x2fa1f


def key_terms(query: str) -> list[str]:
    # Match the baseline's adjacent Chinese characters and non-Han letter/digit runs.
    merged = re.sub(r'\s+(?=[\u3400-\u9fff\uf900-\ufaff\U00020000-\U0002fa1f])', '', query)
    segments: list[tuple[bool, str]] = []
    for c in merged:
        han = is_han(c)
        word = han or unicodedata.category(c)[0] in 'LMN'
        if not word:
            segments.append((False, ''))
        elif segments and segments[-1][1] and segments[-1][0] == han:
            segments[-1] = (han, segments[-1][1] + c)
        else:
            segments.append((han, c))
    terms: list[str] = []
    for han, text in segments:
        if not text:
            continue
        if not han:
            terms.append(text.lower())
        elif len(text) == 1:
            if text not in STOP:
                terms.append(text)
        else:
            terms.extend(text[i:i + 2] for i in range(len(text) - 1)
                         if text[i] not in STOP or text[i + 1] not in STOP)
    all_terms = list(dict.fromkeys(terms))
    key = [term for term in all_terms if not any(c in STOP for c in term)]
    return key or all_terms


def published_knowledge_ranking(db, terms: list[str]) -> list[tuple]:
    # 只查询已发布版本投影到本地客服检索副本的公开文档。
    title = func.lower(ManagedKnowledgeProjectionDocument.title)
    content = func.lower(ManagedKnowledgeProjectionDocument.content)
    def present(column, term):
        return func.instr(column, term) > 0
    matched = sum((case((or_(present(title, term), present(content, term)), 1), else_=0) for term in terms))
    rows = db.execute(select(ManagedKnowledgeProjectionDocument, matched.label('matched'))
        .where(matched > 0)
        .order_by(matched.desc(), ManagedKnowledgeProjectionDocument.id).limit(100)).all()
    return [(item, count) for item, count in rows]


@tool
def search_faq(query: str) -> str:
    """按关键词查询本地演示 FAQ；仅返回相关条目和已记录来源，不推测缺失事实。"""
    query = query.strip()
    try:
        if len(query) > 1000:
            raise ValueError('query too long')
        query.encode('utf-8')
    except (ValueError, UnicodeEncodeError):
        return json.dumps({'error': '问题过长或包含无效字符，请简化后重试'}, ensure_ascii=False)
    terms = key_terms(query)
    if len(terms) > 32:
        return json.dumps({'error': '问题包含过多检索词，请简化后重试'}, ensure_ascii=False)
    if not terms:
        return json.dumps({'hits': [], 'note': '没有足够的检索词，请补充问题。'}, ensure_ascii=False)
    try:
        with SessionLocal() as db:
            keyword = func.lower(func.coalesce(Knowledge.keywords, ''))
            title = func.lower(Knowledge.question)
            content = func.lower(Knowledge.answer)
            def present(column, term):
                return func.instr(column, term) > 0
            matched = sum((case((or_(present(keyword, term), present(title, term), present(content, term)), 1),
                                else_=0) for term in terms))
            keyword_matched = sum((case((present(keyword, term), 1), else_=0) for term in terms))
            candidates = db.execute(select(Knowledge, matched.label('matched'))
                .where(Knowledge.enabled.is_(True), Knowledge.deleted_at_ms.is_(None), matched > 0)
                .order_by(keyword_matched.desc(), matched.desc(), Knowledge.id).limit(100)).all()
            ranked = []
            for item, count in candidates:
                keys = {key for key in SEPARATORS.split((item.keywords or '').lower()) if len(key) >= 2}
                hits = sum(key in query.lower() for key in keys)
                if hits or count * 2 >= len(terms):
                    ranked.append((hits, count, 0, item.id,
                                   {'question': item.question, 'answer': item.answer, 'source': item.source}))
            published = published_knowledge_ranking(db, terms)
            for item, count in published:
                if count * 2 >= len(terms):
                    ranked.append((0, count, 1, item.id, {'question': item.title,
                                                          'answer': item.content[:4000],
                                                          'source': item.source_name}))
            ranked.sort(key=lambda row: (-row[0], -row[1], row[2], row[3]))
            return json.dumps({'hits': [hit for *_, hit in ranked[:5]],
                               'note': '仅为本地演示 FAQ 与已发布知识库的字面匹配；未记录来源的条目来源未知。'}, ensure_ascii=False)
    except SQLAlchemyError:
        return json.dumps({'error': '知识库检索暂时不可用，请稍后重试'}, ensure_ascii=False)
