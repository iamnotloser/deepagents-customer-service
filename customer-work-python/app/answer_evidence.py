"""Trusted retrieval lineage, saved with a BOT message; never derived from model text."""
import json
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import select
from sqlalchemy.orm import aliased

from .managed_knowledge import digest
from .models import (KnowledgeVectorChunk, KnowledgeVectorIndex, ManagedKnowledgeBase, ManagedKnowledgeDocument,
    ManagedKnowledgeRevision, ManagedKnowledgeSource, ManagedKnowledgeVersion, ManagedKnowledgeVersionDocument, RuntimeSelection,Knowledge,FaqRevision)


class StrictModel(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True,allow_inf_nan=False)


class Citation(StrictModel):
    knowledgeBase: str = Field(max_length=128)
    documentId: str = Field(max_length=512)
    chunkId: str = Field(max_length=80)
    score: float | None = Field(default=None,ge=-1,le=1)


class Reference(StrictModel):
    baseId: int = Field(gt=0)
    versionId: int = Field(gt=0)
    documentId: int = Field(gt=0)
    revisionId: int = Field(gt=0)
    indexId: int | None = Field(default=None,gt=0)
    chunkId: int | None = Field(default=None,gt=0)

    @model_validator(mode='after')
    def paired_chunk(self):
        if (self.indexId is None)!=(self.chunkId is None): raise ValueError('incomplete chunk reference')
        return self


class FaqReference(StrictModel):
    kind: Literal['FAQ']
    faqId: int = Field(gt=0)
    faqVersionId: int = Field(gt=0)
    faqRevision: int = Field(gt=0)
    contentHash: str = Field(pattern=r'^[0-9a-f]{64}$')


class Source(StrictModel):
    number: int = Field(ge=1,le=40)
    knowledgeBaseName: str = Field(max_length=128)
    documentId: str = Field(max_length=512)
    chunkId: str = Field(max_length=80)
    score: float | None = Field(default=None,ge=-1,le=1)
    documentReference: Reference | FaqReference

    def citation(self):
        return Citation(knowledgeBase=self.knowledgeBaseName,documentId=self.documentId,chunkId=self.chunkId,score=self.score)


class Evidence(StrictModel):
    version: Literal[1] = 1
    finishReason: Literal['MODEL_STOP'] = 'MODEL_STOP'
    citations: list[Citation] = Field(max_length=40)
    taskPlan: list = Field(max_length=0)
    retrievalSources: list[Source] = Field(max_length=40)

    @model_validator(mode='after')
    def consistent_sources(self):
        if self.citations!=[source.citation() for source in self.retrievalSources]: raise ValueError('citation mismatch')
        if [source.number for source in self.retrievalSources]!=list(range(1,len(self.retrievalSources)+1)):
            raise ValueError('invalid source sequence')
        return self


def decode(value):
    if value is None: return None
    try:
        if len(value.encode('utf-8'))>100_000: raise ValueError('oversized evidence')
        return Evidence.model_validate_json(value)
    except (ValueError,ValidationError,UnicodeError):
        raise HTTPException(503,'答复来源信息暂时不可用') from None


class Answer(str):
    """String-compatible answer carrying only server-created, per-turn evidence."""
    def __new__(cls,text,knowledge):
        instance=super().__new__(cls,text)
        sources=[Source.model_validate(source) for source in knowledge.snapshot_sources()]
        evidence=Evidence(citations=[source.citation() for source in sources],taskPlan=[],retrievalSources=sources)
        instance.evidence_json=evidence.model_dump_json()
        instance.knowledge=knowledge
        return instance


def unavailable(index, *, content=False):
    output={'sourceIndex':index,'status':'UNAVAILABLE','title':None,'knowledgeBase':None,'versionNo':None,'sourceVersion':None}
    if content: output['content']=None
    return output


def lock_sources(db):
    # All managed-knowledge mutations acquire this same row before changing ACL/status.
    if db.scalar(select(RuntimeSelection).where(RuntimeSelection.id==1).with_for_update()) is None:
        raise HTTPException(503,'资料来源存储暂时不可用')


def read_source(db,source,index,*,include_content=False):
    """Public customer previews follow the Java public-source contract, independently of old bindings."""
    from .knowledge_runtime import allowed
    reference=source.documentReference
    if isinstance(reference,FaqReference):
        from .faq_versions import fingerprint
        faq=db.scalar(select(Knowledge).where(Knowledge.id==reference.faqId).with_for_update().execution_options(populate_existing=True))
        if not faq or not faq.enabled or faq.deleted_at_ms is not None: return unavailable(index,content=include_content)
        version=db.execute(select(FaqRevision.question,FaqRevision.revision,FaqRevision.source,FaqRevision.content_hash)
            .where(FaqRevision.id==reference.faqVersionId,FaqRevision.faq_id==reference.faqId).with_for_update()).first()
        if not version or version.revision!=reference.faqRevision or version.content_hash!=reference.contentHash:
            return unavailable(index,content=include_content)
        output={'sourceIndex':index,'status':'AVAILABLE','title':version.question,'knowledgeBase':'本地 FAQ',
            'versionNo':version.revision,'sourceVersion':version.source}
        if include_content:
            answer=db.scalar(select(FaqRevision.answer).where(FaqRevision.id==reference.faqVersionId).with_for_update())
            if answer is None or fingerprint(version.question,answer,version.source)!=version.content_hash: raise HTTPException(503,'资料来源存储暂时不可用')
            output['content']=answer
        return output
    frozen=ManagedKnowledgeRevision
    current=aliased(ManagedKnowledgeRevision)
    row=db.execute(select(ManagedKnowledgeBase.status.label('base_status'),ManagedKnowledgeBase.name,
        ManagedKnowledgeVersion.version_no,ManagedKnowledgeDocument.deleted,ManagedKnowledgeDocument.id,
        ManagedKnowledgeSource.status.label('source_status'),frozen.title,frozen.source_version,frozen.content_hash,
        frozen.acl_json,frozen.operation,current.acl_json.label('live_acl'),current.operation.label('live_operation'),
        current.document_id.label('live_document_id'))
        .select_from(ManagedKnowledgeVersionDocument)
        .join(ManagedKnowledgeVersion,ManagedKnowledgeVersion.id==ManagedKnowledgeVersionDocument.version_id)
        .join(ManagedKnowledgeBase,ManagedKnowledgeBase.id==ManagedKnowledgeVersion.base_id)
        .join(ManagedKnowledgeDocument,ManagedKnowledgeDocument.id==ManagedKnowledgeVersionDocument.document_id)
        .join(ManagedKnowledgeSource,ManagedKnowledgeSource.id==ManagedKnowledgeDocument.source_id)
        .join(frozen,frozen.id==ManagedKnowledgeVersionDocument.revision_id)
        .join(current,current.id==ManagedKnowledgeDocument.current_revision_id)
        .where(ManagedKnowledgeBase.id==reference.baseId,ManagedKnowledgeVersion.id==reference.versionId,
            ManagedKnowledgeDocument.id==reference.documentId,frozen.id==reference.revisionId,
            frozen.document_id==ManagedKnowledgeDocument.id,ManagedKnowledgeSource.base_id==ManagedKnowledgeBase.id)
        .with_for_update()).mappings().one_or_none()
    if (not row or row['base_status']!=1 or row['source_status']!=1 or row['deleted'] or row['operation']!='UPSERT'
            or row['live_operation']!='UPSERT' or row['live_document_id']!=reference.documentId
            or not allowed(row['acl_json']) or not allowed(row['live_acl'])):
        return unavailable(index,content=include_content)
    if reference.indexId is not None:
        index_row=db.scalar(select(KnowledgeVectorIndex).where(KnowledgeVectorIndex.id==reference.indexId,
            KnowledgeVectorIndex.version_id==reference.versionId,KnowledgeVectorIndex.status=='READY').with_for_update())
        if index_row is None: return unavailable(index,content=include_content)
        chunk_query=select(KnowledgeVectorChunk.content_hash)
        if include_content: chunk_query=chunk_query.add_columns(KnowledgeVectorChunk.content)
        chunk=db.execute(chunk_query.where(KnowledgeVectorChunk.index_id==reference.indexId,
            KnowledgeVectorChunk.id==reference.chunkId,KnowledgeVectorChunk.revision_id==reference.revisionId).with_for_update()).first()
        if chunk is None: return unavailable(index,content=include_content)
        content=chunk[1] if include_content else None
        if include_content and digest(content)!=chunk[0]: raise HTTPException(503,'资料来源存储暂时不可用')
    else:
        content=None
        if include_content:
            content=db.scalar(select(ManagedKnowledgeRevision.content).where(ManagedKnowledgeRevision.id==reference.revisionId).with_for_update())
            if content is None or digest(content)!=row['content_hash']: raise HTTPException(503,'资料来源存储暂时不可用')
            content=content[:4000]
    output={'sourceIndex':index,'status':'AVAILABLE','title':row['title'],'knowledgeBase':row['name'],
        'versionNo':row['version_no'],'sourceVersion':row['source_version']}
    if include_content: output['content']=content
    return output


def sources_for(db,message,source_index=None):
    evidence=decode(message.answer_evidence_json)
    sources=evidence.retrievalSources if evidence else []
    if source_index is not None and (source_index<0 or source_index>=len(sources)):
        raise HTTPException(404,'资料来源不存在')
    if not sources: return []
    lock_sources(db)
    if source_index is not None:
        return read_source(db,sources[source_index],source_index,include_content=True)
    seen=set(); output=[]
    for index,source in enumerate(sources):
        key=source.documentReference.model_dump_json()
        if key in seen: continue
        seen.add(key)
        output.append(read_source(db,source,index))
    return output
