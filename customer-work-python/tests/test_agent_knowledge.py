import asyncio
import copy
import json
from uuid import uuid4

import pytest
from fastapi import HTTPException
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration,ChatResult
from pydantic import Field
from sqlalchemy import event,select
from sqlalchemy.exc import SQLAlchemyError

from test_customer_flow import client,signup,ORIGINAL_AGENT_ANSWER
from test_runtime_config import management,create_model,create_agent
from test_mcp_drafts import save_draft
from app import agent,knowledge_runtime as kb,runtime_config
from app.db import SessionLocal,engine
from app.faq_recall import search_faq
from app.models import (AgentKnowledgeBinding,KnowledgeRetrievalObservation,ManagedKnowledgeBase,ManagedKnowledgeRevision,
    ManagedKnowledgeSource,Message,PromptVersionRecord,Ticket,User)

ROOT='/api/ops/managed-knowledge'


def ok(response):
    assert response.status_code==200,response.text
    return response.json()['data']


def corpus(client,auth,name='售后资料',documents=None):
    base=ok(client.post(ROOT+'/bases',headers=auth,json={'requestId':str(uuid4()),'name':name}))
    source=ok(client.post(f"{ROOT}/bases/{base['id']}/sources",headers=auth,json={
        'requestId':str(uuid4()),'sourceCode':'policy','sourceName':name+'来源'}))
    data={'requestId':'initial','checkpoint':'c1','fullSnapshot':True,'documents':documents or [
        {'operation':'UPSERT','externalId':'public','title':'SKU42 warranty','content':'SKU42 warranty PUB-V1'}]}
    version=ok(client.post(f"{ROOT}/bases/{base['id']}/sources/{source['id']}/sync",headers=auth,json=data))
    return base,source,version


def sync(client,auth,base,source,changes,before='c1',after='c2'):
    return ok(client.post(f"{ROOT}/bases/{base['id']}/sources/{source['id']}/sync",headers=auth,json={
        'requestId':after,'expectedCheckpoint':before,'checkpoint':after,'documents':changes}))


@pytest.fixture
def knowledge_context(management):
    client,auth,operator,env=management
    customer=signup(client,'knowledge-owner')
    other=signup(client,'knowledge-other')
    owner_acl={'mode':'RESTRICTED','allowedSubjectTypes':['USER'],'allowedSubjectIds':[customer['userId']],'allowedChannels':['user-ws']}
    wrong_acl={**owner_acl,'allowedSubjectIds':[other['userId']]}
    channel_acl={**owner_acl,'allowedChannels':['admin']}
    documents=[{'operation':'UPSERT','externalId':'public','title':'SKU42 warranty','content':'SKU42 warranty PUB-V1'},
        {'operation':'UPSERT','externalId':'owner','title':'SKU42 warranty owner','content':'SKU42 warranty PRIVATE-OWNER','acl':owner_acl},
        {'operation':'UPSERT','externalId':'other','title':'SKU42 warranty other','content':'SKU42 warranty PRIVATE-OTHER','acl':wrong_acl},
        {'operation':'UPSERT','externalId':'admin','title':'SKU42 warranty admin','content':'SKU42 warranty PRIVATE-ADMIN','acl':channel_acl}]
    base,source,version=corpus(client,auth,documents=documents)
    model=create_model(client,auth)
    definition,data=create_agent(client,auth,model['id'],knowledgeBaseIds=[base['id']])
    ok(client.post(f"/api/aiconfig/agent/{definition['id']}/default?revision=1",headers=auth))
    session=client.post('/api/customer/user/sessions',headers={'Authorization':'Bearer '+customer['token']}).json()['sessionId']
    with SessionLocal() as db:
        ticket=db.scalar(select(Ticket).where(Ticket.session_id==session))
        db.add(Message(message_id='knowledge-question',session_id=session,ticket_id=ticket.id,sender_type='USER',
            sender_id=customer['userId'],content='SKU42 warranty',created_at_ms=1)); db.commit()
    return client,auth,operator,env,base,source,version,definition,data,customer,other,session


def context(values):
    _,_,_,env,_,_,_,_,_,customer,_,session=values
    return kb.KnowledgeContext(runtime_config.resolve(env,'base'),customer['userId'],session,'knowledge-question',customer['token'])


def test_binding_freezes_versions_and_filters_acl_before_body_read(knowledge_context):
    values=knowledge_context
    client,auth,operator,_,base,source,version,definition,data,_,_,_=values
    assert client.get('/api/aiconfig/knowledge-base-options').status_code==401
    assert client.get('/api/aiconfig/knowledge-base-options',headers=operator).status_code==403
    option=ok(client.get('/api/aiconfig/knowledge-base-options',headers=auth))[0]
    assert option['currentVersionId']==version['knowledgeBaseVersionId']
    assert definition['knowledgeBaseVersionIds']==[version['knowledgeBaseVersionId']]
    selected=[]
    def inspect_reads(connection,cursor,statement,parameters,execution_context,executemany):
        import re
        if re.search(r'managed_knowledge_revisions\.content\b',statement) and ' IN (' in statement:
            clause=statement.split(' IN (',1)[1].split(')',1)[0]
            selected.extend(list(parameters)[:clause.count('?')])
    event.listen(engine,'before_cursor_execute',inspect_reads)
    try:
        hits=context(values).prefetch()
    finally:
        event.remove(engine,'before_cursor_execute',inspect_reads)
    body=str(hits)
    assert 'PUB-V1' in body and 'PRIVATE-OWNER' in body
    assert 'PRIVATE-OTHER' not in body and 'PRIVATE-ADMIN' not in body
    with SessionLocal() as db:
        denied=list(db.scalars(select(ManagedKnowledgeRevision.id).where(ManagedKnowledgeRevision.content.like('%PRIVATE-OTHER%')|
            ManagedKnowledgeRevision.content.like('%PRIVATE-ADMIN%'))))
    assert selected and not set(denied)&set(selected)
    sync(client,auth,base,source,[{'operation':'UPSERT','externalId':'public','title':'SKU42 warranty','content':'SKU42 warranty PUB-V2'}])
    assert 'PUB-V1' in str(context(values).prefetch()) and 'PUB-V2' not in str(context(values).prefetch())
    changed=ok(client.put(f"/api/aiconfig/agent/{definition['id']}",headers=auth,json={**data,'revision':1}))
    assert changed['knowledgeBindings'][0]['versionNo']==2
    assert 'PUB-V2' in str(context(values).prefetch())


def test_drafts_revalidate_latest_version_without_changing_live_until_publish(knowledge_context):
    values=knowledge_context
    client,auth,_,_,base,source,_,definition,data,*_=values
    draft=save_draft(client,auth,data,definition)
    sync(client,auth,base,source,[{'operation':'UPSERT','externalId':'public','title':'SKU42 warranty','content':'SKU42 warranty DRAFT-LATEST'}])
    assert 'DRAFT-LATEST' not in str(context(values).prefetch())
    path='/api/aiconfig/agent-drafts/'+draft['id']+'/publish'
    receipt=ok(client.post(path,headers=auth,json={'expectedVersion':1}))
    assert receipt['configuration']['knowledgeBindings'][0]['versionNo']==2
    assert ok(client.post(path,headers=auth,json={'expectedVersion':1}))==receipt
    assert 'DRAFT-LATEST' in str(context(values).prefetch())
    with SessionLocal() as db:
        row=db.scalar(select(AgentKnowledgeBinding))
        assert row.version_id==receipt['configuration']['knowledgeBaseVersionIds'][0]


def test_unbound_global_documents_do_not_enter_managed_agent_search(knowledge_context):
    values=knowledge_context
    client,auth,_,_,_,_,_,definition,data,*_=values
    base,_,version=corpus(client,auth,'其他知识',documents=[
        {'operation':'UPSERT','externalId':'other','title':'SKU42 warranty','content':'SKU42 warranty UNBOUND-GLOBAL'}])
    ok(client.post(f"{ROOT}/bases/{base['id']}/versions/{version['knowledgeBaseVersionId']}/publish",headers=auth))
    assert 'UNBOUND-GLOBAL' in search_faq.invoke({'query':'SKU42 warranty'})
    assert 'UNBOUND-GLOBAL' not in context(values).tool().invoke({'query':'SKU42 warranty'})
    ok(client.put(f"/api/aiconfig/agent/{definition['id']}",headers=auth,json={**data,'revision':1,'knowledgeBaseIds':[]}))
    assert json.loads(context(values).tool().invoke({'query':'SKU42 warranty'}))['hits']==[]


def test_live_acl_delete_disable_and_global_projection_revocation(knowledge_context):
    values=knowledge_context
    client,auth,operator,_,base,source,version,_,_,customer,_,_=values
    ok(client.post(f"{ROOT}/bases/{base['id']}/versions/{version['knowledgeBaseVersionId']}/publish",headers=auth))
    assert 'PUB-V1' in search_faq.invoke({'query':'SKU42 warranty'})
    used=context(values); assert used.prefetch()
    restricted={'mode':'RESTRICTED','allowedSubjectTypes':['ADMIN_USER']}
    sync(client,auth,base,source,[{'operation':'UPSERT','externalId':'public','title':'SKU42 warranty',
        'content':'SKU42 warranty PUB-V1','acl':restricted},{'operation':'DELETE','externalId':'owner'}])
    assert context(values).prefetch()==[]
    assert json.loads(search_faq.invoke({'query':'SKU42 warranty'}))['hits']==[]
    with pytest.raises(HTTPException): used.validate()
    current=ok(client.get(f"{ROOT}/bases/{base['id']}/sources",headers=auth))[0]
    url=f"{ROOT}/bases/{base['id']}/sources/{source['id']}/status"
    assert client.patch(url,headers=operator,json={'expectedRevision':current['revision'],'status':0}).status_code==403
    ok(client.patch(url,headers=auth,json={'expectedRevision':current['revision'],'status':0}))
    assert client.patch(url,headers=auth,json={'expectedRevision':current['revision'],'status':1}).status_code==409
    latest=ok(client.get(ROOT+'/bases',headers=auth))[0]
    ok(client.patch(f"{ROOT}/bases/{base['id']}/status",headers=auth,json={'expectedRevision':latest['revision'],'status':0}))
    assert context(values).prefetch()==[]


def test_invalid_bindings_corruption_identity_and_metadata_audit(knowledge_context):
    values=knowledge_context
    client,auth,operator,env,base,_,_,definition,data,customer,other,session=values
    for identities in ([base['id'],base['id']],[0],[99999]):
        assert client.post('/api/aiconfig/agent',headers=auth,json={**data,'agentCode':'bad','knowledgeBaseIds':identities}).status_code==400
    empty=ok(client.post(ROOT+'/bases',headers=auth,json={'requestId':str(uuid4()),'name':'empty'}))
    assert client.post('/api/aiconfig/agent',headers=auth,json={**data,'agentCode':'empty','knowledgeBaseIds':[empty['id']]}).status_code==400
    runtime=runtime_config.resolve(env,'base')
    bad=kb.KnowledgeContext(runtime,other['userId'],session,'knowledge-question',customer['token'])
    assert bad.prefetch()==[]
    assert context(values).prefetch()
    audit=ok(client.get('/api/aiconfig/knowledge-retrievals',headers=auth))
    assert audit['total']==2 and {row['status'] for row in audit['list']}=={'HIT','BLOCKED'}
    assert next(row for row in audit['list'] if row['status']=='HIT')['references'][0]['citation']==1
    assert client.get('/api/aiconfig/knowledge-retrievals',headers=operator).status_code==403
    assert all(secret not in str(audit) for secret in ('PRIVATE-OWNER','SKU42 warranty',customer['token']))
    with SessionLocal() as db:
        row=db.scalar(select(ManagedKnowledgeRevision).where(ManagedKnowledgeRevision.content.like('%PUB-V1%')))
        row.content='CORRUPTED'; db.commit()
    assert context(values).prefetch()==[]
    assert not kb.allowed('{"mode":"PUBLIC","allowedSubjectIds":["any"]}',customer['userId'])


class KnowledgeModel(BaseChatModel):
    seen:list=Field(default_factory=list,exclude=True)
    hook:object=Field(default=None,exclude=True)
    @property
    def _llm_type(self): return 'isolated-knowledge-model'
    def bind_tools(self,tools,**kwargs): return self
    def get_num_tokens(self,text): return len(text)//3+1
    def get_num_tokens_from_messages(self,messages,tools=None): return sum(self.get_num_tokens(str(m.content)) for m in messages)
    def _generate(self,messages,stop=None,run_manager=None,**kwargs):
        self.seen.append(messages)
        if self.hook: self.hook()
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content='依据资料 [1] 作答'))])


def test_real_agent_injects_once_without_persisting_document_body(knowledge_context,monkeypatch):
    values=knowledge_context
    *_,customer,_,session=values
    model=KnowledgeModel()
    monkeypatch.setattr(agent,'ChatOpenAI',lambda **_kwargs:model)
    monkeypatch.setattr(agent,'check_destination',lambda _url:None)
    history=[{'role':'user','content':'SKU42 warranty'}]; original=copy.deepcopy(history)
    result=asyncio.run(ORIGINAL_AGENT_ANSWER(customer['userId'],history,session,'knowledge-question',customer['token']))
    assert result=='依据资料 [1] 作答' and history==original
    provider=str(model.seen)
    assert 'PUB-V1' in provider and 'PRIVATE-OWNER' in provider and 'PRIVATE-OTHER' not in provider
    assert provider.count('retrieved_knowledge_')==2  # One open/close boundary, not duplicate injection.
    with SessionLocal() as db:
        assert db.query(Message).count()==1
        assert all('PRIVATE-OWNER' not in row.content and 'PUB-V1' not in row.content for row in db.scalars(select(PromptVersionRecord)))
        assert db.query(KnowledgeRetrievalObservation).count()==1


def test_revocation_during_model_execution_discards_final_answer(knowledge_context,monkeypatch):
    values=knowledge_context
    client,auth,_,_,base,source,_,_,_,customer,_,session=values
    def revoke():
        sync(client,auth,base,source,[{'operation':'DELETE','externalId':'public'},{'operation':'DELETE','externalId':'owner'}])
    model=KnowledgeModel(hook=revoke)
    monkeypatch.setattr(agent,'ChatOpenAI',lambda **_kwargs:model)
    monkeypatch.setattr(agent,'check_destination',lambda _url:None)
    with pytest.raises(HTTPException,match='知识访问权限'):
        asyncio.run(ORIGINAL_AGENT_ANSWER(customer['userId'],[{'role':'user','content':'SKU42 warranty'}],session,'knowledge-question',customer['token']))


def test_retrieval_fault_is_degraded_not_a_false_knowledge_miss(knowledge_context,monkeypatch):
    values=knowledge_context
    original=kb.metadata_rows
    def unavailable(*_args,**_kwargs): raise SQLAlchemyError('synthetic-unavailable')
    monkeypatch.setattr(kb,'metadata_rows',unavailable)
    assert context(values).prefetch()==[]
    monkeypatch.setattr(kb,'metadata_rows',original)
    assert context(values).search('completely-unmatched-token')==[]
    with SessionLocal() as db:
        assert set(db.scalars(select(KnowledgeRetrievalObservation.status)))=={'DEGRADED','MISS'}
