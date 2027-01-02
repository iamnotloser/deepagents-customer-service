import os
from pathlib import Path
import sqlite3
import subprocess
import sys


def test_vector_migration_preserves_legacy_knowledge_and_guards_bound_index(tmp_path):
    project=Path(__file__).resolve().parents[1]
    database=tmp_path/'vectors.db'
    environment=dict(os.environ,DATABASE_URL='sqlite:///'+database.as_posix())
    def migrate(*args, succeeds=True):
        result=subprocess.run([sys.executable,'-m','alembic',*args],cwd=project,env=environment,capture_output=True,text=True)
        assert (result.returncode==0)==succeeds,result.stderr
    migrate('upgrade','f4b8d2a6c931')
    with sqlite3.connect(database) as db:
        db.execute("INSERT INTO model_deployments (id,deployment_code,model_name,model_key,base_url,credential_source,enabled,revision,created_at_ms,updated_at_ms) VALUES (1,'legacy','legacy','legacy','https://api.example.test/v1','ENV',1,1,1,1)")
        db.execute("INSERT INTO agent_definitions (id,agent_code,agent_name,model_id,system_prompt,recursion_limit,enabled,revision,created_at_ms,updated_at_ms,mcp_bindings_json,skill_bindings_json,system_tool_bindings_json,knowledge_bindings_json) VALUES (1,'legacy','legacy',1,'kept prompt',20,1,3,1,1,'[]','[]','[]','[]')")
        db.execute("INSERT INTO managed_knowledge_bases (id,name,status,creation_key,creation_hash,created_at_ms,updated_at_ms,revision) VALUES (1,'kept',1,'key','hash',1,1,1)")
        db.execute("INSERT INTO managed_knowledge_versions (id,base_id,version_no,snapshot_hash,document_count,created_at_ms) VALUES (1,1,1,'hash',0,1)")
        db.execute('INSERT INTO agent_knowledge_bindings (agent_id,base_id,version_id) VALUES (1,1,1)')
    migrate('upgrade','head')
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT version_id,index_id FROM agent_knowledge_bindings').fetchone()==(1,None)
        db.execute("INSERT INTO knowledge_vector_indexes (id,version_id,profile_hash,profile_json,snapshot_hash,status,run_id,actor_id,chunk_count,started_at_ms,finished_at_ms) VALUES (1,1,'profile','{}','hash','READY','run','actor',0,1,2)")
        db.execute('UPDATE agent_knowledge_bindings SET index_id=1')
    migrate('downgrade','f4b8d2a6c931',succeeds=False)
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT index_id FROM agent_knowledge_bindings').fetchone()==(1,)
        db.execute('UPDATE agent_knowledge_bindings SET index_id=NULL')
    migrate('downgrade','f4b8d2a6c931')
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT version_id FROM agent_knowledge_bindings').fetchone()==(1,)
        assert db.execute('SELECT system_prompt,revision FROM agent_definitions').fetchone()==('kept prompt',3)
    migrate('upgrade','head')
