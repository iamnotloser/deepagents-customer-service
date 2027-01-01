"""Run local MySQL integration in a random, disposable schema (never the application schema).

python -m scripts.check_mysql_system_tool_bindings
Requires the project's Docker MySQL at 127.0.0.1:13307 and .mysql.env.
"""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import traceback
from tempfile import TemporaryDirectory
from uuid import uuid4

from cryptography.fernet import Fernet
from dotenv import dotenv_values
from sqlalchemy import create_engine,text
from sqlalchemy.engine import URL

project=Path(__file__).resolve().parents[1]
values=dotenv_values(project/'.mysql.env')
root_url=URL.create('mysql+pymysql',username='root',password=values['MYSQL_ROOT_PASSWORD'],host='127.0.0.1',port=13307)
name='cw_test_'+uuid4().hex
assert re.fullmatch(r'cw_test_[0-9a-f]{32}',name)
root=create_engine(root_url)
application_engine=None
created=False
temporary=TemporaryDirectory(prefix='system-tool-mysql-')
try:
    with root.begin() as conn:
        conn.execute(text(f'CREATE DATABASE `{name}` CHARACTER SET utf8mb4'))
    created=True
    os.environ.update(DATABASE_URL=root_url.set(database=name,query={'charset':'utf8mb4'}).render_as_string(hide_password=False),
        JWT_SECRET='isolated-system-tools-secret-at-least-32-chars',MODEL_CONFIG_ENCRYPTION_KEY=Fernet.generate_key().decode(),
        SKILL_STORAGE_DIR=temporary.name)
    def migrate(*args):
        outcome=subprocess.run([sys.executable,'-m','alembic',*args],cwd=project,env=os.environ,capture_output=True,text=True)
        assert outcome.returncode==0,'isolated migration failed'
    migrate('upgrade','head')
    sys.path.insert(0,str(project))
    from app.db import SessionLocal,engine as application_engine
    from app.main import app
    from app.config import settings
    from app.models import AdminAccount,Message,Ticket,User
    from app.admin_security import issue_admin_token
    from app.security import passwords,issue_token
    from app.runtime_config import resolve
    from app.system_tool_runtime import build_tools
    from fastapi.testclient import TestClient
    with SessionLocal() as db:
        hashed=passwords.hash('synthetic-mysql-test-password')
        accounts=[AdminAccount(id='manager-'+str(i),username='manager-'+str(i),nickname='test',role='ADMIN',
            enabled=True,session_epoch=0,password_hash=hashed) for i in range(2)]
        db.add_all(accounts)
        user=User(id='mysql-tool-customer',username='mysql-tool-customer',password_hash=hashed,nickname='test',phone='',session_epoch=0)
        db.add(user)
        db.flush()  # Persist the parent before the FK-linked ticket; no ORM relationship is declared.
        db.add(Ticket(id='mysql-tool-ticket',session_id='mysql-tool-session',user_id=user.id,status='AI_SERVING',created_at_ms=1,updated_at_ms=1))
        db.flush()
        db.add(Message(message_id='mysql-tool-message',session_id='mysql-tool-session',ticket_id='mysql-tool-ticket',
            sender_id=user.id,sender_type='USER',content='local calculation test',created_at_ms=1))
        db.commit()
        headers,other=[{'Authorization':issue_admin_token(account)} for account in accounts]
        token=issue_token(user)[0]
    with TestClient(app) as client:
        def ok(response):
            assert response.status_code==200,'API failed with status '+str(response.status_code)
            return response.json()['data']
        model=ok(client.post('/api/aiconfig/model',headers=headers,json={'modelName':'isolated','deploymentCode':'isolated',
            'model':'isolated','baseUrl':'https://api.example.test/v1','apiKey':'synthetic-system-tool-key','status':1}))
        ok(client.post('/api/aiconfig/skill',headers=headers,json={'skillName':'kept skill','skillCode':'kept-skill',
            'content':'kept content','status':1,'storageTargets':['local']}))
        skill=ok(client.get('/api/aiconfig/skill',headers=headers))['list'][0]
        data={'agentName':'system-tool-agent','agentCode':'system-tool-agent','modelId':model['id'],'status':1,'skillIds':[skill['id']],'systemToolIds':[2]}
        definition=ok(client.post('/api/aiconfig/agent',headers=headers,json=data))
        identity=definition['id']
        ok(client.post(f'/api/aiconfig/agent/{identity}/default?revision=1',headers=headers))
        drafts=[]
        for index,actor in enumerate((headers,other)):
            draft=str(uuid4())
            ok(client.put('/api/aiconfig/agent-drafts/'+draft,headers=actor,json={'expectedVersion':0,
                'agentId':identity,'baseRevision':1,'configuration':{**data,'systemPrompt':'actor-'+str(index),'systemToolIds':[1,2]}}))
            drafts.append((draft,actor))
        def publish(item):
            response=client.post('/api/aiconfig/agent-drafts/'+item[0]+'/publish',headers=item[1],json={'expectedVersion':1})
            return response.status_code,response.json().get('data')
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes=list(pool.map(publish,drafts))
        assert sorted(status for status,_ in outcomes)==[200,409],'cross-admin publication conflict'
        winner=next(i for i,value in enumerate(outcomes) if value[0]==200)
        assert publish(drafts[winner])==outcomes[winner],'receipt changed after retry'
        runtime=resolve(settings,'test')
        assert runtime.agent_revision==2 and len(runtime.system_tool_bindings)==2
        tools={tool.name:tool for tool in build_tools(runtime,user.id,'mysql-tool-session','mysql-tool-message',token)}
        assert len(tools)==29
        encoded=asyncio.run(tools['base64_encode'].ainvoke({'text':'private-mysql-input'}))
        assert 'error' not in json.loads(encoded)
        ok(client.put('/api/system-tool/2',headers=other,json={'toolName':'local tools','enabled':0}))
        assert 'error' in json.loads(asyncio.run(tools['base64_encode'].ainvoke({'text':'must-not-execute'})))
        blocked=asyncio.run(tools['http_post'].ainvoke({'url':'http://169.254.169.254/metadata','body':'private-body'}))
        assert 'error' in json.loads(blocked)
        calls=ok(client.get('/api/aiconfig/system-tool/2/calls',headers=headers))
        assert calls['total']==2
        assert 'private-mysql-input' not in str(calls) and token not in str(calls)
        before=ok(client.get(f'/api/aiconfig/agent/{identity}',headers=headers))
        assert before['systemToolIds']==[1,2] and before['skillVersionIds']==[skill['currentVersionId']]
    application_engine.dispose()
    migrate('downgrade','d9f5b2c8a640')
    with root.connect() as conn:
        assert conn.execute(text(f'SELECT COUNT(*) FROM `{name}`.agent_skill_bindings')).scalar()==1,'Skill FK link lost'
        assert conn.execute(text(f'SELECT revision FROM `{name}`.agent_definitions WHERE id=:id'),{'id':identity}).scalar()==2
    migrate('upgrade','head')
    with TestClient(app) as client:
        after=ok(client.get(f'/api/aiconfig/agent/{identity}',headers=headers))
        assert after['systemToolIds']==[] and after['skillVersionIds']==before['skillVersionIds']
    print('MySQL PASS: 29 operations, cross-admin publication conflict/retry, live disable, identity-bound execution, network rejection, private audit and migration preserving Skill links.',flush=True)
except Exception as error:
    print('MySQL system tool check failed: '+type(error).__name__+(': '+str(error) if isinstance(error,AssertionError) else '; details withheld'),flush=True)
    frames=[frame for frame in traceback.extract_tb(error.__traceback__) if Path(frame.filename).name==Path(__file__).name]
    if frames: print('Check location: line '+str(frames[-1].lineno),flush=True)
    original=getattr(error,'orig',None)
    if original and original.args and isinstance(original.args[0],int): print('Database error code: '+str(original.args[0]),flush=True)
    raise SystemExit(1)
finally:
    if application_engine is not None: application_engine.dispose()
    if created:
        with root.begin() as conn:
            conn.execute(text(f'DROP DATABASE `{name}`'))
    root.dispose()
    temporary.cleanup()
