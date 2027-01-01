import os
from pathlib import Path
import sqlite3
import subprocess
import sys


def test_system_tool_binding_upgrade_and_downgrade_keep_existing_skill_links(tmp_path):
    project=Path(__file__).resolve().parents[1]
    database=tmp_path/'system-tools.db'
    environment=dict(os.environ,DATABASE_URL='sqlite:///'+database.as_posix())
    def migrate(*args):
        result=subprocess.run([sys.executable,'-m','alembic',*args],cwd=project,env=environment,capture_output=True,text=True)
        assert result.returncode==0,result.stderr
    migrate('upgrade','d9f5b2c8a640')
    with sqlite3.connect(database) as db:
        db.execute("INSERT INTO model_deployments (id,deployment_code,model_name,model_key,base_url,credential_source,enabled,revision,created_at_ms,updated_at_ms) VALUES (1,'legacy','legacy','legacy','https://api.example.test/v1','ENV',1,1,1,1)")
        db.execute("INSERT INTO agent_definitions (id,agent_code,agent_name,model_id,system_prompt,recursion_limit,enabled,revision,created_at_ms,updated_at_ms,mcp_bindings_json,skill_bindings_json) VALUES (1,'legacy','legacy',1,'existing prompt',20,1,2,1,1,'[]','[]')")
        db.execute('UPDATE runtime_selection SET default_agent_id=1 WHERE id=1')
        db.execute("INSERT INTO skills (id,skill_name,skill_code,content,status,current_version_id,latest_version_no,storage_targets,created_at_ms,updated_at_ms) VALUES (1,'legacy skill','legacy-skill','legacy content',1,1,1,'local',1,1)")
        db.execute("INSERT INTO skill_versions (id,skill_id,version_no,skill_name,skill_code,content,content_hash,created_at_ms) VALUES (1,1,1,'legacy skill','legacy-skill','legacy content','legacy-hash',1)")
        db.execute('INSERT INTO agent_skill_bindings (agent_id,skill_id,skill_version_id) VALUES (1,1,1)')
        db.execute('UPDATE agent_definitions SET skill_bindings_json=? WHERE id=1', ('[{"id":1,"versionId":1}]',))
    migrate('upgrade','head')
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT revision,system_tool_bindings_json,skill_bindings_json FROM agent_definitions').fetchone()==(2,'[]','[{"id":1,"versionId":1}]')
        assert db.execute('SELECT default_agent_id FROM runtime_selection').fetchone()==(1,)
        assert not db.execute('PRAGMA foreign_key_check').fetchall()
    migrate('downgrade','d9f5b2c8a640')
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT revision,skill_bindings_json FROM agent_definitions').fetchone()==(2,'[{"id":1,"versionId":1}]')
        assert db.execute('SELECT agent_id,skill_id,skill_version_id FROM agent_skill_bindings').fetchone()==(1,1,1)
        assert not db.execute('PRAGMA foreign_key_check').fetchall()
        assert db.execute('SELECT COUNT(*) FROM system_tools').fetchone()==(2,)
    migrate('upgrade','head')
