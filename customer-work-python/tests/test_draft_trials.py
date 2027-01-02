import json
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from uuid import uuid4

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage,ToolMessage
from langchain_core.outputs import ChatGeneration,ChatResult
from pydantic import Field
from sqlalchemy import select

from test_customer_flow import client
from test_runtime_config import management,create_model,create_agent
from test_mcp_drafts import save_draft,other_admin
from app import draft_trials as trials,draft_trial_runner as runner,model_endpoints,subject_quota
from app.db import SessionLocal
from app.models import AgentDraftTrial,AgentDraft,AgentDefinition,RuntimeSelection,Message,Ticket,SystemTool,ModelDeployment,AdminAccount


def ok(response):
    assert response.status_code==200,response.text
    return response.json()['data']


class TrialModel(BaseChatModel):
    calls:list=Field(default_factory=list)
    offered:list=Field(default_factory=list)
    steps:list=Field(default_factory=list)
    answer:str='本次试用完成'
    action:object=None

    @property
    def _llm_type(self): return 'isolated-draft-trial'
    def bind_tools(self,tools,**kwargs):
        self.offered.append([getattr(t,'name',t.get('name') if isinstance(t,dict) else '') for t in tools])
        return self
    def _generate(self,messages,stop=None,run_manager=None,**kwargs):
        self.calls.append(messages)
        count=sum(isinstance(item,ToolMessage) for item in messages)
        if self.action: self.action(count)
        if count<len(self.steps):
            name,arguments=self.steps[count]
            message=AIMessage(content='',tool_calls=[{'name':name,'args':arguments,'id':f'trial-tool-{count}','type':'tool_call'}],
                usage_metadata={'input_tokens':3,'output_tokens':2,'total_tokens':5})
        else: message=AIMessage(content=self.answer,usage_metadata={'input_tokens':3,'output_tokens':2,'total_tokens':5})
        return ChatResult(generations=[ChatGeneration(message=message)])


@pytest.fixture
def trial_context(management,monkeypatch):
    client,auth,operator,environment=management
    monkeypatch.setattr(trials,'settings',environment)
    monkeypatch.setattr(runner,'settings',environment)
    monkeypatch.setattr(model_endpoints,'check_destination',lambda *_args:None)
    model=create_model(client,auth)
    definition,configuration=create_agent(client,auth,model['id'])
    draft=save_draft(client,auth,configuration,definition)
    fake=TrialModel()
    monkeypatch.setattr(runner,'ChatOpenAI',lambda **_kwargs:fake)
    return client,auth,operator,model,definition,configuration,draft,fake


def route(draft): return f"/api/aiconfig/agent-drafts/{draft['id']}/trials"
def start(values,identity=None,text='试用问题',version=1):
    client,auth,*_=values
    return client.put(route(values[6])+'/'+(identity or str(uuid4())),headers={**auth,'Content-Type':'application/json'},
        content=json.dumps({'expectedDraftVersion':version,'input':text},ensure_ascii=True).encode())


def test_preflight_owner_permissions_no_store_and_no_production_changes(trial_context):
    values=trial_context; client,auth,operator,model,definition,_,draft,fake=values
    path=route(draft)
    for headers,status in [({},401),(operator,403),(other_admin(auth),404)]:
        for suffix in ('/preview','', '/'+str(uuid4())):
            response=client.get(path+suffix,headers=headers)
            assert response.status_code==status and response.headers['cache-control']=='no-store'
    before=ok(client.get('/api/aiconfig/runtime',headers=auth))
    preview=ok(client.get(path+'/preview',headers=auth))
    assert preview['draftVersion']==1 and preview['models']==[f"{model['id']}: test-chat"]
    assert len(preview['configurationFingerprint'])==64 and not fake.calls
    schema=client.get('/openapi.json').json()['paths']
    base='/api/aiconfig/agent-drafts/{draftId}/trials'
    assert set(schema[base+'/{trialId}'])=={'get','put'} and base+'/preview' in schema and base in schema
    assert {p['name'] for p in schema[base+'/{trialId}']['put']['parameters'] if p['in']=='path'}=={'draftId','trialId'}
    assert ok(client.get('/api/aiconfig/runtime',headers=auth))==before
    for text in ('   ','a\0b'):
        assert start(values,text=text).status_code==400
    assert start(values,text='\ud800').status_code==422
    with SessionLocal() as db:
        assert db.query(AgentDraftTrial).count()==db.query(Message).count()==db.query(Ticket).count()==0
        assert db.get(AgentDefinition,definition['id']).revision==1


def test_native_deep_agent_compute_usage_and_no_implicit_tool_capabilities(trial_context):
    values=trial_context; client,auth,_,_,definition,config,draft,fake=values
    with SessionLocal() as db:
        db.add(SystemTool(id=2,tool_code='devtoolbox',tool_name='本地计算',enabled=True,created_at_ms=1,updated_at_ms=1)); db.commit()
    config={**config,'systemToolIds':[2]}
    values=list(values); values[6]=save_draft(client,auth,config,definition)
    fake.steps=[('base64_encode',{'text':'private-input'})]
    receipt=ok(start(values))
    assert receipt['phase']=='SUCCEEDED' and receipt['configurationMatch']=='MATCH'
    assert receipt['result']['reportedTokens']==10 and receipt['result']['attemptedTools']==['base64_encode']
    assert all('task' not in offered and 'write_file' not in offered and 'get_my_orders' not in offered for offered in fake.offered)
    assert 'private-input' in str(fake.calls[1])
    with SessionLocal() as db:
        row=db.scalar(select(AgentDraftTrial))
        assert all(value not in row.snapshot_json for value in ('synthetic-stored-secret','private-input','credential_ciphertext','apiKey'))
        assert db.query(Message).count()==db.query(Ticket).count()==0


def test_repeat_conflict_history_and_current_configuration_match(trial_context):
    values=trial_context; client,auth,_,_,definition,configuration,draft,fake=values
    identity=str(uuid4()); first=ok(start(values,identity))
    assert ok(start(values,identity))['id']==first['id'] and len(fake.calls)==1
    assert start(values,identity,text='不同问题').status_code==409
    summary=ok(client.get(route(draft),headers=auth))
    assert len(summary)==1 and summary[0]['phase']=='SUCCEEDED' and 'result' not in summary[0]
    save_draft(client,auth,{**configuration,'systemPrompt':'changed'},definition,identity=draft['id'],expected=1)
    recovered=ok(start(values,identity))
    assert recovered['configurationMatch']=='CHANGED' and len(fake.calls)==1
    assert client.get(route(draft)+'/'+identity,headers=other_admin(auth)).status_code==404
    assert start(values,version=1).status_code==409


def test_unoffered_tool_call_is_rejected_before_any_execution(trial_context):
    values=trial_context; fake=values[-1]
    fake.steps=[('request_refund',{'orderId':'foreign-order'})]
    receipt=ok(start(values))
    assert receipt['phase']=='FAILED' and receipt['errorCode']=='TRIAL_TOOL_RESTRICTED' and receipt['result'] is None
    assert len(fake.calls)==1


def test_concurrent_duplicate_has_one_execution_and_recoverable_running_receipt(trial_context):
    values=trial_context; client,auth,*_=values; fake=values[-1]
    entered,released=threading.Event(),threading.Event()
    def pause(_count):
        entered.set(); assert released.wait(15)
    fake.action=pause; identity=str(uuid4())
    with ThreadPoolExecutor(max_workers=1) as executor:
        pending=executor.submit(start,values,identity)
        try:
            assert entered.wait(15)
            duplicate=ok(start(values,identity))
            assert duplicate['phase']=='RUNNING'
            assert ok(client.get(route(values[6])+'/'+identity,headers=auth))['phase']=='RUNNING'
        finally: released.set()
        assert ok(pending.result(timeout=15))['phase']=='SUCCEEDED'
    assert len(fake.calls)==1


def test_expired_trial_and_late_terminal_write_never_reexecute(trial_context):
    values=trial_context; client,auth,*_=values
    identity=str(uuid4()); data=trials.TrialInput(expectedDraftVersion=1,input='试用问题')
    assert trials.accept(values[6]['id'],identity,data,'manager',0)[0]
    with SessionLocal() as db:
        row=db.get(AgentDraftTrial,('manager',values[6]['id'],identity)); row.deadline_at_ms=1; db.commit()
    receipt=ok(client.get(route(values[6])+'/'+identity,headers=auth))
    assert receipt['phase']=='UNKNOWN' and receipt['errorCode']=='TRIAL_RESULT_UNKNOWN'
    trials.finish(('manager',values[6]['id'],identity),'SUCCEEDED',payload={'answer':'too late'})
    assert ok(start(values,identity))['phase']=='UNKNOWN' and not values[-1].calls


def test_model_unavailable_preflight_and_admin_revocation_during_execution(trial_context):
    values=trial_context; client,auth,_,model,*_=values
    with SessionLocal() as db:
        db.get(ModelDeployment,model['id']).enabled=False; db.commit()
    assert start(values).status_code==400
    with SessionLocal() as db:
        assert db.query(AgentDraftTrial).count()==0
        db.get(ModelDeployment,model['id']).enabled=True; db.commit()
    def revoke(_count):
        with SessionLocal() as db: db.get(AdminAccount,'manager').session_epoch+=1; db.commit()
    values[-1].action=revoke
    assert start(values).status_code==401
    with SessionLocal() as db:
        row=db.scalar(select(AgentDraftTrial))
        assert row.phase=='FAILED' and row.result_json is None and row.error_code=='TRIAL_EXECUTION_FAILED'


def test_quota_only_once_after_unique_acceptance_and_read_routes_never_debit(trial_context,monkeypatch):
    values=trial_context; client,auth,*_=values
    calls=[]
    monkeypatch.setattr(subject_quota,'check',lambda *args:(calls.append('check') or subject_quota.QuotaDecision.allow()))
    monkeypatch.setattr(subject_quota,'record_request',lambda *args:calls.append('request'))
    identity=str(uuid4()); assert ok(start(values,identity))['phase']=='SUCCEEDED'
    ok(start(values,identity)); ok(client.get(route(values[6])+'/preview',headers=auth)); ok(client.get(route(values[6]),headers=auth))
    assert calls==['check','request']


def test_terminal_write_failure_does_not_grant_a_second_model_execution(trial_context,monkeypatch):
    values=trial_context; identity=str(uuid4())
    original=trials.finish
    def fail(*_args,**_kwargs): raise RuntimeError('private storage detail')
    monkeypatch.setattr(trials,'finish',fail)
    with pytest.raises(RuntimeError,match='private storage detail'): start(values,identity)
    monkeypatch.setattr(trials,'finish',original)
    receipt=ok(start(values,identity))
    assert receipt['phase']=='RUNNING' and len(values[-1].calls)==1


def test_frozen_skill_and_knowledge_use_admin_acl_and_preserve_original_versions(trial_context):
    from test_agent_knowledge import corpus
    from test_skill_runtime import create_skill,skill_payload
    values=list(trial_context); client,auth,_,_,definition,configuration,_,fake=values
    skill,_=create_skill(client,auth)
    acl={'mode':'RESTRICTED','allowedSubjectTypes':['ADMIN_USER'],'allowedSubjectIds':['manager'],
        'allowedChannels':['admin-draft-trial']}
    docs=[{'operation':'UPSERT','externalId':'public','title':'SKU42 warranty','content':'SKU42 warranty PUBLIC-V1'},
        {'operation':'UPSERT','externalId':'admin','title':'SKU42 warranty admin','content':'SKU42 warranty ADMIN-V1','acl':acl},
        {'operation':'UPSERT','externalId':'other','title':'SKU42 warranty other','content':'SKU42 warranty OTHER-PRIVATE',
            'acl':{**acl,'allowedSubjectIds':['other']}},
        {'operation':'UPSERT','externalId':'user','title':'SKU42 warranty user','content':'SKU42 warranty USER-PRIVATE',
            'acl':{**acl,'allowedSubjectTypes':['USER']}}]
    base,_,_=corpus(client,auth,documents=docs)
    values[6]=save_draft(client,auth,{**configuration,'knowledgeBaseIds':[base['id']],'skillIds':[skill['id']]},definition)
    fake.steps=[('read_skill_file',{'code':'order-policy','path':'references/policy.txt'}),
        ('search_knowledge_bases',{'query':'SKU42 warranty'})]
    def edit(count):
        if count==0:
            assert client.put(f"/api/aiconfig/skill/{skill['id']}",headers=auth,
                json=skill_payload(body='PINNED-V2',reference='REFERENCE-V2')).status_code==200
    fake.action=edit
    receipt=ok(start(values))
    assert receipt['phase']=='SUCCEEDED' and receipt['configurationMatch']=='CHANGED'
    seen=str(fake.calls[-1])
    assert 'REFERENCE-V1' in seen and 'REFERENCE-V2' not in seen
    assert 'ADMIN-V1' in seen and 'PUBLIC-V1' in seen and 'OTHER-PRIVATE' not in seen and 'USER-PRIVATE' not in seen


def test_resource_revocation_after_retrieval_prevents_saving_an_answer(trial_context):
    from test_agent_knowledge import corpus
    from app.models import ManagedKnowledgeBase
    values=list(trial_context); client,auth,_,_,definition,configuration,_,fake=values
    base,_,_=corpus(client,auth)
    values[6]=save_draft(client,auth,{**configuration,'knowledgeBaseIds':[base['id']]},definition)
    fake.steps=[('search_knowledge_bases',{'query':'SKU42 warranty'})]
    def disable(count):
        if count:
            with SessionLocal() as db: db.get(ManagedKnowledgeBase,base['id']).status=0; db.commit()
    fake.action=disable
    receipt=ok(start(values))
    assert receipt['phase']=='FAILED' and receipt['result'] is None and receipt['configurationMatch']=='UNAVAILABLE'


def test_nontext_or_outside_skill_resource_is_not_silently_a_success(trial_context):
    from test_skill_runtime import create_skill
    values=list(trial_context); client,auth,_,_,definition,configuration,_,fake=values
    skill,_=create_skill(client,auth)
    values[6]=save_draft(client,auth,{**configuration,'skillIds':[skill['id']]},definition)
    fake.steps=[('read_skill_file',{'code':'order-policy','path':'assets/data.bin'})]
    receipt=ok(start(values))
    assert receipt['phase']=='FAILED' and receipt['result'] is None


def test_quota_denial_is_durable_and_does_not_execute_or_charge_again(trial_context,monkeypatch):
    from types import SimpleNamespace
    values=trial_context; checks=[]; charges=[]
    monkeypatch.setattr(subject_quota,'check',lambda *_args:(checks.append(1) or SimpleNamespace(should_block=True)))
    monkeypatch.setattr(subject_quota,'record_request',lambda *_args:charges.append(1))
    identity=str(uuid4())
    receipt=ok(start(values,identity))
    assert receipt['phase']=='FAILED' and receipt['errorCode']=='TRIAL_QUOTA_EXCEEDED'
    assert ok(start(values,identity))['phase']=='FAILED'
    assert checks==[1] and not charges and not values[-1].calls


def test_revocation_in_final_save_gap_is_checked_in_the_result_transaction(trial_context,monkeypatch):
    from test_agent_knowledge import corpus
    from app.models import ManagedKnowledgeBase
    values=list(trial_context); client,auth,_,_,definition,configuration,_,fake=values
    base,_,_=corpus(client,auth)
    values[6]=save_draft(client,auth,{**configuration,'knowledgeBaseIds':[base['id']]},definition)
    fake.steps=[('search_knowledge_bases',{'query':'SKU42 warranty'})]
    original=runner.run_trial
    async def revoke(*args):
        result=await original(*args)
        with SessionLocal() as db: db.get(ManagedKnowledgeBase,base['id']).status=0; db.commit()
        return result
    monkeypatch.setattr(runner,'run_trial',revoke)
    receipt=ok(start(values))
    assert receipt['phase']=='FAILED' and receipt['result'] is None


def test_execution_timeout_has_a_durable_failure_and_is_not_replayed(trial_context,monkeypatch):
    import asyncio
    async def delayed(*_args): await asyncio.sleep(1)
    monkeypatch.setattr(trials,'TIMEOUT_MS',10)
    monkeypatch.setattr(runner,'run_trial',delayed)
    identity=str(uuid4()); receipt=ok(start(trial_context,identity))
    assert receipt['phase']=='FAILED' and receipt['errorCode']=='TRIAL_TIMEOUT'
    assert ok(start(trial_context,identity))['phase']=='FAILED' and not trial_context[-1].calls
