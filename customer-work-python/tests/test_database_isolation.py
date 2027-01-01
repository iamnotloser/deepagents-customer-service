import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest
from sqlalchemy.engine import make_url

from isolation_support import configure_test_environment, require_isolated_engine


def test_cleanup_refuses_mysql_and_other_sqlite_files_before_ddl(tmp_path):
    for url, dialect in [('mysql+pymysql://test@127.0.0.1/development','mysql'),('sqlite:///'+(tmp_path/'other.db').as_posix(),'sqlite')]:
        fake = SimpleNamespace(url=make_url(url),dialect=SimpleNamespace(name=dialect))
        with pytest.raises(RuntimeError,match='Refusing database cleanup'):
            require_isolated_engine(fake)
    from app.db import engine
    require_isolated_engine(engine)
    assert engine.dialect.name == 'sqlite'


def test_preloaded_non_test_configuration_fails_without_connecting():
    project = Path(__file__).resolve().parents[1]
    code = ('import sys; from app import config; sys.path.insert(0,' + repr(str(project/'tests'))
        + '); from isolation_support import configure_test_environment; configure_test_environment()')
    env = dict(os.environ,DATABASE_URL='mysql+pymysql://synthetic@127.0.0.1/unreachable-do-not-connect')
    result = subprocess.run([sys.executable,'-c',code],cwd=project,env=env,capture_output=True,text=True)
    assert result.returncode != 0
    assert 'configuration was loaded before test isolation' in result.stderr
    assert 'OperationalError' not in result.stderr


def test_http_import_before_customer_fixture_keeps_one_isolated_database():
    project = Path(__file__).resolve().parents[1]
    code = ('import sys; sys.path.insert(0,' + repr(str(project/'tests')) + '); import conftest; '
        'from app import model_endpoints; import test_customer_flow; from app.db import engine; '
        'from isolation_support import require_isolated_engine; require_isolated_engine(engine); print(engine.dialect.name)')
    result = subprocess.run([sys.executable,'-c',code],cwd=project,env=os.environ,capture_output=True,text=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == 'sqlite'
