import os
from pathlib import Path
import sqlite3
import subprocess
import sys


def test_answer_evidence_migration_keeps_old_messages_and_null_metadata(tmp_path):
    project=Path(__file__).resolve().parents[1]; database=tmp_path/'evidence.db'
    env=dict(os.environ,DATABASE_URL='sqlite:///'+database.as_posix())
    def migrate(*args):
        result=subprocess.run([sys.executable,'-m','alembic',*args],cwd=project,env=env,capture_output=True,text=True)
        assert result.returncode==0,result.stderr
    migrate('upgrade','g5c9e3b7d042')
    with sqlite3.connect(database) as db:
        db.execute("INSERT INTO users (id,username,password_hash,nickname,phone,session_epoch) VALUES ('test','test','test','test','',0)")
        db.execute("INSERT INTO tickets (id,session_id,user_id,title,category,priority,status,reopen_count,created_at_ms,updated_at_ms) VALUES ('t','s','test','test','CONSULT','NORMAL','AI_SERVING',0,1,1)")
        db.execute("INSERT INTO messages (message_id,session_id,ticket_id,sender_type,content,created_at_ms) VALUES ('old','s','t','BOT','kept old answer',1)")
    migrate('upgrade','head')
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT content,answer_evidence_json FROM messages').fetchone()==('kept old answer',None)
        db.execute("UPDATE messages SET answer_evidence_json='{}'")
    migrate('downgrade','g5c9e3b7d042')
    with sqlite3.connect(database) as db: assert db.execute('SELECT content FROM messages').fetchone()==('kept old answer',)
    migrate('upgrade','head')
