"""Explicit, immutable MySQL vector indexes for managed knowledge versions."""
import heapq
import json
import math
import re
import time
from uuid import uuid4

import httpx
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from .admin import require_permission, result
from .config import settings
from .customer import now_ms
from .db import SessionLocal
from .managed_knowledge import canonical, digest
from .model_endpoints import base_url, check_destination
from .models import AdminAccount, KnowledgeVectorChunk, KnowledgeVectorIndex, ManagedKnowledgeBase, ManagedKnowledgeRevision, ManagedKnowledgeVersion

router = APIRouter(prefix='/api/ops/managed-knowledge')
can_build = require_permission('knowledge-base:source-sync','没有知识向量构建权限')
CHUNK_CHARS = 1500
MAX_CHUNKS = 2048
MAX_INPUT_BYTES = 10_000_000
BUILD_SECONDS = 120


class EmbeddingUnavailable(ValueError):
    """Public errors never contain provider bodies, credentials, URLs or documents."""


def profile():
    if not settings.knowledge_embedding_enabled:
        raise EmbeddingUnavailable('Embedding 未启用')
    model = settings.knowledge_embedding_model.strip()
    dimensions = settings.knowledge_embedding_dimensions
    if not model or len(model)>128 or not settings.knowledge_embedding_api_key or not 1<=dimensions<=4096:
        raise EmbeddingUnavailable('Embedding 配置不完整')
    try:
        url = base_url(settings.knowledge_embedding_base_url,allow_private=settings.knowledge_embedding_allow_private_network)
    except HTTPException:
        raise EmbeddingUnavailable('Embedding 地址配置无效') from None
    descriptor = {'model':model,'dimensions':dimensions,'chunkChars':CHUNK_CHARS,'providerHash':digest(url)}
    return digest(canonical(descriptor)),descriptor,url


def validated_vector(value, dimensions):
    if not isinstance(value,list) or len(value)!=dimensions or any(isinstance(v,bool) or not isinstance(v,(float,int)) for v in value):
        raise EmbeddingUnavailable('Embedding 向量维度或类型无效')
    if any(abs(v)>1e6 or not math.isfinite(v) for v in value):
        raise EmbeddingUnavailable('Embedding 向量包含无效数值')
    norm = math.sqrt(sum(v*v for v in value))
    if norm<=1e-12:
        raise EmbeddingUnavailable('Embedding 返回零向量')
    return [v/norm for v in value]


def embed(texts, descriptor, deadline):
    current,actual,url = profile()
    if actual!=descriptor or not texts or len(texts)>16 or any(not isinstance(v,str) or not v for v in texts):
        raise EmbeddingUnavailable('Embedding 配置已变化或输入无效')
    try:
        check_destination(url,allow_private=settings.knowledge_embedding_allow_private_network)
        remaining = deadline-time.monotonic()
        if remaining<=0: raise EmbeddingUnavailable('Embedding 已超时')
        with httpx.Client(timeout=min(10,remaining),follow_redirects=False,trust_env=False) as client:
            with client.stream('POST',url+'/embeddings',headers={'Authorization':'Bearer '+settings.knowledge_embedding_api_key},
                    json={'model':descriptor['model'],'input':texts,'encoding_format':'float','dimensions':descriptor['dimensions']}) as response:
                if response.status_code!=200: raise EmbeddingUnavailable('Embedding 提供方请求失败')
                raw=bytearray()
                for part in response.iter_bytes():
                    if time.monotonic()>deadline or len(raw)+len(part)>2_000_000:
                        raise EmbeddingUnavailable('Embedding 响应超时或过大')
                    raw.extend(part)
        payload=json.loads(raw)
        rows=payload.get('data') if isinstance(payload,dict) else None
        if not isinstance(rows,list) or len(rows)!=len(texts): raise EmbeddingUnavailable('Embedding 返回条数不一致')
        by_index={}
        for row in rows:
            index=row.get('index') if isinstance(row,dict) else None
            if isinstance(index,bool) or not isinstance(index,int) or index not in range(len(texts)) or index in by_index:
                raise EmbeddingUnavailable('Embedding 返回索引无效')
            by_index[index]=validated_vector(row.get('embedding'),descriptor['dimensions'])
        return [by_index[i] for i in range(len(texts))]
    except (httpx.HTTPError,HTTPException,ValueError,TypeError,OverflowError):
        raise EmbeddingUnavailable('Embedding 调用失败，请检查配置或稍后重试') from None


def split_document(content, max_chars=CHUNK_CHARS):
    if not content or max_chars<200: raise ValueError('invalid chunk input')
    chunks=[]; current=''
    for paragraph in re.split(r'(?:\r?\n)[ \t\r]*(?:\r?\n)',content):
        paragraph=paragraph.strip()
        if not paragraph: continue
        if len(paragraph)>max_chars:
            if current: chunks.append(current); current=''
            chunks.extend(paragraph[i:i+max_chars] for i in range(0,len(paragraph),max_chars))
        elif not current: current=paragraph
        elif len(current)+2+len(paragraph)<=max_chars: current+='\n\n'+paragraph
        else: chunks.append(current); current=paragraph
    if current: chunks.append(current)
    return chunks or [content]


def index_view(index):
    return {'id':index.id,'status':index.status,'model':json.loads(index.profile_json)['model'],
        'chunkCount':index.chunk_count,'errorCode':index.error_code,'startedAtMs':index.started_at_ms,'finishedAtMs':index.finished_at_ms}


def index_options(db, version_ids):
    if not settings.knowledge_embedding_enabled: return {},'LITERAL'
    try: fingerprint,_,_=profile()
    except EmbeddingUnavailable: return {},'CONFIG_REQUIRED'
    indexes=db.scalars(select(KnowledgeVectorIndex).where(KnowledgeVectorIndex.version_id.in_(version_ids),
        KnowledgeVectorIndex.profile_hash==fingerprint)).all() if version_ids else []
    return {index.version_id:index_view(index) for index in indexes},'VECTOR'


def binding_index(db,version_id):
    if not settings.knowledge_embedding_enabled: return {}
    try: fingerprint,_,_=profile()
    except EmbeddingUnavailable: raise HTTPException(409,'请先配置知识 Embedding 并构建该版本的向量索引') from None
    index=db.scalar(select(KnowledgeVectorIndex).where(KnowledgeVectorIndex.version_id==version_id,
        KnowledgeVectorIndex.profile_hash==fingerprint,KnowledgeVectorIndex.status=='READY').with_for_update())
    if not index: raise HTTPException(409,'当前知识版本尚未完成向量索引，请先构建后再发布智能体')
    return {'retrievalMode':'VECTOR','indexId':index.id,'indexManifestHash':index.manifest_hash,'embeddingProfile':fingerprint}


def set_failed(index_id,run_id):
    try:
        with SessionLocal() as db:
            index=db.scalar(select(KnowledgeVectorIndex).where(KnowledgeVectorIndex.id==index_id).with_for_update())
            if index and index.run_id==run_id and index.status=='BUILDING':
                index.status='FAILED'; index.error_code='INDEX_BUILD_FAILED'; index.finished_at_ms=now_ms(); db.commit()
    except SQLAlchemyError:
        pass


@router.post('/bases/{base_id}/versions/{version_id}/vector-index')
def build_index(base_id:int,version_id:int,account:AdminAccount=Depends(can_build)):
    from .admin_runtime import lock_config
    from .knowledge_runtime import metadata_rows,check_manifest
    from .managed_knowledge import lock_base
    try: fingerprint,descriptor,_=profile()
    except EmbeddingUnavailable: raise HTTPException(409,'请先配置并启用独立的知识 Embedding 接口') from None
    actor_id,actor_epoch=account.id,account.session_epoch
    run_id=str(uuid4()); deadline=time.monotonic()+BUILD_SECONDS
    with SessionLocal() as db:
        lock_config(db,account,'knowledge-base:source-sync',actor_epoch)
        base=lock_base(db,base_id)
        if base.status!=1: raise HTTPException(409,'知识库已停用')
        version=db.scalar(select(ManagedKnowledgeVersion).where(ManagedKnowledgeVersion.id==version_id,
            ManagedKnowledgeVersion.base_id==base_id).with_for_update())
        if not version: raise HTTPException(404,'知识版本不存在')
        rows=metadata_rows(db,version_id,lock=True); check_manifest(version,rows)
        if any(row['source_status']!=1 or row['deleted'] for row in rows): raise HTTPException(409,'知识源停用或文档已删除，请同步新版本')
        index=db.scalar(select(KnowledgeVectorIndex).where(KnowledgeVectorIndex.version_id==version_id,
            KnowledgeVectorIndex.profile_hash==fingerprint).with_for_update())
        if index and index.status=='READY': return result(index_view(index))
        if index and index.status=='BUILDING' and now_ms()-index.started_at_ms<(BUILD_SECONDS+60)*1000:
            raise HTTPException(409,'该版本正在构建，请稍后刷新状态')
        if index is None:
            index=KnowledgeVectorIndex(version_id=version_id,profile_hash=fingerprint,profile_json=canonical(descriptor),
                snapshot_hash=version.snapshot_hash,status='BUILDING',run_id=run_id,actor_id=actor_id,started_at_ms=now_ms(),
                finished_at_ms=0,chunk_count=0)
            db.add(index)
        else:
            index.status='BUILDING'; index.run_id=run_id; index.actor_id=actor_id; index.started_at_ms=now_ms()
            index.finished_at_ms=0; index.error_code=None
        db.commit(); index_id=index.id; snapshot_hash=version.snapshot_hash
    try:
        # No configuration, account or business-row write locks are held during provider I/O.
        prepared=[]; input_bytes=0
        with SessionLocal() as db:
            identities=[row['revision_id'] for row in rows]
            for offset in range(0,len(identities),400):
                revisions=db.scalars(select(ManagedKnowledgeRevision).where(ManagedKnowledgeRevision.id.in_(identities[offset:offset+400]))).all()
                if len(revisions)!=len(identities[offset:offset+400]): raise EmbeddingUnavailable('文档修订缺失')
                for revision in revisions:
                    if revision.content is None or digest(revision.content)!=revision.content_hash: raise EmbeddingUnavailable('文档内容校验失败')
                    input_bytes+=len(revision.content.encode('utf-8'))
                    if input_bytes>MAX_INPUT_BYTES: raise EmbeddingUnavailable('索引文档超过大小限制')
                    for ordinal,content in enumerate(split_document(revision.content)):
                        prepared.append((revision.id,ordinal,content))
                        if len(prepared)>MAX_CHUNKS: raise EmbeddingUnavailable('索引分块超过数量限制')
        vectors=[]
        for offset in range(0,len(prepared),16):
            vectors.extend(embed([item[2] for item in prepared[offset:offset+16]],descriptor,deadline))
        if len(vectors)!=len(prepared) or time.monotonic()>deadline: raise EmbeddingUnavailable('索引构建超时或数量不一致')
        with SessionLocal() as db:
            lock_config(db,account,'knowledge-base:source-sync',actor_epoch)
            if lock_base(db,base_id).status!=1: raise HTTPException(409,'构建期间知识库已停用')
            version=db.get(ManagedKnowledgeVersion,version_id)
            fresh=metadata_rows(db,version_id,lock=True); check_manifest(version,fresh)
            if version.snapshot_hash!=snapshot_hash or any(row['source_status']!=1 or row['deleted'] for row in fresh):
                raise HTTPException(409,'构建期间知识状态已变化')
            index=db.scalar(select(KnowledgeVectorIndex).where(KnowledgeVectorIndex.id==index_id).with_for_update())
            if index.run_id!=run_id or index.status!='BUILDING': raise HTTPException(409,'构建任务已被替换')
            if profile()[0]!=fingerprint: raise EmbeddingUnavailable('构建期间 Embedding 配置已变化')
            manifest=[]
            for (revision_id,ordinal,content),vector in zip(prepared,vectors,strict=True):
                normalized=validated_vector(vector,descriptor['dimensions'])
                vector_json=canonical(normalized)
                chunk=KnowledgeVectorChunk(index_id=index_id,revision_id=revision_id,ordinal=ordinal,content=content,
                    content_hash=digest(content),embedding_json=vector_json,embedding_hash=digest(vector_json))
                db.add(chunk)
                manifest.append([revision_id,ordinal,chunk.content_hash,chunk.embedding_hash])
            index.manifest_hash=digest(canonical(sorted(manifest))); index.chunk_count=len(prepared)
            index.status='READY'; index.finished_at_ms=now_ms(); index.error_code=None
            db.commit()
            return result(index_view(index))
    except Exception as error:
        set_failed(index_id,run_id)
        if isinstance(error,HTTPException): raise
        raise HTTPException(502,'向量索引构建失败，未发布不完整索引；请检查配置或稍后重试') from None


def search(db,binding,authorized,query):
    """Score only authorized vectors; read bodies only for the final matches."""
    index=db.get(KnowledgeVectorIndex,binding['indexId'])
    if (not index or index.status!='READY' or index.version_id!=binding['versionId']
            or index.snapshot_hash!=binding['snapshotHash'] or index.manifest_hash!=binding['indexManifestHash']
            or index.profile_hash!=binding['embeddingProfile']):
        raise EmbeddingUnavailable('固定向量索引不可用')
    descriptor=json.loads(index.profile_json)
    if profile()[0]!=binding['embeddingProfile']: raise EmbeddingUnavailable('Embedding 配置与固定索引不一致')
    manifest=db.execute(select(KnowledgeVectorChunk.revision_id,KnowledgeVectorChunk.ordinal,KnowledgeVectorChunk.content_hash,
        KnowledgeVectorChunk.embedding_hash).where(KnowledgeVectorChunk.index_id==index.id).limit(MAX_CHUNKS+1)).all()
    if len(manifest)!=index.chunk_count or len(manifest)>MAX_CHUNKS or digest(canonical(sorted([list(row) for row in manifest])))!=index.manifest_hash:
        raise EmbeddingUnavailable('向量索引分块清单不完整')
    if not authorized: return []
    query_vector=embed([query],descriptor,time.monotonic()+10)[0]
    heap=[]
    identities=list(authorized)
    for offset in range(0,len(identities),400):
        after=0
        while True:
            rows=db.execute(select(KnowledgeVectorChunk.id,KnowledgeVectorChunk.revision_id,KnowledgeVectorChunk.embedding_json,
                KnowledgeVectorChunk.embedding_hash).where(KnowledgeVectorChunk.index_id==index.id,
                KnowledgeVectorChunk.revision_id.in_(identities[offset:offset+400]),KnowledgeVectorChunk.id>after)
                .order_by(KnowledgeVectorChunk.id).limit(250)).all()
            for identity,revision_id,vector_json,vector_hash in rows:
                if digest(vector_json)!=vector_hash: raise EmbeddingUnavailable('向量内容校验失败')
                vector=validated_vector(json.loads(vector_json),descriptor['dimensions'])
                score=round(sum(left*right for left,right in zip(query_vector,vector,strict=True)),6)
                if score<0.3: continue
                item=(score,-identity,revision_id)
                heapq.heappush(heap,item)
                if len(heap)>5: heapq.heappop(heap)
            if len(rows)<250: break
            after=rows[-1][0]
    selected={-item[1]:item[0] for item in heap}
    if not selected: return []
    chunks=db.scalars(select(KnowledgeVectorChunk).where(KnowledgeVectorChunk.id.in_(selected),
        KnowledgeVectorChunk.index_id==index.id,KnowledgeVectorChunk.revision_id.in_(authorized))).all()
    hits=[]
    for chunk in chunks:
        if digest(chunk.content)!=chunk.content_hash: raise EmbeddingUnavailable('分块正文校验失败')
        row=authorized[chunk.revision_id]
        reference={'baseId':binding['id'],'versionId':binding['versionId'],'documentId':row['document_id'],
            'revisionId':chunk.revision_id,'indexId':index.id,'chunkId':chunk.id}
        hits.append({'question':row['title'],'answer':chunk.content,'source':row['source_name'],'knowledgeBase':binding['name'],
            'versionNo':binding['versionNo'],'documentId':row['external_id'],'chunkId':str(chunk.id),'score':selected[chunk.id],
            'reference':reference,'_score':selected[chunk.id]})
    return hits
