import os
from pathlib import Path
import sqlite3
import subprocess
import sys


def test_faq_audit_migration_backfills_only_known_current_faq_and_preserves_records(tmp_path):
    project=Path(__file__).resolve().parents[1]; database=tmp_path/'faq-audit.db'
    env=dict(os.environ,DATABASE_URL='sqlite:///'+database.as_posix())
    def migrate(*args,success=True):
        result=subprocess.run([sys.executable,'-m','alembic',*args],cwd=project,env=env,capture_output=True,text=True)
        assert (result.returncode==0)==success,result.stderr
    migrate('upgrade','h6d0f4c8e153')
    with sqlite3.connect(database) as db:
        db.execute("INSERT INTO knowledge_faq (id,question,answer,source,enabled,revision,updated_at_ms) VALUES (1,'历史当前问题','已知 v3','manual',1,3,1)")
    migrate('upgrade','head')
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT revision,answer FROM faq_revisions').fetchall()==[(3,'已知 v3')]
        db.execute("INSERT INTO knowledge_retrieval_observations (id,agent_id,agent_revision,user_id,session_id,message_id,status,hit_count,target_count,versions_json,references_json,started_at_ms,finished_at_ms,retrieval_kind) VALUES ('env',NULL,NULL,'u','s','m','MISS',0,1,'[]','[]',1,2,'GLOBAL')")
    migrate('downgrade','h6d0f4c8e153',success=False)
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT COUNT(*) FROM faq_revisions').fetchone()==(1,)
        db.execute("DELETE FROM knowledge_retrieval_observations WHERE id='env'")
    migrate('downgrade','h6d0f4c8e153')
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT answer,revision FROM knowledge_faq').fetchone()==('已知 v3',3)
    migrate('upgrade','head')
