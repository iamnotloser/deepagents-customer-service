"""Verify agent knowledge binding in a disposable cw_test_* MySQL schema.

Run: python -m scripts.check_mysql_agent_knowledge
The application's schema is never migrated, reset or used for test data.
"""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import traceback
from uuid import uuid4

from cryptography.fernet import Fernet
from dotenv import dotenv_values
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import IntegrityError

project = Path(__file__).resolve().parents[1]
values = dotenv_values(project / '.mysql.env')
root_url = URL.create('mysql+pymysql', username='root', password=values['MYSQL_ROOT_PASSWORD'], host='127.0.0.1', port=13307)
name = 'cw_test_' + uuid4().hex
assert re.fullmatch(r'cw_test_[0-9a-f]{32}', name)
root = create_engine(root_url)
application_engine = None
created = False
temporary = TemporaryDirectory(prefix='agent-knowledge-mysql-')
try:
    with root.begin() as conn:
        conn.execute(text(f'CREATE DATABASE `{name}` CHARACTER SET utf8mb4'))
    created = True
    os.environ.update(DATABASE_URL=root_url.set(database=name, query={'charset':'utf8mb4'}).render_as_string(hide_password=False),
        JWT_SECRET='isolated-knowledge-secret-at-least-32-bytes', MODEL_CONFIG_ENCRYPTION_KEY=Fernet.generate_key().decode(),
        SKILL_STORAGE_DIR=temporary.name)
    def migrate(*args):
        outcome = subprocess.run([sys.executable, '-m', 'alembic', *args], cwd=project, env=os.environ, capture_output=True, text=True)
        assert outcome.returncode == 0, 'isolated migration failed'
    migrate('upgrade', 'head')
    from fastapi.testclient import TestClient
    from app.db import SessionLocal, engine as application_engine
    from app.main import app
    from app.config import settings
    from app.models import AdminAccount, ManagedKnowledgeVersion, Message, Ticket, User
    from app.admin_runtime import lock_config
    from app.admin_security import issue_admin_token
    from app.knowledge_runtime import capture_bindings, KnowledgeContext
    from app.runtime_config import resolve
    from app.security import passwords, issue_token
    with SessionLocal() as db:
        hashed = passwords.hash('synthetic-mysql-knowledge-password')
        accounts = [AdminAccount(id='mysql-knowledge-admin-'+str(i), username='mysql-knowledge-admin-'+str(i),
            nickname='test', role='ADMIN', enabled=True, session_epoch=0, password_hash=hashed) for i in range(2)]
        db.add_all(accounts)
        user = User(id='mysql-knowledge-user', username='mysql-knowledge-user', nickname='test', phone='',
            password_hash=hashed, session_epoch=0)
        db.add(user); db.flush()
        db.add(Ticket(id='mysql-knowledge-ticket', session_id='mysql-knowledge-session', user_id=user.id,
            status='AI_SERVING', created_at_ms=1, updated_at_ms=1)); db.flush()
        db.add(Message(message_id='mysql-knowledge-message', session_id='mysql-knowledge-session', ticket_id='mysql-knowledge-ticket',
            sender_type='USER', sender_id=user.id, content='SKU42 warranty', created_at_ms=1))
        db.commit()
        headers, other = [{'Authorization':issue_admin_token(account)} for account in accounts]
        token = issue_token(user)[0]
    with TestClient(app) as client:
        def ok(response):
            assert response.status_code == 200, 'API failed: '+str(response.status_code)
            return response.json()['data']
        model = ok(client.post('/api/aiconfig/model', headers=headers, json={'modelName':'isolated','deploymentCode':'isolated',
            'model':'isolated','baseUrl':'https://api.example.test/v1','apiKey':'synthetic-knowledge-test-key','status':1}))
        prefix = '/api/ops/managed-knowledge/bases'
        base = ok(client.post(prefix, headers=headers, json={'requestId':str(uuid4()),'name':'isolated knowledge'}))
        source = ok(client.post(f"{prefix}/{base['id']}/sources", headers=headers,
            json={'requestId':str(uuid4()),'sourceCode':'test','sourceName':'test source'}))
        def sync(index, acl=None):
            document = {'operation':'UPSERT','externalId':'doc','title':'SKU42 warranty','content':'SKU42 warranty V'+str(index)}
            if acl: document['acl'] = acl
            return ok(client.post(f"{prefix}/{base['id']}/sources/{source['id']}/sync", headers=other, json={
                'requestId':'c'+str(index),'expectedCheckpoint':'c'+str(index-1) if index>1 else None,
                'checkpoint':'c'+str(index),'documents':[document]}))
        first = sync(1)
        data = {'agentName':'knowledge agent','agentCode':'knowledge-agent','modelId':model['id'],'status':1,'knowledgeBaseIds':[base['id']]}
        definition = ok(client.post('/api/aiconfig/agent', headers=headers, json=data))
        identity = definition['id']
        ok(client.post(f'/api/aiconfig/agent/{identity}/default?revision=1', headers=headers))
        def context():
            return KnowledgeContext(resolve(settings,'test'),user.id,'mysql-knowledge-session','mysql-knowledge-message',token)
        assert context().prefetch()[0]['answer'] == 'SKU42 warranty V1'
        second = sync(2)
        assert context().prefetch()[0]['answer'] == 'SKU42 warranty V1', 'binding silently followed source update'
        drafts = []
        for actor in (headers,other):
            draft = str(uuid4())
            ok(client.put('/api/aiconfig/agent-drafts/'+draft, headers=actor, json={'expectedVersion':0,
                'agentId':identity,'baseRevision':1,'configuration':data}))
            drafts.append((draft,actor))
        def publish(item):
            response = client.post('/api/aiconfig/agent-drafts/'+item[0]+'/publish', headers=item[1], json={'expectedVersion':1})
            return response.status_code,response.json().get('data')
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(publish,drafts))
        assert sorted(status for status,_ in outcomes) == [200,409]
        winner = next(i for i,result in enumerate(outcomes) if result[0]==200)
        assert publish(drafts[winner]) == outcomes[winner], 'retry receipt changed'
        assert context().prefetch()[0]['answer'] == 'SKU42 warranty V2'
        # Establish a REPEATABLE READ snapshot before a different connection commits V3.
        with SessionLocal() as stale:
            assert stale.scalar(select(ManagedKnowledgeVersion.id).where(ManagedKnowledgeVersion.base_id==base['id'])
                .order_by(ManagedKnowledgeVersion.version_no.desc()).limit(1)) == second['knowledgeBaseVersionId']
            with ThreadPoolExecutor(max_workers=1) as pool:
                third = pool.submit(sync,3).result(timeout=30)
            lock_config(stale, stale.get(AdminAccount, accounts[0].id), 'agent:edit')
            captured = json.loads(capture_bindings(stale,[base['id']]))
            assert captured[0]['versionId'] == third['knowledgeBaseVersionId'], 'capture used a stale transaction snapshot'
            stale.rollback()
        restricted = {'mode':'RESTRICTED','allowedSubjectTypes':['USER'],'allowedSubjectIds':['someone-else'],'allowedChannels':['user-ws']}
        sync(4,restricted)
        assert context().prefetch() == [], 'live ACL revocation did not restrict the frozen version'
        history = ok(client.get('/api/aiconfig/knowledge-retrievals', headers=headers))
        assert history['total'] >= 4 and 'SKU42' not in str(history) and token not in str(history)
        with application_engine.begin() as conn:
            try:
                conn.execute(text('DELETE FROM managed_knowledge_versions WHERE id=:id'),{'id':second['knowledgeBaseVersionId']})
            except IntegrityError:
                pass
            else:
                raise AssertionError('referenced immutable version deletion was not blocked')
        before = ok(client.get(f'/api/aiconfig/agent/{identity}',headers=headers))
    application_engine.dispose()
    migrate('downgrade','e3a6c9f2b710')
    with root.connect() as conn:
        assert conn.execute(text(f'SELECT revision FROM `{name}`.agent_definitions WHERE id=:id'),{'id':identity}).scalar()==2
        assert conn.execute(text(f'SELECT COUNT(*) FROM `{name}`.managed_knowledge_versions')).scalar()==4
        assert conn.execute(text(f'SELECT COUNT(*) FROM `{name}`.system_tool_calls')).scalar()==0
    migrate('upgrade','head')
    with TestClient(app) as client:
        after = ok(client.get(f'/api/aiconfig/agent/{identity}',headers=headers))
        assert after['knowledgeBaseIds']==[] and after['revision']==before['revision']
    print('MySQL PASS: frozen knowledge, cross-admin publish/retry, current reads after snapshot, live ACL, private audit, FK and up/down migration.',flush=True)
except Exception as error:
    print('MySQL knowledge check failed: '+type(error).__name__+(': '+str(error) if isinstance(error,AssertionError) else '; details withheld'),flush=True)
    frames=[frame for frame in traceback.extract_tb(error.__traceback__) if Path(frame.filename).name==Path(__file__).name]
    if frames: print('Check location: line '+str(frames[-1].lineno),flush=True)
    original=getattr(error,'orig',None)
    if original and original.args and isinstance(original.args[0],int): print('Database error code: '+str(original.args[0]),flush=True)
    raise SystemExit(1)
finally:
    if application_engine is not None: application_engine.dispose()
    if created:
        with root.begin() as conn: conn.execute(text(f'DROP DATABASE `{name}`'))
    root.dispose()
    temporary.cleanup()
