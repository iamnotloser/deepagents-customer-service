import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest


def test_knowledge_binding_migration_preserves_runtime_and_old_audit(tmp_path):
    project=Path(__file__).resolve().parents[1]
    database=tmp_path/'knowledge-binding.db'
    environment=dict(os.environ,DATABASE_URL='sqlite:///'+database.as_posix())
    def migrate(*args):
        result=subprocess.run([sys.executable,'-m','alembic',*args],cwd=project,env=environment,capture_output=True,text=True)
        assert result.returncode==0,result.stderr
    migrate('upgrade','e3a6c9f2b710')
    with sqlite3.connect(database) as db:
        db.execute("INSERT INTO model_deployments (id,deployment_code,model_name,model_key,base_url,credential_source,enabled,revision,created_at_ms,updated_at_ms) VALUES (1,'legacy','legacy','legacy','https://api.example.test/v1','ENV',1,1,1,1)")
        db.execute("INSERT INTO agent_definitions (id,agent_code,agent_name,model_id,system_prompt,recursion_limit,enabled,revision,created_at_ms,updated_at_ms,mcp_bindings_json,skill_bindings_json,system_tool_bindings_json) VALUES (1,'legacy','legacy',1,'existing prompt',20,1,3,1,1,'[]','[]','[]')")
        db.execute('UPDATE runtime_selection SET default_agent_id=1 WHERE id=1')
        db.execute("INSERT INTO managed_knowledge_bases (id,name,status,creation_key,creation_hash,created_at_ms,updated_at_ms,revision) VALUES (1,'legacy',1,'legacy-key','legacy-hash',1,1,1)")
        db.execute("INSERT INTO managed_knowledge_versions (id,base_id,version_no,snapshot_hash,document_count,created_at_ms) VALUES (1,1,1,'empty-version-hash',0,1)")
        db.execute("INSERT INTO system_tool_calls (id,system_tool_id,agent_id,agent_revision,user_id,session_id,message_id,tool_name,status,started_at_ms,finished_at_ms) VALUES ('legacy-audit',2,1,3,'test','test','test','base64_encode','SUCCEEDED',1,2)")
    migrate('upgrade','head')
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT revision,knowledge_bindings_json FROM agent_definitions').fetchone()==(3,'[]')
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('INSERT INTO agent_knowledge_bindings (agent_id,base_id,version_id) VALUES (1,1,1)')
        with pytest.raises(sqlite3.IntegrityError):
            db.execute('UPDATE agent_knowledge_bindings SET version_id=999 WHERE agent_id=1')
        assert not db.execute('PRAGMA foreign_key_check').fetchall()
    migrate('downgrade','e3a6c9f2b710')
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT revision,system_prompt FROM agent_definitions').fetchone()==(3,'existing prompt')
        assert db.execute('SELECT default_agent_id FROM runtime_selection').fetchone()==(1,)
        assert db.execute('SELECT COUNT(*) FROM system_tool_calls').fetchone()==(1,)
        assert db.execute('SELECT COUNT(*) FROM managed_knowledge_versions').fetchone()==(1,)
    migrate('upgrade','head')
