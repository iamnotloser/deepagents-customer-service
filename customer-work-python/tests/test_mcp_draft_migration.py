import os
from pathlib import Path
import sqlite3
import subprocess
import sys


def test_mcp_draft_migration_preserves_active_legacy_agent(tmp_path):
    project = Path(__file__).resolve().parents[1]
    database = tmp_path / 'mcp-migration.db'
    env = dict(os.environ, DATABASE_URL='sqlite:///' + database.as_posix())
    def migrate(*args):
        result = subprocess.run([sys.executable, '-m', 'alembic', *args],
            cwd=project, env=env, capture_output=True, text=True)
        assert result.returncode == 0, result.stderr
    migrate('upgrade', 'b4d9e1a7c260')
    with sqlite3.connect(database) as db:
        db.execute("INSERT INTO model_deployments (id,deployment_code,model_name,model_key,base_url,credential_source,enabled,revision,created_at_ms,updated_at_ms) VALUES (1,'legacy','legacy','legacy','https://api.example.test/v1','ENV',1,1,1,1)")
        db.execute("INSERT INTO agent_definitions (id,agent_code,agent_name,model_id,system_prompt,recursion_limit,enabled,revision,created_at_ms,updated_at_ms) VALUES (1,'legacy','legacy',1,'existing prompt',20,1,1,1,1)")
        db.execute('UPDATE runtime_selection SET default_agent_id=1,default_model_id=1 WHERE id=1')
    migrate('upgrade', 'head')
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT system_prompt,revision,mcp_bindings_json FROM agent_definitions').fetchone() == ('existing prompt', 1, '[]')
        assert db.execute('SELECT default_agent_id FROM runtime_selection').fetchone() == (1,)
        assert not db.execute('PRAGMA foreign_key_check').fetchall()
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {'mcp_endpoints','agent_drafts','agent_publications','mcp_tool_calls'} <= tables
    migrate('downgrade', 'b4d9e1a7c260')
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT system_prompt,revision FROM agent_definitions').fetchone() == ('existing prompt', 1)
        assert not db.execute('PRAGMA foreign_key_check').fetchall()
        assert 'mcp_bindings_json' not in {row[1] for row in db.execute('PRAGMA table_info(agent_definitions)')}
