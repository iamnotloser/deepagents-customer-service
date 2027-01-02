import os
from pathlib import Path
import sqlite3
import subprocess
import sys


def test_dataset_migration_preserves_existing_rows_and_guards_governance_loss(tmp_path):
    project=Path(__file__).resolve().parents[1]; database=tmp_path/'dataset-migration.db'
    environment=dict(os.environ,DATABASE_URL='sqlite:///'+database.as_posix(),PYTHONUTF8='1',PYTHONIOENCODING='utf-8')
    def migrate(*args,success=True):
        outcome=subprocess.run([sys.executable,'-m','alembic',*args],cwd=project,env=environment,capture_output=True,
            encoding='utf-8',errors='replace')
        assert (outcome.returncode==0)==success,outcome.stderr
    migrate('upgrade','j8f2b6e0a375')
    with sqlite3.connect(database) as db:
        db.execute("INSERT INTO admin_accounts (id,username,nickname,password_hash,role,enabled,session_epoch) VALUES ('owner','owner','owner','fixture','ADMIN',1,0)")
    migrate('upgrade','head')
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT username FROM admin_accounts').fetchall()==[('owner',)]
        db.execute("INSERT INTO eval_case_overrides (eval_type,case_key,case_id,input,source,enabled,revision,created_at_ms) VALUES ('INTENT','key','case','input','MANUAL',1,1,1)")
    migrate('downgrade','j8f2b6e0a375',success=False)
    with sqlite3.connect(database) as db:
        names={row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {'eval_case_overrides','eval_dataset_snapshots','eval_dataset_releases','eval_dataset_events'}<=names
        assert db.execute('SELECT input FROM eval_case_overrides').fetchall()==[('input',)]
        db.execute('DELETE FROM eval_case_overrides')
    migrate('downgrade','j8f2b6e0a375'); migrate('upgrade','head')
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT COUNT(*) FROM eval_case_overrides').fetchone()==(0,)
        assert db.execute('SELECT username FROM admin_accounts').fetchall()==[('owner',)]
