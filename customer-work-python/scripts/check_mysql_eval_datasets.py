"""Verify evaluation dataset governance only in a fresh disposable cw_test_* MySQL schema."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import traceback
from uuid import uuid4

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
        JWT_SECRET='isolated-eval-dataset-secret-at-least-32-bytes',PYTHONUTF8='1',PYTHONIOENCODING='utf-8')
    def migrate(*args,success=True):
        result=subprocess.run([sys.executable,'-m','alembic',*args],cwd=project,env=os.environ,capture_output=True)
        assert (result.returncode==0)==success,'Isolated dataset migration failed'
    migrate('upgrade','head')
    from fastapi.testclient import TestClient
    from app.main import app
    from app.db import SessionLocal,engine as application_engine
    from app.models import AdminAccount,EvalCaseOverride,EvalDatasetRelease,EvalDatasetSnapshot,RuntimeSelection
    from app.admin_security import issue_admin_token
    from app.security import passwords
    with SessionLocal() as db:
        hashed=passwords.hash('synthetic-dataset-password')
        for identity in ('author','reviewer-a','reviewer-b'):
            db.add(AdminAccount(id=identity,username=identity,nickname=identity,password_hash=hashed,role='ADMIN',enabled=True,session_epoch=0))
        selection=db.get(RuntimeSelection,1)
        if selection is None: db.add(RuntimeSelection(id=1,revision=123))
        else: selection.revision=123
        db.commit()
        accounts={identity:{'Authorization':issue_admin_token(db.get(AdminAccount,identity))} for identity in ('author','reviewer-a','reviewer-b')}
    def ok(response):
        assert response.status_code==200,'Isolated dataset API failed with status '+str(response.status_code)
        return response.json()['data']
    path='/api/eval/datasets/QUALITY'
    with TestClient(app) as client:
        assert len(ok(client.get(path+'/cases',headers=accounts['author'])))==52
        values=[{'caseId':'long-'+str(index),'input':'问'*700,'expected':'答'*700,'category':'长文本'} for index in range(150)]
        ok(client.post(path+'/import',headers=accounts['author'],json={'cases':values}))
        def create_version(actor):
            return client.post(path+'/versions',headers=accounts[actor],json={'versionName':'Concurrent-V1'})
        with ThreadPoolExecutor(max_workers=2) as executor:
            results=list(executor.map(create_version,['author','reviewer-a']))
        assert sorted(response.status_code for response in results)==[200,409],'Release race was not serialized'
        released=ok(next(response for response in results if response.status_code==200))
        creator=released['createdBy']
        assert client.post('/api/eval/datasets/versions/'+released['releaseId']+'/review',headers=accounts[creator],json={'decision':'APPROVED'}).status_code==403
        reviewers=[actor for actor in accounts if actor!=creator]
        def approve(actor):
            return client.post('/api/eval/datasets/versions/'+released['releaseId']+'/review',headers=accounts[actor],json={'decision':'APPROVED'})
        with ThreadPoolExecutor(max_workers=2) as executor: reviewed=list(executor.map(approve,reviewers))
        assert sorted(response.status_code for response in reviewed)==[200,409],'Review race allowed a second decision'
        original=ok(client.get(path+'/cases',headers=accounts['author']))[-1]
        def edit(actor):
            return client.put(path+'/cases/'+original['caseId'],headers={**accounts[actor],'X-Eval-Revision':str(original['revision'])},
                json={**original,'input':actor})
        with ThreadPoolExecutor(max_workers=2) as executor: edited=list(executor.map(edit,['author','reviewer-a']))
        assert sorted(response.status_code for response in edited)==[200,409],'Stale case revision overwrote concurrent edit'
        with SessionLocal() as db:
            snapshot=db.get(EvalDatasetSnapshot,released['snapshotVersionId'])
            assert len(snapshot.cases_json.encode('utf-8'))>65535,'LONGTEXT not exercised'
            assert snapshot.case_count==202 and db.get(RuntimeSelection,1).revision==123
            assert json.loads(snapshot.cases_json)[-1]['input']=='问'*700,'Immutable release changed after working edit'
        application_engine.dispose()
        migrate('downgrade','j8f2b6e0a375',success=False)
        with root.begin() as db:
            assert db.execute(text(f'SELECT COUNT(*) FROM `{name}`.eval_dataset_releases')).scalar()==1
            for table in ('eval_dataset_events','eval_dataset_releases','eval_dataset_snapshots','eval_case_overrides'):
                db.execute(text(f'DELETE FROM `{name}`.`{table}`'))
        migrate('downgrade','j8f2b6e0a375'); migrate('upgrade','head')
        with SessionLocal() as db:
            assert db.query(AdminAccount).count()==3 and db.get(RuntimeSelection,1).revision==123
            assert db.query(EvalDatasetRelease).count()==0
    print('MySQL PASS: pinned seeds, atomic import, >64KB immutable snapshot, concurrent named release/review/edit, independent review and guarded migration.',flush=True)
except Exception as error:
    print('MySQL dataset check failed: '+type(error).__name__+(': '+str(error) if isinstance(error,AssertionError) else '; details withheld'),flush=True)
    frames=[frame for frame in traceback.extract_tb(error.__traceback__) if Path(frame.filename).name==Path(__file__).name]
    if frames: print('Check location: line '+str(frames[-1].lineno),flush=True)
    original=getattr(error,'orig',None)
    if original and original.args and isinstance(original.args[0],int): print('Database error code: '+str(original.args[0]),flush=True)
    raise SystemExit(1)
finally:
    if application_engine is not None: application_engine.dispose()
    if created:
        with root.begin() as db: db.execute(text(f'DROP DATABASE `{name}`'))
    root.dispose()
