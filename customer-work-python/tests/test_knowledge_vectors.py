from dataclasses import replace
import json

import httpx
import pytest
from sqlalchemy import event,select

from test_agent_knowledge import knowledge_context,context,sync,ok
from test_runtime_config import management
from test_customer_flow import client
from test_customer_flow import ORIGINAL_AGENT_ANSWER
from app import knowledge_vectors as vectors
from app.db import SessionLocal,engine
from app.models import AdminAccount,KnowledgeVectorChunk,KnowledgeVectorIndex,ManagedKnowledgeRevision,KnowledgeRetrievalObservation

REAL_EMBED = vectors.embed


@pytest.fixture
def vector_context(knowledge_context,monkeypatch):
    monkeypatch.setattr(vectors,'settings',replace(vectors.settings,knowledge_embedding_enabled=True,
        knowledge_embedding_base_url='https://embedding.example.test/v1',knowledge_embedding_api_key='synthetic-embedding-secret',
        knowledge_embedding_model='isolated-semantic',knowledge_embedding_dimensions=3))
    calls=[]
    def embedding(texts,descriptor,deadline):
        calls.append(list(texts))
        return [[0.,1.,0.] if 'OTHER' in text or 'ADMIN' in text else [1.,0.,0.] for text in texts]
    monkeypatch.setattr(vectors,'embed',embedding)
    return knowledge_context,calls


def build(values):
    client,auth,_,_,base,_,version,*_=values
    return client.post(f"/api/ops/managed-knowledge/bases/{base['id']}/versions/{version['knowledgeBaseVersionId']}/vector-index",headers=auth)


def bind(values,revision=1):
    client,auth,_,_,_,_,_,definition,data,*_=values
    return ok(client.put(f"/api/aiconfig/agent/{definition['id']}",headers=auth,json={**data,'revision':revision}))


def test_chunking_matches_paragraph_boundaries_and_limits():
    assert vectors.split_document('alpha\n\nbeta')==['alpha\n\nbeta']
    assert vectors.split_document('甲'*200+'\n\n'+'乙'*20,200)==['甲'*200,'乙'*20]
    chunks=vectors.split_document('前言\n\n'+'中文🙂'*1200)
    assert chunks[0]=='前言' and all(len(chunk)<=1500 for chunk in chunks)
    assert ''.join(chunks[1:])=='中文🙂'*1200


def test_explicit_index_semantic_search_frozen_binding_and_acl_before_body(vector_context):
    values,calls=vector_context
    client,auth,operator,_,base,_,version,definition,data,*_=values
    assert client.post(f"/api/ops/managed-knowledge/bases/{base['id']}/versions/{version['knowledgeBaseVersionId']}/vector-index",headers=operator).status_code==403
    assert not calls # Merely enabling configuration does not send existing documents.
    assert client.put(f"/api/aiconfig/agent/{definition['id']}",headers=auth,json={**data,'revision':1}).status_code==409
    index=ok(build(values)); assert index['status']=='READY' and index['chunkCount']==4
    before=len(calls); assert ok(build(values))==index and len(calls)==before
    selected=bind(values)
    assert selected['knowledgeBindings'][0]['indexId']==index['id']
    reads=[]
    def inspect(connection,cursor,statement,parameters,execution_context,executemany):
        if 'knowledge_vector_chunks.content,' in statement:
            reads.append(parameters)
    event.listen(engine,'before_cursor_execute',inspect)
    try: hits=context(values).search('商品坏了能修吗') # No literal overlap with SKU42 warranty.
    finally: event.remove(engine,'before_cursor_execute',inspect)
    assert len(hits)==2 and all(hit['score']==1 and hit['chunkId'] for hit in hits)
    assert {'PUB-V1','PRIVATE-OWNER'}=={hit['answer'].split()[-1] for hit in hits}
    assert reads
    with SessionLocal() as db:
        denied=list(db.scalars(select(KnowledgeVectorChunk.id).where(KnowledgeVectorChunk.content.like('%OTHER%')|KnowledgeVectorChunk.content.like('%ADMIN%'))))
    assert all(identity not in parameters for parameters in reads for identity in denied)
    assert [hit['citation'] for hit in context(values).search('商品坏了能修吗')]==[1,2]
    payload=str(ok(client.get('/api/aiconfig/knowledge-retrievals',headers=auth)))
    assert all(secret not in payload for secret in ('商品坏了','PRIVATE-OWNER','synthetic-embedding-secret'))


def test_build_failure_is_atomic_retryable_and_never_falls_back_to_keywords(vector_context,monkeypatch):
    values,_=vector_context
    original=vectors.embed
    def fail(*_args): raise vectors.EmbeddingUnavailable('private upstream details')
    monkeypatch.setattr(vectors,'embed',fail)
    failed=build(values)
    assert failed.status_code==502 and 'private upstream' not in failed.text
    with SessionLocal() as db:
        assert db.scalar(select(KnowledgeVectorIndex.status))=='FAILED'
        assert db.query(KnowledgeVectorChunk).count()==0
    monkeypatch.setattr(vectors,'embed',original)
    assert ok(build(values))['status']=='READY'
    bind(values)
    monkeypatch.setattr(vectors,'embed',fail)
    assert context(values).prefetch()==[] # SKU42 warranty would match the old literal engine.
    with SessionLocal() as db:
        assert db.scalar(select(KnowledgeRetrievalObservation.status))=='DEGRADED'


def test_live_revocation_and_chunk_integrity(vector_context):
    values,_=vector_context
    ok(build(values)); bind(values)
    used=context(values); assert used.prefetch()
    client,auth,_,_,base,source,*_=values
    sync(client,auth,base,source,[{'operation':'DELETE','externalId':'public'},{'operation':'DELETE','externalId':'owner'}])
    assert context(values).prefetch()==[]
    from fastapi import HTTPException
    with pytest.raises(HTTPException): used.validate()
    # A separate test below checks corruption while documents remain authorized.


def test_corrupt_chunk_or_missing_manifest_is_not_a_normal_miss(vector_context):
    values,_=vector_context
    ok(build(values)); bind(values)
    with SessionLocal() as db:
        chunk=db.scalar(select(KnowledgeVectorChunk).where(KnowledgeVectorChunk.content.like('%PUB-V1%')))
        chunk.content='tampered'; db.commit()
    assert context(values).prefetch()==[]
    with SessionLocal() as db:
        assert db.scalar(select(KnowledgeRetrievalObservation.status))=='DEGRADED'
        db.delete(db.scalar(select(KnowledgeVectorChunk))); db.commit()
    assert context(values).prefetch()==[]


def test_profile_change_requires_reindex_and_does_not_reinterpret_old_vectors(vector_context,monkeypatch):
    values,calls=vector_context
    index=ok(build(values)); bind(values)
    before=len(calls)
    monkeypatch.setattr(vectors,'settings',replace(vectors.settings,knowledge_embedding_model='different-model'))
    assert context(values).prefetch()==[] and len(calls)==before
    client,auth,_,_,_,_,_,definition,data,*_=values
    assert client.put(f"/api/aiconfig/agent/{definition['id']}",headers=auth,json={**data,'revision':2}).status_code==409
    next_index=ok(build(values)); assert next_index['id']!=index['id']
    selected=bind(values,revision=2)
    assert selected['knowledgeBindings'][0]['indexId']==next_index['id']
    assert context(values).search('商品坏了怎么维修')


def test_native_deep_agent_receives_authorized_vector_chunks_only(vector_context,monkeypatch):
    import asyncio
    from test_agent_knowledge import KnowledgeModel
    from app import agent
    values,_=vector_context
    ok(build(values)); bind(values)
    *_,customer,_,session=values
    model=KnowledgeModel()
    monkeypatch.setattr(agent,'ChatOpenAI',lambda **_kwargs:model)
    monkeypatch.setattr(agent,'check_destination',lambda _url:None)
    history=[{'role':'user','content':'SKU42 warranty'}]
    assert asyncio.run(ORIGINAL_AGENT_ANSWER(customer['userId'],history,session,'knowledge-question',customer['token']))=='依据资料 [1] 作答'
    provider=str(model.seen)
    assert 'PUB-V1' in provider and 'PRIVATE-OWNER' in provider and 'chunkId' in provider
    assert 'PRIVATE-OTHER' not in provider and 'PRIVATE-ADMIN' not in provider
    assert history==[{'role':'user','content':'SKU42 warranty'}]


def test_index_does_not_hold_config_lock_and_rechecks_admin_on_completion(vector_context,monkeypatch):
    values,calls=vector_context
    client,auth,_,_,base,source,*_=values
    original=vectors.embed
    def revoke(texts,descriptor,deadline):
        with SessionLocal() as db:
            actor=db.scalar(select(AdminAccount).where(AdminAccount.username=='admin'))
            if actor is None: actor=db.scalar(select(AdminAccount).where(AdminAccount.role=='ADMIN'))
            actor.session_epoch+=1; db.commit()
        return original(texts,descriptor,deadline)
    monkeypatch.setattr(vectors,'embed',revoke)
    response=build(values)
    assert response.status_code==401
    with SessionLocal() as db:
        assert db.scalar(select(KnowledgeVectorIndex.status))=='FAILED'
        assert db.query(KnowledgeVectorChunk).count()==0


@pytest.mark.parametrize('embedding',[[0.,0.,0.],[float('nan'),1.,0.],[1.,2.],[True,0.,1.]])
def test_invalid_vectors_are_rejected(embedding):
    with pytest.raises(vectors.EmbeddingUnavailable): vectors.validated_vector(embedding,3)


def test_embedding_gateway_openai_protocol_and_private_errors(vector_context,monkeypatch):
    original_client=httpx.Client
    def handler(request):
        assert request.headers['Authorization']=='Bearer synthetic-embedding-secret'
        assert request.url.path=='/v1/embeddings'
        payload=json.loads(request.content)
        assert payload['dimensions']==3 and payload['input']==['one','two']
        return httpx.Response(200,json={'data':[{'index':1,'embedding':[0.,4.,0.]},{'index':0,'embedding':[3.,0.,0.]}]})
    monkeypatch.setattr(vectors,'check_destination',lambda *_args,**_kwargs:None)
    monkeypatch.setattr(vectors.httpx,'Client',lambda **kwargs:original_client(transport=httpx.MockTransport(handler),**kwargs))
    import time
    descriptor=vectors.profile()[1]
    assert REAL_EMBED(['one','two'],descriptor,time.monotonic()+10)==[[1.,0.,0.],[0.,1.,0.]]
    def malformed(_request): return httpx.Response(200,json={'data':[{'index':0,'embedding':[1,0,0]},{'index':0,'embedding':[0,1,0]}]})
    monkeypatch.setattr(vectors.httpx,'Client',lambda **kwargs:original_client(transport=httpx.MockTransport(malformed),**kwargs))
    with pytest.raises(vectors.EmbeddingUnavailable,match='调用失败'): REAL_EMBED(['one','two'],descriptor,time.monotonic()+10)
    destinations=[]
    def redirected(request):
        destinations.append(str(request.url))
        return httpx.Response(302,headers={'Location':'http://169.254.169.254/metadata'},text='private-upstream-body')
    monkeypatch.setattr(vectors.httpx,'Client',lambda **kwargs:original_client(transport=httpx.MockTransport(redirected),**kwargs))
    with pytest.raises(vectors.EmbeddingUnavailable) as failure: REAL_EMBED(['one'],descriptor,time.monotonic()+10)
    assert len(destinations)==1 and 'private-upstream-body' not in str(failure.value)
