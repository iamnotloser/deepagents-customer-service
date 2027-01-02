"""Exercise draft trial receipts in a newly created, disposable cw_test_* schema only."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
from unittest.mock import patch
from uuid import uuid4

from cryptography.fernet import Fernet
from dotenv import dotenv_values
from sqlalchemy import create_engine,text,select
from sqlalchemy.engine import URL

project=Path(__file__).resolve().parents[1]
values=dotenv_values(project/'.mysql.env')
name='cw_test_'+uuid4().hex
assert re.fullmatch(r'cw_test_[0-9a-f]{32}',name)
root_url=URL.create('mysql+pymysql',username='root',password=values['MYSQL_ROOT_PASSWORD'],host='127.0.0.1',port=13307)
root=create_engine(root_url); created=False; application_engine=None
try:
    with root.begin() as db: db.execute(text(f'CREATE DATABASE `{name}` CHARACTER SET utf8mb4'))
    created=True
    os.environ.update(DATABASE_URL=root_url.set(database=name,query={'charset':'utf8mb4'}).render_as_string(hide_password=False),
        MODEL_CONFIG_ENCRYPTION_KEY=Fernet.generate_key().decode(),JWT_SECRET='isolated-draft-trial-secret-at-least-32-bytes')
    def migrate(*args,success=True):
        outcome=subprocess.run([sys.executable,'-m','alembic',*args],cwd=project,env=os.environ,capture_output=True)
        assert (outcome.returncode==0)==success,'Isolated draft trial migration failed'
    migrate('upgrade','head')
    from fastapi.testclient import TestClient
    from langchain_core.language_models.chat_models import BaseChatModel
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration,ChatResult
    from app import draft_trial_runner as runner,draft_trials
    from app.db import SessionLocal,engine as application_engine
    from app.main import app
    from app.models import AdminAccount,AgentDraftTrial,Message,AgentDraft
    from app.admin_security import issue_admin_token
    from app.security import passwords
    with SessionLocal() as db:
        hashed=passwords.hash('synthetic-test-password')
        for identity in ('trial-admin','other-admin'):
            db.add(AdminAccount(id=identity,username=identity,nickname=identity,password_hash=hashed,role='ADMIN',enabled=True,session_epoch=0))
        db.commit()
        headers={'Authorization':issue_admin_token(db.get(AdminAccount,'trial-admin'))}
        other={'Authorization':issue_admin_token(db.get(AdminAccount,'other-admin'))}
    entered,released=threading.Event(),threading.Event()
    calls=[]
    class FakeModel(BaseChatModel):
        @property
        def _llm_type(self): return 'isolated-mysql-trial'
        def bind_tools(self,tools,**kwargs): return self
        def _generate(self,messages,stop=None,run_manager=None,**kwargs):
            calls.append(1); entered.set(); assert released.wait(20),'Test execution release missing'
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content='试'*70000))])
    def ok(response):
        assert response.status_code==200,'Isolated trial API failed with status '+str(response.status_code)
        return response.json()['data']
    with TestClient(app) as client,patch.object(runner,'ChatOpenAI',lambda **_kwargs:FakeModel()),patch('app.model_endpoints.check_destination',lambda *_args:None):
        model=ok(client.post('/api/aiconfig/model',headers=headers,json={'modelName':'trial','deploymentCode':'trial-model',
            'model':'isolated','baseUrl':'https://isolated.invalid/v1','apiKey':'synthetic-mysql-trial-key','status':1}))
        draft_id=str(uuid4()); trial_id=str(uuid4())
        config={'agentName':'草稿','agentCode':'trial','modelId':model['id'],'systemPrompt':'测试指令','status':0}
        ok(client.put('/api/aiconfig/agent-drafts/'+draft_id,headers=headers,json={
            'expectedVersion':0,'configuration':config}))
        path='/api/aiconfig/agent-drafts/'+draft_id+'/trials'
        assert ok(client.get(path+'/preview',headers=headers))['draftVersion']==1
        data={'expectedDraftVersion':1,'input':'客户咨询'}
        with ThreadPoolExecutor(max_workers=1) as executor:
            pending=executor.submit(client.put,path+'/'+trial_id,headers=headers,json=data)
            try:
                assert entered.wait(20),'Native model was not invoked'
                assert ok(client.put(path+'/'+trial_id,headers=headers,json=data))['phase']=='RUNNING'
                assert ok(client.get(path+'/'+trial_id,headers=headers))['phase']=='RUNNING'
            finally: released.set()
            receipt=ok(pending.result(timeout=25))
        assert receipt['phase']=='SUCCEEDED' and receipt['result']['answerTruncated']
        assert len(receipt['result']['answer'])==64000 and receipt['result']['reportedTokens'] is None
        assert ok(client.put(path+'/'+trial_id,headers=headers,json=data))['phase']=='SUCCEEDED' and len(calls)==1
        assert client.put(path+'/'+trial_id,headers=headers,json={**data,'input':'different'}).status_code==409
        assert client.get(path+'/'+trial_id,headers=other).status_code==404
        with SessionLocal() as db:
            row=db.get(AgentDraftTrial,('trial-admin',draft_id,trial_id))
            assert len(row.result_json.encode('utf-8'))>65535,'LONGTEXT roundtrip not exercised'
            assert 'synthetic-mysql-trial-key' not in row.snapshot_json
            assert db.query(Message).count()==0
        application_engine.dispose()
        migrate('downgrade','i7e1a5d9f264',success=False)
        with root.begin() as db:
            assert db.execute(text(f'SELECT COUNT(*) FROM `{name}`.agent_draft_trials')).scalar()==1
            db.execute(text(f'DELETE FROM `{name}`.agent_draft_trials'))
        migrate('downgrade','i7e1a5d9f264'); migrate('upgrade','head')
        with SessionLocal() as db:
            assert db.get(AgentDraft,draft_id).title=='草稿'
            assert db.query(AgentDraftTrial).count()==0
    print('MySQL PASS: native draft trial, concurrent duplicate recovery, exact owner isolation, >64KB Unicode result, missing usage, and guarded receipt migration.',flush=True)
except Exception as error:
    print('MySQL draft trial check failed: '+type(error).__name__+(': '+str(error) if isinstance(error,AssertionError) else '; details withheld'),flush=True)
    raise SystemExit(1)
finally:
    if application_engine is not None: application_engine.dispose()
    if created:
        with root.begin() as db: db.execute(text(f'DROP DATABASE `{name}`'))
    root.dispose()
