import os
from pathlib import Path
import sqlite3
import subprocess
import sys


def test_trial_migration_preserves_existing_data_and_guards_receipt_loss(tmp_path):
    project=Path(__file__).resolve().parents[1]; database=tmp_path/'trial-migration.db'
    environment=dict(os.environ,DATABASE_URL='sqlite:///'+database.as_posix())
    def migrate(*args,success=True):
        result=subprocess.run([sys.executable,'-m','alembic',*args],cwd=project,env=environment,capture_output=True,text=True)
        assert (result.returncode==0)==success,result.stderr
    migrate('upgrade','i7e1a5d9f264')
    with sqlite3.connect(database) as db:
        db.execute("INSERT INTO admin_accounts (id,username,nickname,password_hash,role,enabled,session_epoch) VALUES ('owner','owner','owner','fixture','ADMIN',1,0)")
        db.execute("INSERT INTO agent_drafts (id,owner_id,title,version,configuration_json,updated_at_ms) VALUES ('draft','owner','baseline',1,'{}',1)")
    migrate('upgrade','head')
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT title,version FROM agent_drafts').fetchall()==[('baseline',1)]
        db.execute("INSERT INTO agent_draft_trials (owner_id,draft_id,id,draft_version,input,request_fingerprint,configuration_fingerprint,snapshot_json,phase,accepted_at_ms,deadline_at_ms,result_json) VALUES ('owner','draft','trial',1,'question','request','config','{}','SUCCEEDED',1,2,?)",('x'*200000,))
    migrate('downgrade','i7e1a5d9f264',success=False)
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT LENGTH(result_json) FROM agent_draft_trials').fetchone()==(200000,)
        db.execute('DELETE FROM agent_draft_trials')
    migrate('downgrade','i7e1a5d9f264')
    migrate('upgrade','head')
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT COUNT(*) FROM agent_draft_trials').fetchone()==(0,)
        assert db.execute('SELECT title FROM agent_drafts').fetchall()==[('baseline',)]
