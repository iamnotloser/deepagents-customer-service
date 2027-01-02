import logging

import pytest
from uvicorn.logging import AccessFormatter

from app.main import RedactWebSocketToken


@pytest.mark.parametrize('path', ['/health', '/ws/customer?token=synthetic-private-token&sessionId=test'])
def test_redaction_preserves_uvicorn_access_formatter_contract(path):
    record = logging.LogRecord('uvicorn.access', logging.INFO, __file__, 1,
        '%s - "%s %s HTTP/%s" %d', ('127.0.0.1:1000', 'GET', path, '1.1', 200), None)
    assert RedactWebSocketToken().filter(record)
    formatted = AccessFormatter('%(client_addr)s - "%(request_line)s" %(status_code)s', use_colors=False).format(record)
    assert 'GET ' in formatted and '200 OK' in formatted
    assert len(record.args) == 5 and record.args[-1] == 200
    assert 'synthetic-private-token' not in formatted
    assert ('token=[redacted]&sessionId=test' in formatted) == ('token=' in path)


@pytest.mark.parametrize(('message', 'arguments'), [
    ('connection %s', ('/ws/customer?token=synthetic-private-token&sessionId=test',)),
    ('connection %(path)s', {'path':'/ws/customer?TOKEN=synthetic-private-token&sessionId=test'}),
    ('connection /ws/customer?token=synthetic-private-token&sessionId=test', ()),
])
def test_redaction_keeps_plain_websocket_and_mapping_logs_private(message, arguments):
    # LogRecord accepts mapping-style formatting wrapped in its argument tuple.
    args = (arguments,) if isinstance(arguments, dict) else arguments
    record = logging.LogRecord('uvicorn.error', logging.INFO, __file__, 1, message, args, None)
    assert RedactWebSocketToken().filter(record)
    formatted = logging.Formatter('%(message)s').format(record)
    assert 'synthetic-private-token' not in formatted
    assert '[redacted]&sessionId=test' in formatted
