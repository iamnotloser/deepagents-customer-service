import asyncio
from dataclasses import replace
import json

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field
from sqlalchemy import select

from test_customer_flow import client, signup, ORIGINAL_AGENT_ANSWER
from test_runtime_config import management, create_agent, create_model
from test_mcp_drafts import save_draft
from test_system_http import local_http
from app import agent, runtime_config, system_tool_runtime as runtime_tools
from app.db import SessionLocal
from app.models import Message, SystemTool, SystemToolCall, Ticket, User


@pytest.fixture
def configured_tools(management):
    client, auth, operator, env = management
    with SessionLocal() as db:
        db.add_all([SystemTool(id=i,tool_code=code,tool_name=name,enabled=True,created_at_ms=1,updated_at_ms=1)
            for i,code,name in [(1,'httpclient','HTTP请求工具'),(2,'devtoolbox','开发者工具箱')]])
        db.commit()
    model = create_model(client,auth)
    definition, data = create_agent(client,auth,model['id'],systemToolIds=[2])
    assert client.post(f"/api/aiconfig/agent/{definition['id']}/default?revision=1",headers=auth).status_code==200
    customer = signup(client,'system-tools-customer')
    session = client.post('/api/customer/user/sessions',headers={'Authorization':'Bearer '+customer['token']}).json()['sessionId']
    with SessionLocal() as db:
        ticket = db.scalar(select(Ticket).where(Ticket.session_id==session))
        db.add(Message(message_id='system-tool-question',session_id=session,ticket_id=ticket.id,sender_type='USER',
            sender_id=customer['userId'],content='请处理这段测试文本',created_at_ms=1))
        db.commit()
    return client,auth,operator,env,definition,data,customer,session


def tools_for(context):
    _,_,_,env,_,_,customer,session = context
    runtime = runtime_config.resolve(env,'base')
    return {tool.name:tool for tool in runtime_tools.build_tools(runtime,customer['userId'],session,'system-tool-question',customer['token'])}


def invoke(tool,arguments):
    return json.loads(asyncio.run(tool.ainvoke(arguments)))


def test_system_tool_bindings_publication_permissions_and_validation(configured_tools):
    client,auth,operator,env,definition,data,_,_ = configured_tools
    assert client.get('/api/aiconfig/system-tool-options').status_code==401
    assert client.get('/api/aiconfig/system-tool-options',headers=operator).status_code==403
    options = client.get('/api/aiconfig/system-tool-options',headers=auth).json()['data']
    assert [row['operationCount'] for row in options]==[5,24]
    assert definition['systemToolIds']==[2] and definition['systemToolBindings'][0]['toolCode']=='devtoolbox'
    for invalid in ([2,2],[0],[999]):
        response = client.post('/api/aiconfig/agent',headers=auth,json={**data,'agentCode':'invalid','systemToolIds':invalid})
        assert response.status_code==400
    draft = save_draft(client,auth,{**data,'systemToolIds':[1,2]},definition)
    assert len(runtime_config.resolve(env,'base').system_tool_bindings)==1
    receipt = client.post('/api/aiconfig/agent-drafts/'+draft['id']+'/publish',headers=auth,json={'expectedVersion':1})
    assert receipt.status_code==200
    assert receipt.json()['data']['configuration']['systemToolIds']==[1,2]
    assert len(runtime_config.resolve(env,'base').system_tool_bindings)==2
    assert client.post('/api/aiconfig/agent-drafts/'+draft['id']+'/publish',headers=auth,json={'expectedVersion':1}).json()['data']==receipt.json()['data']
    assert client.put('/api/system-tool/2',headers=auth,json={'toolName':'tool','enabled':3}).status_code==400


def test_live_disable_reenable_revocation_handoff_and_stale_message(configured_tools):
    context = configured_tools
    client,auth,_,_,_,_,customer,session = context
    tools = tools_for(context)
    assert len(tools)==24
    assert invoke(tools['base64_encode'],{'text':'中文'})=={'result':'5Lit5paH'}
    update = {'toolName':'开发者工具箱','enabled':0}
    assert client.put('/api/system-tool/2',headers=auth,json=update).status_code==200
    assert tools_for(context)=={}
    assert 'error' in invoke(tools['base64_encode'],{'text':'blocked'})
    update['enabled']=1
    assert client.put('/api/system-tool/2',headers=auth,json=update).status_code==200
    assert invoke(tools['base64_encode'],{'text':'ok'})=={'result':'b2s='}
    with SessionLocal() as db:
        ticket = db.scalar(select(Ticket).where(Ticket.session_id==session))
        ticket.status='WAITING'
        db.commit()
    assert 'error' in invoke(tools['base64_encode'],{'text':'after handoff'})
    with SessionLocal() as db:
        ticket = db.scalar(select(Ticket).where(Ticket.session_id==session)); ticket.status='AI_SERVING'
        db.add(Message(message_id='newer-question',session_id=session,ticket_id=ticket.id,sender_type='USER',
            sender_id=customer['userId'],content='更新问题',created_at_ms=2)); db.commit()
    assert 'error' in invoke(tools['base64_encode'],{'text':'stale message'})
    runtime = runtime_config.resolve(context[3],'base')
    latest = {t.name:t for t in runtime_tools.build_tools(runtime,customer['userId'],session,'newer-question',customer['token'])}
    with SessionLocal() as db:
        db.get(User,customer['userId']).session_epoch+=1; db.commit()
    assert 'error' in invoke(latest['base64_encode'],{'text':'revoked'})


def test_system_tools_validate_bound_identity_budget_and_audit_without_input(configured_tools):
    context = configured_tools
    client,auth,operator,env,definition,data,customer,session = context
    runtime = runtime_config.resolve(env,'base')
    assert runtime_tools.build_tools(runtime,customer['userId'],session,'system-tool-question','')==[]
    fake = {t.name:t for t in runtime_tools.build_tools(runtime,'another-customer',session,'system-tool-question',customer['token'])}
    assert 'error' in invoke(fake['base64_encode'],{'text':'fake-owner'})
    tools = tools_for(context)
    assert 'error' in invoke(tools['base64_encode'],{'text':'secret-input','user_id':'another-customer'})
    assert 'error' in invoke(tools['base64_encode'],{'text':'x'*65537})
    for _ in range(10):
        invoke(tools['base64_encode'],{'text':'private-customer-input'})
    assert 'error' in invoke(tools['base64_encode'],{'text':'over budget'})
    calls = client.get('/api/aiconfig/system-tool/2/calls?pageSize=100',headers=auth)
    assert calls.status_code==200 and calls.json()['data']['total']==14
    assert client.get('/api/aiconfig/system-tool/2/calls',headers=operator).status_code==403
    assert client.get('/api/aiconfig/system-tool/2/calls').status_code==401
    for secret in ('private-customer-input','secret-input',customer['token']):
        assert secret not in calls.text
    assert calls.json()['data']['list'][0]['status']=='BLOCKED'
    assert all(row['messageId']=='system-tool-question' for row in calls.json()['data']['list'])
    # A formal config change invalidates already-created tool closures, even if model chooses one later.
    assert client.put(f"/api/aiconfig/agent/{definition['id']}",headers=auth,json={**data,'revision':1,'systemToolIds':[]}).status_code==200
    assert 'error' in invoke(tools_for(context).get('base64_encode',tools['base64_encode']),{'text':'removed binding'})


def test_remote_write_duplicate_and_late_revocation_are_uncertain(configured_tools,monkeypatch):
    context = configured_tools
    client,auth,_,env,definition,data,customer,_ = context
    assert client.put(f"/api/aiconfig/agent/{definition['id']}",headers=auth,json={**data,'revision':1,'systemToolIds':[1]}).status_code==200
    attempts=[]
    def remote(**values):
        attempts.append(values)
        return {'error':'请求结果待核实'}
    monkeypatch.setattr(runtime_tools.REGISTRIES['httpclient']['http_post'],'func',remote)
    tools=tools_for(context)
    arguments={'url':'https://example.test/action','body':'private-body'}
    assert 'error' in invoke(tools['http_post'],arguments)
    assert 'error' in invoke(tools['http_post'],arguments)
    assert len(attempts)==1
    def revoke(**values):
        with SessionLocal() as db:
            db.get(User,customer['userId']).session_epoch+=1; db.commit()
        return {'statusCode':200,'body':'late result must be discarded'}
    monkeypatch.setattr(runtime_tools.REGISTRIES['httpclient']['http_post'],'func',revoke)
    result=invoke(tools['http_post'],{**arguments,'body':'different-request'})
    assert '待核实' in result['error'] and 'late result' not in str(result)
    with SessionLocal() as db:
        statuses=list(db.scalars(select(SystemToolCall.status).order_by(SystemToolCall.started_at_ms,SystemToolCall.id)))
        assert statuses.count('UNCERTAIN')==2 and statuses.count('BLOCKED')==1


class DeveloperModel(BaseChatModel):
    step: int=0
    http_url: str=''
    seen: list=Field(default_factory=list,exclude=True)
    @property
    def _llm_type(self): return 'isolated-developer-tools'
    def bind_tools(self,tools,**kwargs): return self
    def get_num_tokens(self,text): return len(text)//3+1
    def get_num_tokens_from_messages(self,messages,tools=None): return sum(self.get_num_tokens(str(m.content)) for m in messages)
    def _generate(self,messages,stop=None,run_manager=None,**kwargs):
        self.seen.append(messages)
        if self.step==0:
            message=AIMessage(content='',tool_calls=[{'name':'json_format','args':{'json':'{"key":1}'},'id':'native-json','type':'tool_call'}])
        elif self.step==1:
            message=AIMessage(content='',tool_calls=[{'name':'base64_encode','args':{'text':'中文'},'id':'native-base64','type':'tool_call'}])
        elif self.step==2 and self.http_url:
            message=AIMessage(content='',tool_calls=[{'name':'http_get','args':{'url':self.http_url},'id':'native-http','type':'tool_call'}])
        else:
            message=AIMessage(content='已完成本地计算')
        self.step+=1
        return ChatResult(generations=[ChatGeneration(message=message)])


def test_real_deep_agent_executes_bound_local_tools(configured_tools,local_http,monkeypatch):
    client,auth,_,_,definition,data,customer,session=configured_tools
    assert client.put(f"/api/aiconfig/agent/{definition['id']}",headers=auth,json={**data,'revision':1,'systemToolIds':[1,2]}).status_code==200
    origin,requests=local_http
    model=DeveloperModel(http_url=origin+'/native')
    monkeypatch.setattr(agent,'ChatOpenAI',lambda **_kwargs:model)
    monkeypatch.setattr(agent,'check_destination',lambda _url:None)
    result=asyncio.run(ORIGINAL_AGENT_ANSWER(customer['userId'],[{'role':'user','content':'请格式化测试数据并编码中文'}],session,'system-tool-question',customer['token']))
    assert result=='已完成本地计算' and model.step==4
    output=[message.content for message in model.seen[-1] if message.type=='tool']
    assert any('5Lit5paH' in str(value) for value in output)
    assert any('key' in str(value) for value in output)
    assert requests[0][0:2]==('GET','/native')
    assert any('statusCode' in str(value) for value in output)
    with SessionLocal() as db:
        assert list(db.scalars(select(SystemToolCall.status)))==['SUCCEEDED','SUCCEEDED','SUCCEEDED']
