"""Run the versioned migration against a disposable database, never the user's database."""
import os
from pathlib import Path
import sqlite3
import subprocess
import sys


def test_admin_migration_upgrade_and_downgrade(tmp_path):
    project = Path(__file__).resolve().parents[1]
    database = tmp_path / 'migration.db'
    env = dict(os.environ, DATABASE_URL='sqlite:///' + database.as_posix())
    def alembic(*args):
        result = subprocess.run([sys.executable, '-m', 'alembic', *args], cwd=project,
                                env=env, capture_output=True, text=True)
        assert result.returncode == 0, result.stderr

    alembic('upgrade', 'head')
    with sqlite3.connect(database) as connection:
        columns = {row[1] for row in connection.execute('PRAGMA table_info(admin_accounts)')}
        assert {'id', 'username', 'password_hash', 'role', 'enabled', 'session_epoch'} <= columns
        assert 'actor_id' in {row[1] for row in connection.execute('PRAGMA table_info(ticket_events)')}
        assert connection.execute("SELECT name FROM sqlite_master WHERE name='after_sales_requests'").fetchone()
        assert 'receiver_addr' in {row[1] for row in connection.execute('PRAGMA table_info(demo_orders)')}
        assert connection.execute("SELECT name FROM sqlite_master WHERE name='order_action_audit'").fetchone()
        assert connection.execute("SELECT name FROM sqlite_master WHERE name='model_call_observations'").fetchone()
        call_columns = {row[1] for row in connection.execute('PRAGMA table_info(model_call_observations)')}
        assert {'session_id', 'message_id', 'status', 'input_tokens', 'output_tokens', 'total_tokens'} <= call_columns
        assert connection.execute("SELECT name FROM sqlite_master WHERE name='invoice_requests'").fetchone()
        assert connection.execute("SELECT name FROM sqlite_master WHERE name='semantic_cache_entries'").fetchone()
        assert connection.execute("SELECT name FROM sqlite_master WHERE name='complaints'").fetchone()
        assert connection.execute("SELECT name FROM sqlite_master WHERE name='demo_products'").fetchone()
        assert connection.execute("SELECT name FROM sqlite_master WHERE name='demo_members'").fetchone()
        assert {'keywords', 'source'} <= {row[1] for row in connection.execute('PRAGMA table_info(knowledge_faq)')}
        assert {'enabled', 'revision', 'deleted_at_ms', 'creation_key'} <= {row[1] for row in connection.execute('PRAGMA table_info(knowledge_faq)')}
        faq_indexes = {row[1]: row[2] for row in connection.execute('PRAGMA index_list(knowledge_faq)')}
        assert faq_indexes['ix_knowledge_faq_creation_key'] == 1
        assert connection.execute("SELECT name FROM sqlite_master WHERE name='faq_change_events'").fetchone()
        assert connection.execute("SELECT name FROM sqlite_master WHERE name='managed_knowledge_versions'").fetchone()
        assert connection.execute("SELECT name FROM sqlite_master WHERE name='managed_knowledge_version_documents'").fetchone()
        assert connection.execute("SELECT name FROM sqlite_master WHERE name='managed_knowledge_projections'").fetchone()
        assert connection.execute("SELECT name FROM sqlite_master WHERE name='managed_knowledge_projection_documents'").fetchone()
        assert connection.execute("SELECT name FROM sqlite_master WHERE name='prompt_version_records'").fetchone()
        assert connection.execute("SELECT name FROM sqlite_master WHERE name='sensitive_words'").fetchone()
        assert connection.execute("SELECT name FROM sqlite_master WHERE name='sensitive_word_hit_logs'").fetchone()
        assert connection.execute("SELECT name FROM sqlite_master WHERE name='rate_limit_rules'").fetchone()
        assert connection.execute("SELECT name FROM sqlite_master WHERE name='subject_quota_levels'").fetchone()
        assert connection.execute("SELECT name FROM sqlite_master WHERE name='subject_quota_hits'").fetchone()
        assert connection.execute("SELECT name FROM sqlite_master WHERE name='login_carousel_images'").fetchone()
        assert connection.execute("SELECT name FROM sqlite_master WHERE name='system_tools'").fetchone()
        assert {row[0] for row in connection.execute('SELECT tool_code FROM system_tools')} == {'httpclient', 'devtoolbox'}
        for name in ('skills', 'skill_files', 'skill_versions', 'skill_version_files', 'site_messages',
                     'dict_types', 'dict_items'):
            assert connection.execute('SELECT name FROM sqlite_master WHERE name=?', (name,)).fetchone()
        for name in ('model_deployments', 'agent_definitions', 'runtime_selection', 'runtime_config_events'):
            assert connection.execute('SELECT name FROM sqlite_master WHERE name=?', (name,)).fetchone()
        assert connection.execute('SELECT id, default_model_id, default_agent_id, revision FROM runtime_selection').fetchone() == (1, None, None, 1)
        assert 'level_code' in columns
        assert 'level_code' in {row[1] for row in connection.execute('PRAGMA table_info(users)')}
        assert {row[0] for row in connection.execute('SELECT level_code FROM subject_quota_levels')} == \
            {'free', 'vip', 'svip', 'anonymous', 'api-key', 'admin-default', 'admin-power'}
        assert 'customer_request_key' in {row[1] for row in connection.execute('PRAGMA table_info(invoice_requests)')}
        invoice_indexes = {row[1]: row[2] for row in connection.execute('PRAGMA index_list(invoice_requests)')}
        assert invoice_indexes['ix_invoice_requests_customer_request_key'] == 1
        indexes = {row[1]: row[2] for row in connection.execute('PRAGMA index_list(approval_requests)')}
        assert indexes['ix_approval_requests_refund_no'] == 1
        assert connection.execute('SELECT count(*) FROM admin_accounts').fetchone()[0] == 0
    alembic('downgrade', '9a3f4c7b2e11')
    with sqlite3.connect(database) as connection:
        assert not connection.execute("SELECT name FROM sqlite_master WHERE name='admin_accounts'").fetchall()
        assert 'actor_id' not in {row[1] for row in connection.execute('PRAGMA table_info(ticket_events)')}
        assert not connection.execute("SELECT name FROM sqlite_master WHERE name IN ('after_sales_requests','invoice_requests','semantic_cache_entries','complaints','demo_products','demo_members')").fetchall()
        assert not connection.execute("SELECT name FROM sqlite_master WHERE name IN ('subject_quota_levels','subject_quota_hits','login_carousel_images','system_tools','skills','skill_files','skill_versions','skill_version_files','site_messages','dict_types','dict_items')").fetchall()
        assert not connection.execute("SELECT name FROM sqlite_master WHERE name IN ('model_deployments','agent_definitions','runtime_selection','runtime_config_events')").fetchall()
        assert 'level_code' not in {row[1] for row in connection.execute('PRAGMA table_info(users)')}


def test_logistics_migration_preserves_existing_orders(tmp_path):
    project = Path(__file__).resolve().parents[1]
    database = tmp_path / 'logistics.db'
    env = dict(os.environ, DATABASE_URL='sqlite:///' + database.as_posix())
    def alembic(*args):
        result = subprocess.run([sys.executable, '-m', 'alembic', *args], cwd=project,
                                env=env, capture_output=True, text=True)
        assert result.returncode == 0, result.stderr
    alembic('upgrade', 'c07f1a9d2b64')
    with sqlite3.connect(database) as connection:
        connection.execute("INSERT INTO users (id, username, password_hash, nickname, phone, session_epoch) VALUES ('u', 'u', 'x', 'u', '', 0)")
        connection.execute("INSERT INTO demo_orders (id, user_id, product_name, amount, status, created_at_ms) VALUES ('o', 'u', 'product', '12', 'SHIPPED', 1)")
        connection.execute("INSERT INTO knowledge_faq (question, answer) VALUES ('existing question', 'existing answer')")
    alembic('upgrade', 'head')
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT amount, logistics_trace FROM demo_orders WHERE id='o'").fetchone() == ('12', None)
        assert connection.execute('SELECT question, answer, keywords, source, enabled, revision FROM knowledge_faq').fetchone() == ('existing question', 'existing answer', None, None, 1, 1)
        connection.execute("UPDATE demo_orders SET logistics_trace='delivered' WHERE id='o'")
    alembic('downgrade', 'c07f1a9d2b64')
    with sqlite3.connect(database) as connection:
        assert 'logistics_trace' not in {row[1] for row in connection.execute('PRAGMA table_info(demo_orders)')}
        assert connection.execute("SELECT amount FROM demo_orders WHERE id='o'").fetchone() == ('12',)
        assert connection.execute('SELECT question, answer FROM knowledge_faq').fetchone() == ('existing question', 'existing answer')
