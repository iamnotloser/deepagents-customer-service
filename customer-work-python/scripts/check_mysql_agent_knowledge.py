"""Verify agent knowledge binding in a disposable cw_test_* MySQL schema.

Run: python -m scripts.check_mysql_agent_knowledge
The application's schema is never migrated, reset or used for test data.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import traceback
import threading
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
        SKILL_STORAGE_DIR=temporary.name,KNOWLEDGE_EMBEDDING_ENABLED='false')
    def migrate(*args):
        outcome = subprocess.run([sys.executable, '-m', 'alembic', *args], cwd=project, env=os.environ, capture_output=True, text=True)
        if outcome.returncode:
            # Redact configured passwords before showing a useful failure diagnostic.
            diagnostic=outcome.stderr
            for value in values.values():
                if value and len(value)>5: diagnostic=diagnostic.replace(value,'[redacted]')
            print(diagnostic[-3500:],flush=True)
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
        from app import knowledge_vectors as vectors
        old_settings,old_embed=vectors.settings,vectors.embed
        vectors.settings=replace(old_settings,knowledge_embedding_enabled=True,knowledge_embedding_model='isolated-vector',
            knowledge_embedding_base_url='https://embedding.example.test/v1',knowledge_embedding_api_key='synthetic-isolated-vector-key',
            knowledge_embedding_dimensions=3)
        fifth=sync(5)
        build_path=f"{prefix}/{base['id']}/versions/{fifth['knowledgeBaseVersionId']}/vector-index"
        entered,release=threading.Event(),threading.Event()
        def blocked_embed(texts,_descriptor,_deadline):
            entered.set()
            assert release.wait(15),'provider check timed out'
            return [[1.,0.,0.] for _ in texts]
        vectors.embed=blocked_embed
        with ThreadPoolExecutor(max_workers=2) as pool:
            pending=pool.submit(client.post,build_path,headers=headers)
            try:
                assert entered.wait(15),'provider was not reached'
                conflict=pool.submit(client.post,build_path,headers=other).result(timeout=5)
                assert conflict.status_code==409,'duplicate build was not excluded'
                current=ok(client.get(prefix,headers=other))[0]
                changed=pool.submit(client.patch,f"{prefix}/{base['id']}/status",headers=other,
                    json={'expectedRevision':current['revision'],'status':0}).result(timeout=5)
                assert changed.status_code==200,'configuration lock held across provider call'
            finally:
                release.set()
            assert pending.result(timeout=15).status_code==409,'late build ignored live disable'
        with application_engine.connect() as conn:
            assert conn.execute(text('SELECT COUNT(*) FROM knowledge_vector_chunks')).scalar()==0,'partial index was published'
        current=ok(client.get(prefix,headers=other))[0]
        ok(client.patch(f"{prefix}/{base['id']}/status",headers=other,json={'expectedRevision':current['revision'],'status':1}))
        vectors.embed=lambda texts,_descriptor,_deadline:[[1.,0.,0.] for _ in texts]
        built=ok(client.post(build_path,headers=headers))
        assert built['status']=='READY'
        bound=ok(client.put(f'/api/aiconfig/agent/{identity}',headers=headers,json={**data,'revision':2}))
        assert bound['knowledgeBindings'][0]['indexId']==built['id']
        assert context().search('How can I repair a broken product?')[0]['answer']=='SKU42 warranty V5'
        from app import agent
        from app.answer_evidence import Answer,sources_for
        async def saved_answer(user_id,history,session_id,message_id,user_token):
            knowledge=KnowledgeContext(resolve(settings,'test'),user_id,session_id,message_id,user_token)
            knowledge.prefetch()
            return Answer('SQL source answer',knowledge)
        original_answer=agent.answer
        agent.answer=saved_answer
        try:
            with client.websocket_connect('/ws/user?token='+token) as ws:
                ws.send_json({'type':'chat','data':{'sessionId':'mysql-knowledge-session','content':'SKU42 warranty','clientMsgId':str(uuid4())}})
                assert ws.receive_json()['type']=='chat_accepted'
                completed=ws.receive_json()
                assert completed['type']=='chat_done' and len(completed['data']['citations'])==1
        finally:
            agent.answer=original_answer
        bot_id=completed['data']['messageId']
        user_headers={'Authorization':'Bearer '+token}
        path=f'/api/customer/user/sessions/mysql-knowledge-session/messages/{bot_id}/sources'
        assert client.get(path,headers=user_headers).json()[0]['status']=='AVAILABLE'
        assert client.get(path+'/0',headers=user_headers).json()['content']=='SKU42 warranty V5'
        assert client.get(path.replace(bot_id,bot_id.lower()),headers=user_headers).status_code==404,'case alias accepted'
        sixth=sync(6)
        assert client.get(path+'/0',headers=user_headers).json()['content']=='SKU42 warranty V5','preview used latest body'
        with SessionLocal() as stale:
            saved=stale.scalar(select(Message).where(Message.message_id==bot_id))
            assert stale.scalar(select(ManagedKnowledgeVersion.id).where(ManagedKnowledgeVersion.id==sixth['knowledgeBaseVersionId']))
            source_state=ok(client.get(f"{prefix}/{base['id']}/sources",headers=other))[0]
            ok(client.patch(f"{prefix}/{base['id']}/sources/{source['id']}/status",headers=other,
                json={'expectedRevision':source_state['revision'],'status':0}))
            assert sources_for(stale,saved)[0]['status']=='UNAVAILABLE','source ACL used stale transaction snapshot'
            stale.rollback()
        assert client.get(path+'/0',headers=user_headers).json()['content'] is None
        guarded=subprocess.run([sys.executable,'-m','alembic','downgrade','f4b8d2a6c931'],cwd=project,env=os.environ,capture_output=True,text=True)
        assert guarded.returncode!=0 and 'Detach all vector knowledge bindings' in guarded.stderr,'bound index downgrade was not guarded'
        migrate('upgrade','head') # A guarded multi-revision MySQL downgrade may already have applied newer steps.
        before=ok(client.put(f'/api/aiconfig/agent/{identity}',headers=headers,json={**data,'revision':3,'knowledgeBaseIds':[]}))
        vectors.settings,vectors.embed=old_settings,old_embed
        faq_payload={'requestId':str(uuid4()),'question':'物流查询','answer':'FAQ mysql V1','keywords':'物流','enabled':True}
        faq=ok(client.post('/api/ops/local-faq',headers=headers,json=faq_payload))
        from langchain_core.language_models.chat_models import BaseChatModel
        from langchain_core.messages import AIMessage,ToolMessage
        from langchain_core.outputs import ChatGeneration,ChatResult
        class LocalFaqModel(BaseChatModel):
            @property
            def _llm_type(self): return 'isolated-mysql-faq'
            def bind_tools(self,tools,**kwargs): return self
            def get_num_tokens(self,text): return len(text)//3+1
            def get_num_tokens_from_messages(self,messages,tools=None): return sum(self.get_num_tokens(str(item.content)) for item in messages)
            def _generate(self,messages,stop=None,run_manager=None,**kwargs):
                value=AIMessage(content='FAQ mysql answer [1]') if any(isinstance(item,ToolMessage) for item in messages) else AIMessage(
                    content='',tool_calls=[{'name':'search_faq','args':{'query':'物流查询'},'id':'faq-call','type':'tool_call'}])
                return ChatResult(generations=[ChatGeneration(message=value)])
        old_model,old_destination=agent.ChatOpenAI,agent.check_destination
        agent.ChatOpenAI=lambda **_kwargs:LocalFaqModel()
        agent.check_destination=lambda *_args:None
        try:
            with client.websocket_connect('/ws/user?token='+token) as ws:
                ws.send_json({'type':'chat','data':{'sessionId':'mysql-knowledge-session','content':'物流查询','clientMsgId':str(uuid4())}})
                assert ws.receive_json()['type']=='chat_accepted'
                completed=ws.receive_json(); assert completed['type']=='chat_done' and completed['data']['citations'][0]['documentId']==f"faq-{faq['id']}"
        finally: agent.ChatOpenAI,agent.check_destination=old_model,old_destination
        faq_bot_id=completed['data']['messageId']
        faq_path=f'/api/customer/user/sessions/mysql-knowledge-session/messages/{faq_bot_id}/sources/0'
        assert client.get(faq_path,headers=user_headers).json()['content']=='FAQ mysql V1'
        ok(client.put(f"/api/ops/local-faq/{faq['id']}",headers=other,json={**faq_payload,'revision':1,'answer':'FAQ mysql V2'}))
        assert client.get(faq_path,headers=user_headers).json()['content']=='FAQ mysql V1'
        with application_engine.connect() as conn:
            question_id=conn.execute(text('SELECT reply_to_message_id FROM messages WHERE message_id=:id'),{'id':faq_bot_id}).scalar()
            assert conn.execute(text('SELECT tool_capture_status FROM agent_turn_observations WHERE message_id=:id'),{'id':question_id}).scalar()=='COMPLETE'
            assert conn.execute(text('SELECT status FROM tool_execution_observations WHERE message_id=:id'),{'id':question_id}).scalar()=='SUCCEEDED'
            call_id=conn.execute(text('SELECT id FROM model_call_observations WHERE message_id=:id LIMIT 1'),{'id':question_id}).scalar()
        evidence=ok(client.get('/api/system/ai-audit/'+call_id,headers=headers))
        assert evidence['answerAssociation']=={'status':'RECORDED','messageId':faq_bot_id} and evidence['knowledge'][0]['kind']=='FAQ'
        guarded=subprocess.run([sys.executable,'-m','alembic','downgrade','h6d0f4c8e153'],cwd=project,env=os.environ,capture_output=True,text=True)
        assert guarded.returncode!=0 and 'Archive FAQ answer evidence' in guarded.stderr,'referenced FAQ history downgrade not guarded'
        with application_engine.begin() as conn:
            archived=conn.execute(text('SELECT answer_evidence_json FROM messages WHERE message_id=:id'),{'id':faq_bot_id}).scalar()
            assert 'faqVersionId' in archived
            conn.execute(text('UPDATE messages SET answer_evidence_json=NULL WHERE message_id=:id'),{'id':faq_bot_id})
    application_engine.dispose()
    migrate('downgrade','e3a6c9f2b710')
    with root.connect() as conn:
        assert conn.execute(text(f'SELECT revision FROM `{name}`.agent_definitions WHERE id=:id'),{'id':identity}).scalar()==4
        assert conn.execute(text(f'SELECT COUNT(*) FROM `{name}`.managed_knowledge_versions')).scalar()==6
        assert conn.execute(text(f'SELECT content FROM `{name}`.messages WHERE message_id=:id'),{'id':bot_id}).scalar()=='SQL source answer'
        assert conn.execute(text(f'SELECT COUNT(*) FROM `{name}`.system_tool_calls')).scalar()==0
    migrate('upgrade','head')
    with root.connect() as conn:
        assert conn.execute(text("SELECT DATA_TYPE FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=:schema AND TABLE_NAME='knowledge_vector_chunks' AND COLUMN_NAME='embedding_json'"),{'schema':name}).scalar()=='longtext'
    with TestClient(app) as client:
        after = ok(client.get(f'/api/aiconfig/agent/{identity}',headers=headers))
        assert after['knowledgeBaseIds']==[] and after['revision']==before['revision']
        assert client.get(path,headers=user_headers).json()==[],'downgraded source metadata was fabricated'
    print('MySQL PASS: knowledge/vector binding, concurrent build, atomic reply evidence, immutable FAQ preview, framework tool audit, exact reply association, current visibility and guarded migrations.',flush=True)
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
