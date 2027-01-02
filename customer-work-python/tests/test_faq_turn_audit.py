import json
from uuid import uuid4
import pytest
from langchain_core.messages import AIMessage,ToolMessage
from langchain_core.outputs import ChatGeneration,ChatResult
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from test_customer_flow import client,ORIGINAL_AGENT_ANSWER
from test_runtime_config import management
from test_agent_knowledge import knowledge_context,KnowledgeModel,ok,corpus
from test_answer_evidence import exchange,source_path,customer_headers
from app import agent,turn_recorder
from app.answer_evidence import decode
from app.db import SessionLocal
from app.models import AgentTurnObservation,ToolExecutionObservation,KnowledgeRetrievalObservation,ModelCallObservation,Message,FaqRevision


class FaqModel(KnowledgeModel):
    requested_tool: str = 'search_faq'
    requested_args: dict = Field(default_factory=lambda:{'query':'物流查询'})
    def _generate(self,messages,stop=None,run_manager=None,**kwargs):
        self.seen.append(messages)
        if not any(isinstance(item,ToolMessage) for item in messages):
            value=AIMessage(content='',tool_calls=[{'name':self.requested_tool,'args':self.requested_args,'id':'local-faq-call','type':'tool_call'}])
        else: value=AIMessage(content='请参考本轮资料 [1]。')
        return ChatResult(generations=[ChatGeneration(message=value)])


@pytest.fixture
def faq_turn(knowledge_context,monkeypatch):
    values=knowledge_context
    client,auth,_,_,_,_,_,definition,data,*_=values
    ok(client.put(f"/api/aiconfig/agent/{definition['id']}",headers=auth,json={**data,'revision':1,'knowledgeBaseIds':[]}))
    payload={'requestId':str(uuid4()),'question':'物流查询','answer':'旧版物流规则 FAQ-V1','keywords':'物流','source':'测试手册','enabled':True}
    faq=ok(client.post('/api/ops/local-faq',headers=auth,json=payload))
    model=FaqModel()
    monkeypatch.setattr(agent,'answer',ORIGINAL_AGENT_ANSWER)
    monkeypatch.setattr(agent,'ChatOpenAI',lambda **_kwargs:model)
    monkeypatch.setattr(agent,'check_destination',lambda *_args:None)
    return values,faq,payload,model


def test_native_faq_sources_and_framework_audit_are_correlated_without_secrets(faq_turn):
    values,faq,_,model=faq_turn
    completed=exchange(values,'物流查询')
    assert completed['type']=='chat_done' and completed['data']['citations'][0]['documentId']==f"faq-{faq['id']}"
    client,auth=values[:2]
    with SessionLocal() as db:
        bot=db.scalar(select(Message).where(Message.message_id==completed['data']['messageId']))
        assert bot.reply_to_message_id
        assert 'FAQ-V1' not in bot.answer_evidence_json
        assert decode(bot.answer_evidence_json).retrievalSources[0].documentReference.kind=='FAQ'
        root=db.get(AgentTurnObservation,bot.reply_to_message_id)
        assert root.status=='COMPLETED' and root.tool_capture_status==root.knowledge_capture_status=='COMPLETE'
        tools=db.scalars(select(ToolExecutionObservation).where(ToolExecutionObservation.message_id==root.message_id)).all()
        assert [(tool.tool_name,tool.tool_kind,tool.status) for tool in tools]==[('search_faq','KNOWLEDGE','SUCCEEDED')]
        observations=db.scalars(select(ModelCallObservation).where(ModelCallObservation.message_id==root.message_id)).all()
        assert len(observations)==2
        identity=observations[0].id
    detail=ok(client.get('/api/system/ai-audit/'+identity,headers=auth))
    assert detail['answerAssociation']=={'status':'RECORDED','messageId':completed['data']['messageId']}
    assert detail['tools'][0]['name']=='search_faq' and detail['knowledge'][0]['kind']=='FAQ'
    assert detail['turnCapture']['promptFingerprint'] and all(secret not in str(detail['tools']) for secret in ('物流查询','FAQ-V1','测试手册'))
    assert client.get('/api/system/ai-audit/'+identity,headers=values[2]).status_code==403


def test_faq_preview_freezes_version_and_live_disable_revokes_all_old_previews(faq_turn):
    values,faq,payload,_=faq_turn
    reply=exchange(values,'物流查询'); path=source_path(values,reply['data']['messageId'])
    client,auth=values[:2]
    assert client.get(path+'/0',headers=customer_headers(values)).json()['content']=='旧版物流规则 FAQ-V1'
    updated=ok(client.put(f"/api/ops/local-faq/{faq['id']}",headers=auth,json={**payload,'revision':1,'answer':'新版 FAQ-V2'}))
    assert updated['revision']==2
    assert client.get(path+'/0',headers=customer_headers(values)).json()['content']=='旧版物流规则 FAQ-V1'
    ok(client.put(f"/api/ops/local-faq/{faq['id']}",headers=auth,json={**payload,'revision':2,'enabled':False}))
    response=client.get(path+'/0',headers=customer_headers(values))
    assert response.json()['status']=='UNAVAILABLE' and response.json()['title'] is None and response.json()['content'] is None
    assert response.headers['cache-control']=='no-store'
    assert client.get(path+'/0',headers={'Authorization':'Bearer '+values[10]['token']}).status_code==404


def test_environment_global_public_projection_has_real_sources(faq_turn):
    values,faq,_,_=faq_turn
    client,auth=values[:2]
    ok(client.delete(f"/api/ops/local-faq/{faq['id']}?revision=1",headers=auth))
    base,_,version=corpus(client,auth,'公开物流',documents=[{'operation':'UPSERT','externalId':'tracking','title':'物流查询','content':'物流查询 GLOBAL-V1'}])
    ok(client.post(f"/api/ops/managed-knowledge/bases/{base['id']}/versions/{version['knowledgeBaseVersionId']}/publish",headers=auth))
    selection=ok(client.get('/api/aiconfig/runtime',headers=auth))
    ok(client.post('/api/aiconfig/runtime/environment',headers=auth,params={'revision':selection['revision']}))
    reply=exchange(values,'物流查询')
    assert reply['type']=='chat_done' and reply['data']['citations'][0]['knowledgeBase']=='公开物流'
    preview=client.get(source_path(values,reply['data']['messageId'])+'/0',headers=customer_headers(values))
    assert preview.json()['content']=='物流查询 GLOBAL-V1'
    with SessionLocal() as db:
        row=db.scalar(select(KnowledgeRetrievalObservation))
        assert row.agent_id is None and row.retrieval_kind=='GLOBAL'


def test_faq_revoked_during_model_cannot_be_saved(faq_turn,monkeypatch):
    values,faq,payload,_=faq_turn
    original=ORIGINAL_AGENT_ANSWER
    async def revoke(*args):
        result=await original(*args)
        import asyncio
        await asyncio.to_thread(values[0].put,f"/api/ops/local-faq/{faq['id']}",headers=values[1],json={**payload,'revision':1,'enabled':False})
        return result
    monkeypatch.setattr(agent,'answer',revoke)
    assert exchange(values,'物流查询')['type']=='error'
    with SessionLocal() as db: assert db.query(Message).filter_by(sender_type='BOT').count()==0


def test_audit_failure_never_repeats_or_blocks_tool_execution(faq_turn,monkeypatch):
    values,_,_,model=faq_turn
    def unavailable(): raise IntegrityError('private audit detail',None,None)
    monkeypatch.setattr(turn_recorder,'SessionLocal',unavailable)
    reply=exchange(values,'物流查询')
    assert reply['type']=='chat_done' and len(model.seen)==2
    with SessionLocal() as db: assert db.query(AgentTurnObservation).count()==0


def test_partial_tool_capture_is_visible_as_partial(faq_turn,monkeypatch):
    values,*_=faq_turn
    monkeypatch.setattr(turn_recorder.TurnRecorder,'end',lambda self,*_args:setattr(self,'partial',True))
    assert exchange(values,'物流查询')['type']=='chat_done'
    with SessionLocal() as db:
        root=db.scalar(select(AgentTurnObservation))
        assert root.tool_capture_status=='PARTIAL'
        assert db.scalar(select(ToolExecutionObservation.status))=='STARTED'
        db.add(AgentTurnObservation(message_id='cancelled-probe',session_id=values[11],user_id=values[9]['userId'],
            model_name='test',status='PROCESSING',tool_capture_status='STARTED',knowledge_capture_status='STARTED',started_at_ms=1)); db.commit()
    from types import SimpleNamespace
    cancelled=turn_recorder.TurnRecorder('cancelled-probe')
    cancelled.knowledge=SimpleNamespace(capture_complete=True)
    cancelled.finish('CANCELLED')
    with SessionLocal() as db:
        row=db.get(AgentTurnObservation,'cancelled-probe')
        assert row.tool_capture_status==row.knowledge_capture_status=='PARTIAL'


def test_failed_turn_does_not_claim_the_next_question_answer(faq_turn):
    values,*_=faq_turn
    client,auth=values[:2]; customer,session=values[9],values[11]
    with SessionLocal() as db:
        ticket_id=db.scalar(select(Message.ticket_id).where(Message.message_id=='knowledge-question'))
        db.add(Message(message_id='failed-question',session_id=session,ticket_id=ticket_id,sender_type='USER',sender_id=customer['userId'],content='failed',created_at_ms=10))
        db.flush()
        db.add(ModelCallObservation(id='failed-call',session_id=session,message_id='failed-question',model_name='test',status='FAILED',started_at_ms=11))
        db.add(Message(message_id='next-question',session_id=session,ticket_id=ticket_id,sender_type='USER',sender_id=customer['userId'],content='next',created_at_ms=20))
        db.flush()
        db.add(Message(message_id='next-answer',reply_to_message_id='next-question',session_id=session,ticket_id=ticket_id,sender_type='BOT',content='belongs to next',created_at_ms=30))
        db.commit()
    detail=ok(client.get('/api/system/ai-audit/failed-call',headers=auth))
    assert detail['answer']=='' and detail['answerAssociation']['status']=='NOT_PERSISTED'
    assert detail['turnCapture'] is None and detail['tools']==[]
    with SessionLocal() as db:
        db.query(Message).filter(Message.message_id.in_(['next-question','next-answer'])).delete(synchronize_session=False)
        db.add(AgentTurnObservation(message_id='failed-question',session_id=session,user_id=customer['userId'],
            model_name='test',status='FAILED',tool_capture_status='COMPLETE',knowledge_capture_status='COMPLETE',started_at_ms=11,finished_at_ms=12))
        # An unlinked bot with a later ID is not evidence of this new failed turn.
        db.add(Message(message_id='unrelated-bot',session_id=session,ticket_id=ticket_id,sender_type='BOT',content='unrelated',created_at_ms=31))
        db.commit()
    detail=ok(client.get('/api/system/ai-audit/failed-call',headers=auth))
    assert detail['answer']=='' and detail['turnCapture']['status']=='FAILED'


def test_actual_system_tool_is_classified_without_storing_its_input_or_result(faq_turn):
    from app.models import SystemTool
    values,_,_,model=faq_turn
    client,auth,_,_,_,_,_,definition,data,*_=values
    with SessionLocal() as db:
        db.add(SystemTool(id=2,tool_code='devtoolbox',tool_name='local',enabled=True,created_at_ms=1,updated_at_ms=1)); db.commit()
    ok(client.put(f"/api/aiconfig/agent/{definition['id']}",headers=auth,json={**data,'revision':2,'knowledgeBaseIds':[],'systemToolIds':[2]}))
    model.requested_tool='base64_encode'; model.requested_args={'text':'private-tool-input'}
    assert exchange(values,'工具测试')['type']=='chat_done'
    with SessionLocal() as db:
        tool=db.scalar(select(ToolExecutionObservation))
        assert tool.tool_kind=='SYSTEM' and tool.status=='SUCCEEDED' and tool.finished_at_ms is not None
        assert set(tool.__table__.columns.keys())=={'id','message_id','tool_name','tool_kind','status','started_at_ms','finished_at_ms'}
