"""Disposable user UI backend: actual WebSocket/knowledge pipeline, deterministic local model."""
import os
import base64
from pathlib import Path
import sys
from uuid import uuid4

project=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(project))
temporary=Path(os.environ['TEST_CUSTOMER_DIRECTORY'])
port=int(os.environ['TEST_CUSTOMER_PORT'])
os.environ.update(DATABASE_URL='sqlite:///'+(temporary/'test.db').as_posix(),
    JWT_SECRET='isolated-customer-browser-secret-at-least-32-bytes',MODEL_API_KEY='synthetic-browser-model-key',
    MODEL_CONFIG_ENCRYPTION_KEY=base64.urlsafe_b64encode(os.urandom(32)).decode(),
    KNOWLEDGE_EMBEDDING_ENABLED='false',MODEL_ALLOW_PRIVATE_NETWORK='false',SUBJECT_QUOTA_ENABLED='false',ADMIN_SUBJECT_QUOTA_ENABLED='false')
for key,name in [('SKILL_STORAGE_DIR','skills'),('ATTACHMENT_DIR','attachments'),('AVATAR_DIR','avatars'),('LOGIN_IMAGE_DIR','login-images')]:
    os.environ[key]=str(temporary/name)

import uvicorn
from fastapi.testclient import TestClient
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration,ChatResult
from app import agent,managed_knowledge
from app.admin_security import issue_admin_token
from app.db import Base,SessionLocal,engine
from app.main import app
from app.models import AdminAccount
from app.security import passwords


class LocalModel(BaseChatModel):
    @property
    def _llm_type(self): return 'isolated-customer-model'
    def bind_tools(self,tools,**kwargs): return self
    def get_num_tokens(self,text): return len(text)//3+1
    def get_num_tokens_from_messages(self,messages,tools=None): return sum(self.get_num_tokens(str(m.content)) for m in messages)
    def _generate(self,messages,stop=None,run_manager=None,**kwargs):
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content='可按保修政策申请维修，参考 [1]。'))])


agent.ChatOpenAI=lambda **_kwargs:LocalModel()
agent.check_destination=lambda *_args,**_kwargs:None
Base.metadata.create_all(engine)
with SessionLocal() as db:
    account=AdminAccount(id='browser-source-admin',username='browser-source-admin',nickname='test',role='ADMIN',
        enabled=True,session_epoch=0,password_hash=passwords.hash('synthetic-admin-password'))
    db.add(account); db.commit(); headers={'Authorization':issue_admin_token(account)}
with TestClient(app) as client:
    def ok(response):
        assert response.status_code==200,'fixture setup failed'
        return response.json()['data']
    assert client.post('/api/customer/auth/register',json={'username':'browser-source-user','password':'synthetic-user-password'}).status_code==200
    customer=client.post('/api/customer/auth/login',json={'username':'browser-source-user','password':'synthetic-user-password'}).json()
    session=client.post('/api/customer/user/sessions',headers={'Authorization':'Bearer '+customer['token']}).json()
    base=ok(client.post('/api/ops/managed-knowledge/bases',headers=headers,json={'requestId':str(uuid4()),'name':'浏览器售后资料库'}))
    source=ok(client.post(f"/api/ops/managed-knowledge/bases/{base['id']}/sources",headers=headers,
        json={'requestId':str(uuid4()),'sourceCode':'policy','sourceName':'保修资料源'}))
    ok(client.post(f"/api/ops/managed-knowledge/bases/{base['id']}/sources/{source['id']}/sync",headers=headers,json={
        'requestId':'initial','checkpoint':'c1','documents':[{'operation':'UPSERT','externalId':'policy','title':'保修说明',
            'content':'保修政策：一年内可申请维修。浏览器资料初版。','sourceVersion':'web-v1'}]}))
    model=ok(client.post('/api/aiconfig/model',headers=headers,json={'modelName':'isolated','deploymentCode':'isolated','model':'isolated',
        'baseUrl':'https://api.example.test/v1','apiKey':'synthetic-model-key','status':1}))
    definition=ok(client.post('/api/aiconfig/agent',headers=headers,json={'agentName':'isolated','agentCode':'isolated',
        'modelId':model['id'],'status':1,'knowledgeBaseIds':[base['id']]}))
    ok(client.post(f"/api/aiconfig/agent/{definition['id']}/default?revision=1",headers=headers))


@app.get('/__test/session')
def test_session(): return session


@app.post('/__test/revoke')
def revoke():
    with SessionLocal() as db:
        return managed_knowledge.sync(base['id'],source['id'],managed_knowledge.Sync.model_validate({
            'requestId':'revoke','expectedCheckpoint':'c1','checkpoint':'c2','documents':[{'operation':'UPSERT','externalId':'policy',
                'title':'private title','content':'保修政策 private replacement','acl':{'mode':'RESTRICTED','allowedSubjectTypes':['ADMIN_USER']}}]}),
            db.get(AdminAccount,'browser-source-admin'),db)


@app.post('/__test/shutdown')
def shutdown():
    server.should_exit=True
    return {'stopping':True}


server=uvicorn.Server(uvicorn.Config(app,host='127.0.0.1',port=port,log_level='warning',timeout_graceful_shutdown=3))
server.run()
engine.dispose()
