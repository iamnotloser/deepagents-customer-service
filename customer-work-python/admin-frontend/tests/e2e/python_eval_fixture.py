"""Standalone temporary SQLite server for the authenticated dataset UI contract only."""
import os
from pathlib import Path
import sys
import tempfile

database=Path(os.environ['TEST_EVAL_DB']).resolve()
assert database.parent.parent==Path(tempfile.gettempdir()).resolve() and database.parent.name.startswith('cw-eval-e2e-')
assert database.name=='test.db'
project=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(project))
os.environ.update(DATABASE_URL='sqlite:///'+database.as_posix(),JWT_SECRET='isolated-eval-browser-secret-at-least-32-bytes',
    SUBJECT_QUOTA_ENABLED='false',ADMIN_SUBJECT_QUOTA_ENABLED='false')
for key,folder in [('ATTACHMENT_DIR','attachments'),('AVATAR_DIR','avatars'),('LOGIN_IMAGE_DIR','login-images'),('SKILL_STORAGE_DIR','skills')]:
    os.environ[key]=str(database.parent/folder)
from app.db import Base,SessionLocal,engine
from app.main import app
from app.models import AdminAccount
from app.admin_security import issue_admin_token
from app.security import passwords
import uvicorn

assert engine.url.drivername=='sqlite' and Path(engine.url.database).resolve()==database
Base.metadata.create_all(engine)
with SessionLocal() as db:
    hashed=passwords.hash('synthetic-eval-browser-password')
    for identity in ('dataset-author','dataset-reviewer'):
        db.add(AdminAccount(id=identity,username=identity,nickname=identity,password_hash=hashed,role='ADMIN',enabled=True,session_epoch=0))
    db.commit()

@app.get('/__test/session/{identity}')
def session(identity:str):
    assert identity in ('dataset-author','dataset-reviewer')
    with SessionLocal() as db: return {'token':issue_admin_token(db.get(AdminAccount,identity))}

@app.post('/__test/shutdown')
def stop():
    server.should_exit=True
    return {'stopping':True}

server=uvicorn.Server(uvicorn.Config(app,host='127.0.0.1',port=int(os.environ['TEST_EVAL_PORT']),log_level='warning',timeout_graceful_shutdown=3))
server.run()
