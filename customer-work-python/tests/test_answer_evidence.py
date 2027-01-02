import asyncio
import json
from uuid import uuid4

import pytest
from sqlalchemy import event,select
from sqlalchemy.exc import IntegrityError,SQLAlchemyError

from test_customer_flow import client,ORIGINAL_AGENT_ANSWER
from test_runtime_config import management
from test_agent_knowledge import knowledge_context,KnowledgeModel,ok,sync
from test_knowledge_vectors import vector_context,build,bind
from app import agent,answer_evidence
from app.db import SessionLocal,engine
from app.models import Message,Ticket,User,ManagedKnowledgeRevision


@pytest.fixture
def evidence_context(knowledge_context,monkeypatch):
    model=KnowledgeModel()
    monkeypatch.setattr(agent,'answer',ORIGINAL_AGENT_ANSWER)
    monkeypatch.setattr(agent,'ChatOpenAI',lambda **_kwargs:model)
    monkeypatch.setattr(agent,'check_destination',lambda _url:None)
    return knowledge_context,model


def exchange(values,content='SKU42 warranty'):
    client,*_=values
    customer,session=values[9],values[11]
    with client.websocket_connect('/ws/user?token='+customer['token']) as ws:
        ws.send_json({'type':'chat','data':{'sessionId':session,'content':content,'clientMsgId':str(uuid4())}})
        assert ws.receive_json()['type']=='chat_accepted'
        return ws.receive_json()


def source_path(values,message_id):
    return f'/api/customer/user/sessions/{values[11]}/messages/{message_id}/sources'


def customer_headers(values): return {'Authorization':'Bearer '+values[9]['token']}


def test_reply_and_history_keep_trusted_sources_without_internal_metadata(evidence_context):
    values,model=evidence_context
    reply=exchange(values)
    assert reply['type']=='chat_done'
    citations=reply['data']['citations']
    assert len(citations)==2 and citations[0]['documentId']=='public'
    assert set(citations[0])=={'knowledgeBase','documentId','chunkId','score'}
    client=values[0]
    history=client.get(f'/api/customer/user/sessions/{values[11]}/messages',headers=customer_headers(values)).json()
    assert history[-1]['citations']==citations and history[-1]['finishReason']=='MODEL_STOP'
    assert 'retrievalSources' not in str(history) and 'documentReference' not in str(history)
    with SessionLocal() as db:
        bot=db.scalar(select(Message).where(Message.message_id==reply['data']['messageId']))
        retained=answer_evidence.decode(bot.answer_evidence_json)
        assert len(retained.retrievalSources)==2
        assert 'PUB-V1' not in bot.answer_evidence_json and 'PRIVATE-OWNER' not in bot.answer_evidence_json
    directory=client.get(source_path(values,reply['data']['messageId']),headers=customer_headers(values))
    assert directory.headers['cache-control']=='no-store'
    assert directory.json()[0]['status']=='AVAILABLE'
    assert directory.json()[1]=={'sourceIndex':1,'status':'UNAVAILABLE','title':None,'knowledgeBase':None,'versionNo':None,'sourceVersion':None}


def test_preview_uses_saved_version_and_rechecks_live_visibility(evidence_context):
    values,_=evidence_context
    reply=exchange(values); path=source_path(values,reply['data']['messageId'])
    client,auth,_,_,base,source,_,definition,data,*_=values
    sync(client,auth,base,source,[{'operation':'UPSERT','externalId':'public','title':'new title','content':'SKU42 warranty PUB-V2'}])
    # Even unbinding the agent does not rewrite the saved message's historical reference.
    ok(client.put(f"/api/aiconfig/agent/{definition['id']}",headers=auth,json={**data,'revision':1,'knowledgeBaseIds':[]}))
    preview=client.get(path+'/0',headers=customer_headers(values))
    assert preview.status_code==200 and preview.json()['content']=='SKU42 warranty PUB-V1'
    assert preview.json()['versionNo']==1 and preview.json()['title']=='SKU42 warranty'
    sync(client,auth,base,source,[{'operation':'DELETE','externalId':'public'}],before='c2',after='c3')
    assert client.get(path,headers=customer_headers(values)).json()[0]['status']=='UNAVAILABLE'
    hidden=client.get(path+'/0',headers=customer_headers(values))
    assert hidden.json()['status']=='UNAVAILABLE' and hidden.json()['content'] is None
    assert all(secret not in hidden.text for secret in ('SKU42','PUB-V1','new title'))


def test_preview_checks_message_scope_and_returns_no_store_on_every_error(evidence_context):
    values,_=evidence_context
    reply=exchange(values); path=source_path(values,reply['data']['messageId']); client=values[0]
    outsider={'Authorization':'Bearer '+values[10]['token']}
    for suffix,headers,status in [('',{},401),('/0',outsider,404),('/99',customer_headers(values),404),
            ('/-1',customer_headers(values),404),('/not-an-index',customer_headers(values),422)]:
        response=client.get(path+suffix,headers=headers)
        assert response.status_code==status and response.headers['cache-control']=='no-store'
    assert client.get(path.replace(reply['data']['messageId'],'knowledge-question'),headers=customer_headers(values)).status_code==404
    assert client.get(path.replace(reply['data']['messageId'],reply['data']['messageId'].lower()),headers=customer_headers(values)).status_code==404


def test_source_directory_does_not_read_bodies_and_restricted_preview_stays_hidden(evidence_context):
    values,_=evidence_context
    reply=exchange(values); path=source_path(values,reply['data']['messageId']); client=values[0]
    body_reads=[]
    def capture(connection,cursor,statement,parameters,execution_context,executemany):
        import re
        if re.search(r'managed_knowledge_revisions\.content\b',statement): body_reads.append(statement)
    event.listen(engine,'before_cursor_execute',capture)
    try:
        assert client.get(path,headers=customer_headers(values)).status_code==200
        response=client.get(path+'/1',headers=customer_headers(values))
        assert response.json()['status']=='UNAVAILABLE'
    finally: event.remove(engine,'before_cursor_execute',capture)
    assert not body_reads


def test_source_storage_fault_and_corruption_are_not_empty_success(evidence_context,monkeypatch):
    values,_=evidence_context
    reply=exchange(values); path=source_path(values,reply['data']['messageId']); client=values[0]
    original=answer_evidence.read_source
    def broken(*_args,**_kwargs): raise SQLAlchemyError('private database detail')
    monkeypatch.setattr(answer_evidence,'read_source',broken)
    response=client.get(path,headers=customer_headers(values))
    assert response.status_code==503 and 'private database' not in response.text
    assert response.headers['cache-control']=='no-store'
    monkeypatch.setattr(answer_evidence,'read_source',original)
    with SessionLocal() as db:
        bot=db.scalar(select(Message).where(Message.message_id==reply['data']['messageId']))
        bot.answer_evidence_json='{"retrievalSources":"corrupt"}'; db.commit()
    assert client.get(path,headers=customer_headers(values)).status_code==503
    assert client.get(path+'/0',headers=customer_headers(values)).status_code==503


def test_revoke_between_model_completion_and_message_save_discards_reply(evidence_context,monkeypatch):
    values,_=evidence_context
    client,auth,_,_,base,*_=values
    async def revoke(*args):
        result=await ORIGINAL_AGENT_ANSWER(*args)
        def disable():
            latest=ok(client.get('/api/ops/managed-knowledge/bases',headers=auth))[0]
            ok(client.patch(f"/api/ops/managed-knowledge/bases/{base['id']}/status",headers=auth,
                json={'expectedRevision':latest['revision'],'status':0}))
        await asyncio.to_thread(disable)
        return result
    monkeypatch.setattr(agent,'answer',revoke)
    assert exchange(values)['type']=='error'
    with SessionLocal() as db: assert db.query(Message).filter_by(sender_type='BOT').count()==0


def test_bot_insert_failure_cannot_leave_source_evidence_without_a_reply(evidence_context):
    values,_=evidence_context
    def fail(mapper,connection,target):
        if target.sender_type=='BOT': raise IntegrityError('synthetic insert error',None,None)
    event.listen(Message,'before_insert',fail)
    try: assert exchange(values)['type']=='error'
    finally: event.remove(Message,'before_insert',fail)
    with SessionLocal() as db:
        assert db.query(Message).filter_by(sender_type='BOT').count()==0
        assert all(row.answer_evidence_json is None for row in db.scalars(select(Message)))


def test_expired_customer_session_after_model_cannot_save_reply(evidence_context,monkeypatch):
    values,_=evidence_context
    async def revoke(*args):
        result=await ORIGINAL_AGENT_ANSWER(*args)
        with SessionLocal() as db:
            db.get(User,values[9]['userId']).session_epoch+=1; db.commit()
        return result
    monkeypatch.setattr(agent,'answer',revoke)
    assert exchange(values)['type']=='error'
    with SessionLocal() as db: assert db.query(Message).filter_by(sender_type='BOT').count()==0


def test_source_metadata_cannot_be_forged_from_answer_markers(evidence_context,monkeypatch):
    values,_=evidence_context
    async def forged(*_args): return '【知识来源】fake-base | guessed-doc | #999'
    monkeypatch.setattr(agent,'answer',forged)
    reply=exchange(values)
    assert reply['data']['citations']==[]
    assert values[0].get(source_path(values,reply['data']['messageId']),headers=customer_headers(values)).json()==[]


def test_vector_preview_uses_frozen_chunk_and_detects_corrupt_content(vector_context,monkeypatch):
    from app.models import KnowledgeVectorChunk,KnowledgeVectorIndex
    values,_=vector_context
    ok(build(values)); bind(values)
    monkeypatch.setattr(agent,'answer',ORIGINAL_AGENT_ANSWER)
    monkeypatch.setattr(agent,'ChatOpenAI',lambda **_kwargs:KnowledgeModel())
    monkeypatch.setattr(agent,'check_destination',lambda _url:None)
    reply=exchange(values)
    assert reply['type']=='chat_done' and len(reply['data']['citations'])==2
    path=source_path(values,reply['data']['messageId']); client=values[0]
    preview=client.get(path+'/0',headers=customer_headers(values))
    assert preview.json()['status']=='AVAILABLE' and preview.json()['content']=='SKU42 warranty PUB-V1'
    with SessionLocal() as db:
        chunk=db.scalar(select(KnowledgeVectorChunk).where(KnowledgeVectorChunk.content.like('%PUB-V1%')))
        chunk.content='corrupted'; db.commit()
    assert client.get(path+'/0',headers=customer_headers(values)).status_code==503
    with SessionLocal() as db:
        db.scalar(select(KnowledgeVectorIndex)).status='FAILED'; db.commit()
    reads=[]
    def capture(connection,cursor,statement,parameters,execution_context,executemany):
        import re
        if re.search(r'knowledge_vector_chunks\.content\b',statement): reads.append(statement)
    event.listen(engine,'before_cursor_execute',capture)
    try: assert client.get(path+'/0',headers=customer_headers(values)).json()['status']=='UNAVAILABLE'
    finally: event.remove(engine,'before_cursor_execute',capture)
    assert not reads
