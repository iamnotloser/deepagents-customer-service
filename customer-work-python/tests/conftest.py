"""Always establish test isolation before importing any application or test modules."""
from sqlalchemy import event
from sqlalchemy.engine import Engine

from isolation_support import configure_test_environment

configure_test_environment()


@event.listens_for(Engine, 'before_cursor_execute')
def reject_non_sqlite_test_connection(connection, cursor, statement, parameters, context, executemany):
    if connection.dialect.name != 'sqlite':
        raise RuntimeError('Unit tests cannot execute SQL against a non-SQLite database; use an isolated integration script')
