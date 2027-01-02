"""Isolated local backend for the browser integration test; never opens the user's database."""
import os
import asyncio
from contextlib import asynccontextmanager
import base64
import json
from pathlib import Path
import sys
import time

project = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(project))
port = int(os.environ['TEST_ADMIN_PORT'])
os.environ['DATABASE_URL'] = 'sqlite:///' + Path(os.environ['TEST_ADMIN_DB']).as_posix()
os.environ['MCP_ALLOW_PRIVATE_NETWORK'] = 'true'
os.environ['SYSTEM_TOOL_HTTP_ALLOWED_HOSTS'] = '127.0.0.1'
os.environ['JWT_SECRET'] = 'isolated-browser-test-secret-at-least-32-bytes'
os.environ['MODEL_CONFIG_ENCRYPTION_KEY'] = base64.urlsafe_b64encode(os.urandom(32)).decode()
os.environ['AGENT_WS_URL'] = f'ws://127.0.0.1:{port}/ws/agent'
os.environ['KNOWLEDGE_EMBEDDING_ENABLED']='true'
os.environ['KNOWLEDGE_EMBEDDING_BASE_URL']=f'http://127.0.0.1:{port}/__test/embedding'
os.environ['KNOWLEDGE_EMBEDDING_API_KEY']='synthetic-local-embedding-key'
os.environ['KNOWLEDGE_EMBEDDING_MODEL']='isolated-browser-embedding'
os.environ['KNOWLEDGE_EMBEDDING_DIMENSIONS']='3'
os.environ['KNOWLEDGE_EMBEDDING_ALLOW_PRIVATE_NETWORK']='true'

import uvicorn
from app import admin_captcha, admin_runtime, mcp_runtime
from mcp.server.fastmcp import FastMCP, Context
from mcp.types import ToolAnnotations
from fastapi import Request
from app.security import user_from_token
from app.config import settings
from app.runtime_config import resolve
from app.skill_runtime import prepare_files
from deepagents.backends.utils import file_data_to_string
from app.db import Base, SessionLocal, engine
from app.main import app
from app import system_tool_runtime
from app.models import SystemTool
from app.faq_recall import search_faq
from app.models import AdminAccount, AfterSalesRequest, ApprovalRequest, Complaint, CsatSurvey, InvoiceRequest, Message, ModelCallObservation, Order, PromptVersionRecord, RateLimitRule, SemanticCacheEntry, SensitiveWord, SensitiveWordHitLog, SubjectQuotaHit, SubjectQuotaLevel, Ticket, User
from app.agent import SYSTEM_PROMPT
from app import agent
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage,ToolMessage
from langchain_core.outputs import ChatGeneration,ChatResult
from app.prompt_versions import fingerprint
from app.security import passwords

# The deterministic challenge exists only inside this isolated test process.
original_randbelow = admin_captcha.secrets.randbelow
admin_captcha.secrets.randbelow = lambda n: 50 if n == 193 else 10 if n == 61 else original_randbelow(n)
Base.metadata.create_all(engine)
with SessionLocal() as db:
    db.add_all([SystemTool(id=i,tool_code=code,tool_name=name,enabled=True,created_at_ms=1,updated_at_ms=1)
                for i,code,name in [(1,'httpclient','HTTP请求工具'),(2,'devtoolbox','开发者工具箱')]])
    db.add(AdminAccount(id='ADM-test', username='test-admin', password_hash=passwords.hash('test-admin-password'),
                        nickname='测试坐席', role='ADMIN', enabled=True, session_epoch=0))
    db.add(User(id='U-test', username='test-customer', password_hash=passwords.hash('test-customer-password'),
                nickname='测试用户', phone='', session_epoch=0))
    db.add(Ticket(id='T-test', session_id='S-test', user_id='U-test', title='联调测试工单', category='CONSULT',
                  priority='NORMAL', status='WAITING_AGENT', created_at_ms=1700000000000, updated_at_ms=1700000000000))
    db.add(Order(id='20260615001', user_id='U-test', product_name='联调演示订单', amount='99.00',
                 status='SHIPPED', created_at_ms=1700000000000))
    db.add(Order(id='ORDER-PENDING', user_id='U-test', product_name='待发货演示订单', amount='19.00',
                 status='PENDING_SHIPMENT', created_at_ms=1700000000001))
    db.add(AfterSalesRequest(refund_no='RF-linked-test', order_id='20260615001', type='REFUND', status='PENDING',
                             reason='联调测试原因', created_at_ms=1700000000002, handled_at_ms=0))
    db.add(ApprovalRequest(id='AP-test', type='REFUND', session_id='S-test', order_id='20260615001', refund_no='RF-linked-test',
                           reason='联调测试原因', status='PENDING', created_at_ms=1700000000002,
                           decided_at_ms=0, execution_status='NOT_APPLICABLE', execution_attempts=0))
    db.add(AfterSalesRequest(refund_no='RT-test', order_id='20260615001', type='RETURN', status='PENDING',
                             reason='测试退货', created_at_ms=1700000000003, handled_at_ms=0))
    db.add(InvoiceRequest(order_id='20260615001', invoice_title='联调测试抬头', status='PENDING',
                          created_at_ms=1700000000004, handled_at_ms=0))
    current_ms = time.time_ns() // 1_000_000
    db.add(CsatSurvey(session_id='CSAT-rated', scope_id='default', score=5, comment='联调满意度意见',
                      invited_at_ms=current_ms - 2000, submitted_at_ms=current_ms - 1000))
    db.add(CsatSurvey(session_id='CSAT-unanswered', scope_id='default', score=None,
                      invited_at_ms=current_ms - 1000, submitted_at_ms=0))
    db.add(Message(message_id='MSG-test', session_id='S-test', ticket_id='T-test', sender_type='USER',
                   sender_id='U-test', content='我希望申请退款', created_at_ms=1700000000001))
    # 调用统计页默认只看最近 7 天，联调记录必须落在当前时间窗口内才可见；独立会话避免影响工单辅助的“用户最新诉求”。
    db.add(Ticket(id='T-call', session_id='S-call', user_id='U-test', title='调用统计联调工单', category='CONSULT',
                  priority='NORMAL', status='AI_SERVING', created_at_ms=current_ms - 900, updated_at_ms=current_ms - 300))
    db.add_all([
        Message(message_id='MSG-call-question', session_id='S-call', ticket_id='T-call', sender_type='USER',
                sender_id='U-test', content='联调调用统计问题', created_at_ms=current_ms - 800),
        Message(message_id='MSG-call-answer', session_id='S-call', ticket_id='T-call', sender_type='BOT',
                content='联调调用统计回答', created_at_ms=current_ms - 300),
        ModelCallObservation(id='OBS-e2e', session_id='S-call', message_id='MSG-call-question',
                             model_name='test-model', started_at_ms=current_ms - 750,
                             finished_at_ms=current_ms - 300, status='SUCCEEDED',
                             input_tokens=10, output_tokens=5, total_tokens=15),
        SemanticCacheEntry(scope_id='default', intent='consult', question='联调缓存问题',
                           answer='联调缓存答案', embedding='[1.0, 0.0]', model_name='test-embedding',
                           hit_count=2, created_at_ms=current_ms - 700, last_hit_at_ms=current_ms - 200,
                           expires_at_ms=current_ms + 86_400_000),
        PromptVersionRecord(fingerprint=fingerprint('你是旧版中文客服助手。'), content='你是旧版中文客服助手。',
                            length=len('你是旧版中文客服助手。'), captured_at_ms=current_ms - 5000),
        PromptVersionRecord(fingerprint=fingerprint(SYSTEM_PROMPT), content=SYSTEM_PROMPT,
                            length=len(SYSTEM_PROMPT), captured_at_ms=current_ms - 1000),
        SensitiveWord(word='测试词A', category='CUSTOM', action='BLOCK', enabled=True,
                      created_at_ms=current_ms - 900, updated_at_ms=current_ms - 900),
        SensitiveWord(word='竞品词B', category='COMPETITOR', action='MASK', enabled=True,
                      created_at_ms=current_ms - 800, updated_at_ms=current_ms - 800),
        SensitiveWordHitLog(direction='INBOUND', action='BLOCK', words_json='["测试词A"]',
                            words_text='测试词A', categories_json='["CUSTOM"]', hit_count=1,
                            agent_name=None, session_id='联调会话1', user_id='U-1001',
                            snippet='包含测试词A的消息', created_at_ms=current_ms - 300),
        SensitiveWordHitLog(direction='OUTBOUND', action='MASK', words_json='["竞品词B","测试词A"]',
                            words_text='竞品词B,测试词A', categories_json='["COMPETITOR","CUSTOM"]',
                            hit_count=2, agent_name='客服助手', session_id='联调会话1', user_id='U-1001',
                            snippet='模型输出片段', created_at_ms=current_ms - 200),
        RateLimitRule(rule_name='联调限流规则', path_prefix='/api/customer/user/orders', dimension='IP',
                      limit_count=30, algorithm='FIXED_WINDOW', window_seconds=60, priority=10,
                      enabled=False, created_at_ms=current_ms - 700, updated_at_ms=current_ms - 700),
        SubjectQuotaLevel(level_code='free', level_name='免费用户', subject_type='USER', window_seconds=1800,
                          token_limit=50000, request_limit=100, exceed_action='BLOCK', enabled=True,
                          remark='注册用户默认档', created_at_ms=current_ms - 900, updated_at_ms=current_ms - 900),
        SubjectQuotaLevel(level_code='vip', level_name='VIP用户', subject_type='USER', window_seconds=1800,
                          token_limit=200000, request_limit=300, exceed_action='BLOCK', enabled=True,
                          remark='付费用户', created_at_ms=current_ms - 800, updated_at_ms=current_ms - 800),
        SubjectQuotaLevel(level_code='admin-default', level_name='后台用户', subject_type='ADMIN_USER',
                          window_seconds=3600, token_limit=2000000, request_limit=200, exceed_action='BLOCK',
                          enabled=True, remark='后台登录用户默认档', created_at_ms=current_ms - 700,
                          updated_at_ms=current_ms - 700),
        SubjectQuotaHit(subject_type='USER', subject_id='U-test', level_code='free', limit_kind='REQUEST',
                        used=100, limit_value=100, window_seconds=1800, action='BLOCK',
                        resource='/api/customer/user/orders', created_at_ms=current_ms - 400),
        SubjectQuotaHit(subject_type='USER', subject_id='U-test', level_code='vip', limit_kind='TOKEN',
                        used=500, limit_value=500, window_seconds=1800, action='WARN',
                        resource='ws:chat', created_at_ms=current_ms - 100),
    ])
    db.commit()
    db.add(Complaint(id='CP-integration', user_id='U-test', session_id='S-test', message_id='MSG-test',
                     order_id='20260615001', content='联调投诉内容', status='PROCESSING', created_at_ms=current_ms))
    db.commit()

@app.get('/__test/faq-search')
def test_faq_search(q: str):
    return json.loads(search_faq.invoke({'query': q}))

@app.post('/__test/embedding/embeddings')
async def test_embeddings(request: Request):
    assert request.headers.get('authorization')=='Bearer synthetic-local-embedding-key'
    payload=await request.json()
    assert payload['model']=='isolated-browser-embedding' and payload['dimensions']==3
    return {'data':[{'index':i,'embedding':[1.,0.,0.]} for i,_ in enumerate(payload['input'])]}

# No real provider requests or paid traffic in the browser suite.
admin_runtime.probe = lambda *_args: True

class LocalFaqModel(BaseChatModel):
    @property
    def _llm_type(self): return 'isolated-admin-faq-model'
    def bind_tools(self,tools,**kwargs): return self
    def get_num_tokens(self,text): return len(text)//3+1
    def get_num_tokens_from_messages(self,messages,tools=None): return sum(self.get_num_tokens(str(message.content)) for message in messages)
    def _generate(self,messages,stop=None,run_manager=None,**kwargs):
        value=AIMessage(content='原生 FAQ 检索已完成 [1]。') if any(isinstance(message,ToolMessage) for message in messages) else AIMessage(
            content='',tool_calls=[{'name':'search_faq','args':{'query':'物流怎么查'},'id':'native-faq-call','type':'tool_call'}])
        return ChatResult(generations=[ChatGeneration(message=value)])

agent.ChatOpenAI=lambda **_kwargs:LocalFaqModel()
agent.check_destination=lambda *_args:None

from app import draft_trial_runner
class LocalDraftTrialModel(LocalFaqModel):
    def _generate(self,messages,stop=None,run_manager=None,**kwargs):
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content='草稿独立试用完成，正式配置未改变。'))])
draft_trial_runner.ChatOpenAI=lambda **_kwargs:LocalDraftTrialModel()
draft_trial_runner.prepare_model=lambda *_args:('isolated-trial','https://isolated.invalid/v1','synthetic-test-key')


@app.post('/__test/native-faq')
async def native_faq(request: Request):
    token=request.headers.get('authorization','').removeprefix('Bearer ').strip()
    with SessionLocal() as db:
        user_id=user_from_token(db,token).id
        db.add(Message(message_id='MSG-native-faq',session_id='S-call',ticket_id='T-call',sender_type='USER',sender_id=user_id,
            content='物流怎么查',created_at_ms=time.time_ns()//1_000_000)); db.commit()
    reply=await agent.answer(user_id,[{'role':'user','content':'物流怎么查'}],'S-call','MSG-native-faq',token)
    with SessionLocal() as db:
        reply.knowledge.validate(db,lock=True)
        db.add(Message(message_id='MSG-native-faq-answer',reply_to_message_id='MSG-native-faq',session_id='S-call',ticket_id='T-call',
            sender_type='BOT',content=str(reply),answer_evidence_json=reply.evidence_json,created_at_ms=time.time_ns()//1_000_000)); db.commit()
    return {'messageId':'MSG-native-faq-answer'}

@app.get('/__test/runtime')
def test_runtime():
    selected = resolve(settings, SYSTEM_PROMPT)
    return {'model': selected.model, 'prompt': selected.system_prompt, 'temperature': selected.temperature,
            'maxTokens': selected.max_tokens, 'recursionLimit': selected.recursion_limit, 'mcpCount': len(selected.mcp_bindings), 'skillBindings': list(selected.skill_bindings),
            'systemToolBindings':list(selected.system_tool_bindings), 'knowledgeBindings':list(selected.knowledge_bindings)}

@app.post('/__test/knowledge-search')
async def test_knowledge_search(request: Request):
    from app.knowledge_runtime import KnowledgeContext
    token=request.headers.get('authorization','').removeprefix('Bearer ').strip()
    with SessionLocal() as db:
        user_id=user_from_token(db,token).id
    runtime=resolve(settings,SYSTEM_PROMPT)
    context=KnowledgeContext(runtime,user_id,'S-call','MSG-call-question',token)
    return {'hits':await asyncio.to_thread(context.search,(await request.json())['query'])}

mcp_server = FastMCP('isolated-customer-tools', stateless_http=True, json_response=True, streamable_http_path='/')

@mcp_server.tool(annotations=ToolAnnotations(readOnlyHint=True))
def lookup_customer_order(orderId: str, userId: str, ctx: Context) -> dict:
    headers = ctx.request_context.request.headers
    if headers.get('authorization') != 'Bearer synthetic-browser-mcp-key' or headers.get('x-customer-id') != userId:
        raise ValueError('trusted caller required')
    with SessionLocal() as db:
        order = db.get(Order, orderId)
        if not order or order.user_id != userId:
            raise ValueError('owned order required')
        return {'orderId': order.id, 'ownerId': userId, 'status': order.status}

mcp_app = mcp_server.streamable_http_app()
app.mount('/__test/mcp', mcp_app)
original_lifespan = app.router.lifespan_context

@asynccontextmanager
async def test_lifespan(application):
    async with original_lifespan(application):
        async with mcp_server.session_manager.run():
            yield

app.router.lifespan_context = test_lifespan

@app.get('/__test/skill-files')
def test_skill_files():
    runtime = resolve(settings, SYSTEM_PROMPT)
    return {path: file_data_to_string(value) for path, value in prepare_files(runtime.skill_bindings).items()
            if value['encoding'] == 'utf-8'}

@app.post('/__test/mcp-execute')
async def test_mcp_execute(request: Request):
    token = request.headers.get('authorization', '').removeprefix('Bearer ').strip()
    with SessionLocal() as db:
        user = user_from_token(db, token)
        user_id = user.id
    body = await request.json()
    runtime = resolve(settings, SYSTEM_PROMPT)
    tools = mcp_runtime.build_tools(runtime.mcp_bindings, user_id, 'S-test', token)
    return {'content': await tools[0].ainvoke({'orderId': body['orderId']})}

@app.get('/__test/http-echo')
def test_http_echo(request: Request):
    assert 'authorization' not in request.headers
    return {'message':'isolated-http-success'}

@app.post('/__test/system-tool-execute')
async def test_system_tool_execute(request: Request):
    token=request.headers.get('authorization','').removeprefix('Bearer ').strip()
    with SessionLocal() as db:
        user_id=user_from_token(db,token).id
    body=await request.json()
    runtime=resolve(settings,SYSTEM_PROMPT)
    tools={tool.name:tool for tool in system_tool_runtime.build_tools(runtime,user_id,'S-call','MSG-call-question',token)}
    if body['operation'] not in tools:
        return {'error':'工具未开放'}
    return {'content':await tools[body['operation']].ainvoke(body['arguments'])}

@app.post('/__test/shutdown')
def stop_test_server():
    server.should_exit=True
    return {'stopping':True}

server=uvicorn.Server(uvicorn.Config(app,host='127.0.0.1',port=port,log_level='warning',timeout_graceful_shutdown=3))
server.run()
