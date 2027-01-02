"""Bounded, explainable literal FAQ recall; not semantic/vector search."""
import json
import re
import unicodedata

from langchain_core.tools import tool
from sqlalchemy import case, func, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import aliased

from .db import SessionLocal
from .models import (Knowledge,ManagedKnowledgeBase,ManagedKnowledgeDocument,ManagedKnowledgeProjection,
    ManagedKnowledgeProjectionDocument,ManagedKnowledgeRevision,ManagedKnowledgeSource)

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
    # Recheck live visibility before selecting any copied document body.
    from .managed_knowledge import Acl,clean_acl
    from fastapi import HTTPException
    current=aliased(ManagedKnowledgeRevision)
    title = func.lower(ManagedKnowledgeProjectionDocument.title)
    content = func.lower(ManagedKnowledgeProjectionDocument.content)
    def present(column, term):
        return func.instr(column, term) > 0
    matched = sum((case((or_(present(title, term), present(content, term)), 1), else_=0) for term in terms))
    rows = db.execute(select(ManagedKnowledgeProjectionDocument.id,matched.label('matched'),
        ManagedKnowledgeRevision.acl_json,current.acl_json)
        .join(ManagedKnowledgeProjection,ManagedKnowledgeProjection.id==ManagedKnowledgeProjectionDocument.projection_id)
        .join(ManagedKnowledgeBase,ManagedKnowledgeBase.id==ManagedKnowledgeProjection.base_id)
        .join(ManagedKnowledgeSource,ManagedKnowledgeSource.id==ManagedKnowledgeProjectionDocument.source_id)
        .join(ManagedKnowledgeRevision,ManagedKnowledgeRevision.id==ManagedKnowledgeProjectionDocument.revision_id)
        .join(ManagedKnowledgeDocument,ManagedKnowledgeDocument.id==ManagedKnowledgeRevision.document_id)
        .join(current,current.id==ManagedKnowledgeDocument.current_revision_id)
        .where(matched>0,ManagedKnowledgeBase.status==1,ManagedKnowledgeSource.status==1,
            ManagedKnowledgeSource.base_id==ManagedKnowledgeBase.id,ManagedKnowledgeDocument.deleted.is_(False),
            ManagedKnowledgeRevision.operation=='UPSERT',current.operation=='UPSERT',current.document_id==ManagedKnowledgeDocument.id)
        .order_by(matched.desc(), ManagedKnowledgeProjectionDocument.id).limit(100)).all()
    approved={}
    for identity,count,frozen,live in rows:
        try:
            if all(clean_acl(Acl.model_validate_json(value))['mode']=='PUBLIC' for value in (frozen,live)):
                approved[identity]=count
        except (ValueError,HTTPException):
            continue
    if not approved: return []
    return [(item,approved[item.id]) for item in db.scalars(select(ManagedKnowledgeProjectionDocument)
        .where(ManagedKnowledgeProjectionDocument.id.in_(approved)))]


def recall(query: str, *, include_published: bool = True, with_references: bool = False) -> dict:
    """按关键词查询本地演示 FAQ；仅返回相关条目和已记录来源，不推测缺失事实。"""
    query = query.strip()
    try:
        if len(query) > 1000:
            raise ValueError('query too long')
        query.encode('utf-8')
    except (ValueError, UnicodeEncodeError):
        return {'error': '问题过长或包含无效字符，请简化后重试'}
    terms = key_terms(query)
    if len(terms) > 32:
        return {'error': '问题包含过多检索词，请简化后重试'}
    if not terms:
        return {'hits': [], 'note': '没有足够的检索词，请补充问题。'}
    try:
        with SessionLocal() as db:
            if with_references:
                from .faq_versions import lock_runtime
                lock_runtime(db)
            keyword = func.lower(func.coalesce(Knowledge.keywords, ''))
            title = func.lower(Knowledge.question)
            content = func.lower(Knowledge.answer)
            def present(column, term):
                return func.instr(column, term) > 0
            matched = sum((case((or_(present(keyword, term), present(title, term), present(content, term)), 1),
                                else_=0) for term in terms))
            keyword_matched = sum((case((present(keyword, term), 1), else_=0) for term in terms))
            statement=(select(Knowledge, matched.label('matched'))
                .where(Knowledge.enabled.is_(True), Knowledge.deleted_at_ms.is_(None), matched > 0)
                .order_by(keyword_matched.desc(), matched.desc(), Knowledge.id).limit(100))
            candidates=db.execute(statement.with_for_update().execution_options(populate_existing=True) if with_references else statement).all()
            ranked = []
            for item, count in candidates:
                keys = {key for key in SEPARATORS.split((item.keywords or '').lower()) if len(key) >= 2}
                hits = sum(key in query.lower() for key in keys)
                if hits or count * 2 >= len(terms):
                    value={'question':item.question,'answer':item.answer,'source':item.source}
                    if with_references:
                        from .faq_versions import snapshot
                        version=snapshot(db,item)
                        value.update(knowledgeBase='本地 FAQ',documentId=f'faq-{item.id}',chunkId=f'faq-revision-{version.id}',score=count/len(terms),
                            reference={'kind':'FAQ','faqId':item.id,'faqVersionId':version.id,'faqRevision':version.revision,'contentHash':version.content_hash})
                    ranked.append((hits,count,0,item.id,value))
            published = published_knowledge_ranking(db, terms) if include_published else []
            for item, count in published:
                if count * 2 >= len(terms):
                    value={'question': item.title,
                                                          'answer': item.content[:4000],
                                                          'source': item.source_name}
                    if with_references:
                        from .managed_knowledge import digest
                        projection=db.get(ManagedKnowledgeProjection,item.projection_id)
                        revision=db.get(ManagedKnowledgeRevision,item.revision_id)
                        base=db.get(ManagedKnowledgeBase,projection.base_id)
                        if digest(item.content)!=revision.content_hash: raise ValueError('invalid projection content')
                        value.update(knowledgeBase=base.name,documentId=item.external_id,chunkId=f'revision-{revision.id}',score=count/len(terms),
                            reference={'baseId':base.id,'versionId':projection.version_id,'documentId':revision.document_id,'revisionId':revision.id})
                    ranked.append((0,count,1,item.id,value))
            ranked.sort(key=lambda row: (-row[0], -row[1], row[2], row[3]))
            if with_references: db.commit()
            return {'hits': [hit for *_, hit in ranked[:5]],
                    'note': '仅为本地演示 FAQ 与已发布知识库的字面匹配；未记录来源的条目来源未知。'}
    except (SQLAlchemyError,ValueError):
        return {'error': '知识库检索暂时不可用，请稍后重试'}


@tool
def search_faq(query:str)->str:
    """按关键词查询本地演示 FAQ 与全局公开发布资料，不推测缺失事实。"""
    return json.dumps(recall(query),ensure_ascii=False)
