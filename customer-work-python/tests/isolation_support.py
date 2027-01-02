"""Configure tests before app imports and refuse destructive access to any other database."""
import os
from pathlib import Path
import sys
import tempfile

_root = None
_url = None


def configure_test_environment():
    global _root, _url
    if _root is None:
        _root = Path(tempfile.mkdtemp(prefix='customer-work-test-')).resolve()
        _url = 'sqlite:///' + (_root / 'test.db').as_posix()
    loaded = sys.modules.get('app.config')
    if loaded is not None and loaded.settings.database_url != _url:
        raise RuntimeError('Refusing tests: application configuration was loaded before test isolation')
    os.environ.update(DATABASE_URL=_url, JWT_SECRET='test-only-secret-for-isolated-test-process-1234567890',
        SUPPORT_TOKEN='test-support-token-with-at-least-32-characters',
        MODEL_NAME='isolated-test-model',MODEL_BASE_URL='https://api.example.test/v1',MODEL_API_KEY='synthetic-test-model-key',
        MODEL_CONFIG_ENCRYPTION_KEY='',MODEL_CONFIG_KEY_FILE=str(_root/'secrets'/'model.key'),
        MODEL_ALLOW_PRIVATE_NETWORK='false',MCP_ALLOW_PRIVATE_NETWORK='false',SYSTEM_TOOL_HTTP_ALLOWED_HOSTS='',
        KNOWLEDGE_EMBEDDING_ENABLED='false',KNOWLEDGE_EMBEDDING_BASE_URL='',KNOWLEDGE_EMBEDDING_API_KEY='',
        KNOWLEDGE_EMBEDDING_MODEL='',KNOWLEDGE_EMBEDDING_DIMENSIONS='1024',KNOWLEDGE_EMBEDDING_ALLOW_PRIVATE_NETWORK='false')
    for key, folder in [('ATTACHMENT_DIR','attachments'),('AVATAR_DIR','avatars'),('LOGIN_IMAGE_DIR','login-images'),('SKILL_STORAGE_DIR','skills')]:
        os.environ[key] = str(_root / folder)
    return _url


def require_isolated_engine(engine):
    if _root is None or engine.dialect.name != 'sqlite' or not engine.url.database:
        raise RuntimeError('Refusing database cleanup: target is not this process isolated SQLite database')
    database = Path(engine.url.database).resolve()
    if not database.is_relative_to(_root) or database != _root / 'test.db':
        raise RuntimeError('Refusing database cleanup: target path is outside this test run')
