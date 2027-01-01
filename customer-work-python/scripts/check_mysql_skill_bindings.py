"""Local Docker MySQL integration check; creates and finally drops only a random test schema.

Run from the Python project: python -m scripts.check_mysql_skill_bindings
Uses .mysql.env root credentials for the project's local MySQL on 127.0.0.1:13307.
Never use a production database administrator account for this development check.
"""
import base64
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor
from dotenv import dotenv_values
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL
from cryptography.fernet import Fernet

project = Path(__file__).resolve().parents[1]
values = dotenv_values(project / '.mysql.env')
admin_url = URL.create('mysql+pymysql', username='root', password=values['MYSQL_ROOT_PASSWORD'], host='127.0.0.1', port=13307)
name = 'cw_test_' + uuid4().hex
assert re.fullmatch(r'cw_test_[0-9a-f]{32}', name)
root = create_engine(admin_url)
application_engine = None
created = False
temporary = TemporaryDirectory(prefix='skill-mysql-')
try:
    with root.begin() as conn:
        conn.execute(text(f'CREATE DATABASE `{name}` CHARACTER SET utf8mb4'))
    created = True
    os.environ.update(DATABASE_URL=admin_url.set(database=name, query={'charset':'utf8mb4'}).render_as_string(hide_password=False),
        JWT_SECRET='isolated-skill-test-secret-longer-than-32-characters',
        MODEL_CONFIG_ENCRYPTION_KEY=Fernet.generate_key().decode(), SKILL_STORAGE_DIR=temporary.name)
    def migrate(*args, expected=0):
        outcome = subprocess.run([sys.executable, '-m', 'alembic', *args], cwd=project, env=os.environ, capture_output=True, text=True)
        assert (outcome.returncode == 0) == (expected == 0), 'migration outcome mismatch'
        return outcome
    migrate('upgrade', 'head')
    sys.path.insert(0, str(project))
    from app.db import SessionLocal, engine as application_engine
    from app.main import app
    from app.models import AdminAccount, SkillFile, SkillVersionFile
    from app import admin_skills
    from app.admin_security import issue_admin_token
    from app.security import passwords
    from app.skill_runtime import prepare_files
    from deepagents.backends.utils import file_data_to_string
    from fastapi.testclient import TestClient
    with SessionLocal() as db:
        hashed = passwords.hash('synthetic-skill-password')
        accounts = [AdminAccount(id='skill-admin-' + str(i), username='skill-admin-' + str(i), nickname='test',
            role='ADMIN', enabled=True, session_epoch=0, password_hash=hashed) for i in range(2)]
        db.add_all(accounts); db.commit()
        auth, other = [{'Authorization': issue_admin_token(account)} for account in accounts]
    with TestClient(app) as client:
        def ok(response):
            assert response.status_code == 200, 'API failed: ' + str(response.status_code)
            return response.json()['data']
        model = ok(client.post('/api/aiconfig/model', headers=auth, json={'modelName':'isolated', 'deploymentCode':'isolated',
            'model':'isolated', 'baseUrl':'https://api.example.test/v1', 'apiKey':'synthetic-skill-key', 'status':1}))
        large = b'large-skill-resource-' * 6000
        data = {'skillName':'MySQL skill', 'skillCode':'mysql-skill', 'content':'PINNED-MYSQL-V1', 'status':1,
            'storageTargets':['local'], 'files':[{'filePath':'references/large.txt', 'contentBase64':base64.b64encode(large).decode()}]}
        ok(client.post('/api/aiconfig/skill', headers=auth, json=data))
        skill = ok(client.get('/api/aiconfig/skill', headers=auth))['list'][0]
        definition = {'agentName':'mysql agent', 'agentCode':'mysql-agent', 'modelId':model['id'], 'status':1, 'skillIds':[skill['id']]}
        configured = ok(client.post('/api/aiconfig/agent', headers=auth, json=definition))
        root_path = f"/skills/skill-{skill['id']}"
        files = prepare_files(configured['skillBindings'])
        assert file_data_to_string(files[root_path + '/references/large.txt']).encode() == large
        assert len(large) > 65535
        ok(client.put(f"/api/aiconfig/skill/{skill['id']}", headers=auth, json={**data, 'content':'PINNED-MYSQL-V2'}))
        assert 'PINNED-MYSQL-V1' in file_data_to_string(prepare_files(configured['skillBindings'])[root_path + '/SKILL.md'])
        assert client.delete(f"/api/aiconfig/skill/{skill['id']}", headers=other).status_code == 409
        draft_id = str(uuid4())
        ok(client.put('/api/aiconfig/agent-drafts/' + draft_id, headers=auth, json={'expectedVersion':0,
            'agentId':configured['id'], 'baseRevision':1, 'configuration':definition}))
        receipt = ok(client.post('/api/aiconfig/agent-drafts/' + draft_id + '/publish', headers=auth, json={'expectedVersion':1}))
        assert receipt['configuration']['skillBindings'][0]['versionNo'] == 2
        assert ok(client.post('/api/aiconfig/agent-drafts/' + draft_id + '/publish', headers=auth, json={'expectedVersion':1})) == receipt
        with root.connect() as conn:
            types = conn.execute(text('SELECT DATA_TYPE FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=:schema AND COLUMN_NAME=\'content\' AND TABLE_NAME IN (\'skill_files\',\'skill_version_files\')'), {'schema':name}).scalars().all()
            assert types == ['longblob', 'longblob']
        # Rejected downgrade must leave head schema and reference rows intact (MySQL DDL is non-transactional).
        failed = migrate('downgrade', 'c8e4f1a7d932', expected=1)
        assert 'Cannot narrow Skill binary columns' in failed.stderr
        # A newer migration can already have been reversed before the LONGBLOB guard fails.
        # Restore those newer schema steps before exercising the current application models.
        migrate('upgrade', 'head')
        assert ok(client.get(f"/api/aiconfig/agent/{configured['id']}", headers=auth))['skillVersionIds'] == receipt['configuration']['skillVersionIds']
        # Race different administrator identities so serialization is tested beyond the same admin row lock.
        race_data = {**data, 'skillCode':'race-skill', 'files':[]}
        ok(client.post('/api/aiconfig/skill', headers=auth, json=race_data))
        race_skill = next(s for s in ok(client.get('/api/aiconfig/skill', headers=auth))['list'] if s['skillCode'] == 'race-skill')
        def race(kind):
            if kind == 'bind':
                return client.post('/api/aiconfig/agent', headers=auth, json={**definition, 'agentCode':'race-agent', 'skillIds':[race_skill['id']]}).status_code
            return client.delete(f"/api/aiconfig/skill/{race_skill['id']}", headers=other).status_code
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(race, ['bind', 'delete']))
        assert outcomes in ([200,409], [400,200]), 'bind/delete race mismatch: ' + str(outcomes)
        with application_engine.connect() as conn:
            dangling = conn.execute(text('SELECT COUNT(*) FROM agent_skill_bindings b LEFT JOIN skills s ON b.skill_id=s.id LEFT JOIN skill_versions v ON b.skill_version_id=v.id WHERE s.id IS NULL OR v.id IS NULL')).scalar()
            assert dangling == 0
        # A consistent read before waiting for the mutex must not hide a newer version during deletion.
        fresh_data = {**race_data, 'skillCode':'stale-snapshot-skill'}
        ok(client.post('/api/aiconfig/skill', headers=auth, json=fresh_data))
        fresh = next(s for s in ok(client.get('/api/aiconfig/skill', headers=auth))['list'] if s['skillCode'] == fresh_data['skillCode'])
        with SessionLocal() as stale:
            account = stale.get(AdminAccount, 'skill-admin-0')
            stale.execute(text('SELECT COUNT(*) FROM skill_versions')).scalar()
            ok(client.put(f"/api/aiconfig/skill/{fresh['id']}", headers=other, json={**fresh_data, 'content':'new version after snapshot'}))
            admin_skills.delete_skill(fresh['id'], _account=account, db=stale)
        assert client.get(f"/api/aiconfig/skill/{fresh['id']}", headers=auth).status_code == 404
        # Remove only isolated test large resources before proving a lossless downgrade/upgrade.
        with SessionLocal() as db:
            db.query(SkillFile).delete(); db.query(SkillVersionFile).delete(); db.commit()
    application_engine.dispose()
    migrate('downgrade', 'c8e4f1a7d932')
    with root.connect() as conn:
        assert conn.execute(text(f'SELECT COUNT(*) FROM `{name}`.admin_accounts')).scalar() == 2
        assert conn.execute(text(f'SELECT revision FROM `{name}`.agent_definitions WHERE id=:id'), {'id':configured['id']}).scalar() == 2
    migrate('upgrade', 'head')
    print('MySQL PASS: >64KB LONGBLOB round-trip, immutable version pin, reference protection, draft publication/retry, cross-admin bind/delete race, stale-snapshot deletion, guarded downgrade and upgrade preserving existing agents.', flush=True)
except Exception as error:
    print('MySQL skill check failed: ' + type(error).__name__ + ': ' + (str(error) if isinstance(error, AssertionError) else 'details withheld'), flush=True)
    raise SystemExit(1)
finally:
    if application_engine is not None:
        application_engine.dispose()
    if created:
        with root.begin() as conn:
            conn.execute(text(f'DROP DATABASE `{name}`'))
    root.dispose()
    temporary.cleanup()
