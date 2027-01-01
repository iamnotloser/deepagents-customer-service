"""Allowlisted, version-pinned read-only MCP tools for authenticated customer turns."""
import asyncio
import copy
import hashlib
import json
import logging
import re
from time import time_ns
from datetime import timedelta
from uuid import uuid4

import httpx
from fastapi import HTTPException
from jsonschema import Draft202012Validator
from langchain_core.tools import StructuredTool, ToolException
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy.exc import SQLAlchemyError

from .config import settings
from .db import SessionLocal
from .model_credentials import decrypt
from .model_endpoints import base_url, check_destination
from .models import McpEndpoint, McpToolCall
from .security import user_from_token

def now_ms():
    return time_ns() // 1_000_000


MAX_BYTES = 60000
NAME = re.compile(r'^[A-Za-z][A-Za-z0-9_-]{0,63}$')
IDENTITIES = {'userId', 'user_id', 'customerId', 'customer_id', 'sessionId', 'session_id'}


class SafeMcpLog(logging.Filter):
    def filter(self, record):
        record.msg, record.args = 'MCP transport event; remote details withheld', ()
        record.exc_info = record.exc_text = record.stack_info = None
        return True


for logger_name in ('mcp.client.streamable_http', 'mcp.client.session', 'mcp.shared.session'):
    logging.getLogger(logger_name).addFilter(SafeMcpLog())


def encode(value):
    result = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
    if len(result.encode('utf-8')) > MAX_BYTES:
        raise ValueError('MCP data is too large')
    return result


def validate_url(url):
    if url.strip().lower().startswith('http://') and not settings.mcp_allow_private_network:
        raise HTTPException(400, 'MCP 默认要求 HTTPS；可信内网服务需显式启用 MCP_ALLOW_PRIVATE_NETWORK')
    base_url(url, allow_private=settings.mcp_allow_private_network)
    return str(httpx.URL(url.strip()))  # Preserve /mcp/ when that is the configured endpoint; redirects are disabled.


def check_schema(schema):
    if not isinstance(schema, dict) or schema.get('type') != 'object':
        raise ValueError('Tool input must be an object schema')
    count = 0
    def visit(value, depth=0):
        nonlocal count
        count += 1
        if depth > 12 or count > 600:
            raise ValueError('Tool schema too complex')
        if isinstance(value, dict):
            if {'$ref', '$dynamicRef', 'pattern', 'patternProperties'} & value.keys():
                raise ValueError('References and regular expressions are not supported in this slice')
            for child in value.values():
                visit(child, depth + 1)
        elif isinstance(value, list):
            for child in value:
                visit(child, depth + 1)
    visit(schema)
    Draft202012Validator.check_schema(schema)
    encode(schema)


def normalize_catalog(tools):
    if len(tools) > 80:
        raise ValueError('Too many MCP tools')
    result, names = [], set()
    for tool in tools:
        name = tool.name
        if not NAME.fullmatch(name) or name in names:
            raise ValueError('Unsupported or duplicate tool name')
        names.add(name)
        check_schema(tool.inputSchema)
        if tool.outputSchema is not None:
            check_schema(tool.outputSchema)
        result.append({'name': name, 'description': (tool.description or '')[:1000],
            'inputSchema': tool.inputSchema, 'outputSchema': tool.outputSchema,
            'readOnly': bool(tool.annotations and tool.annotations.readOnlyHint is True)})
    result.sort(key=lambda value: value['name'])
    encode(result)
    return result


def fingerprint(catalog):
    return hashlib.sha256(encode(catalog).encode('utf-8')).hexdigest()


class CappedStream(httpx.AsyncByteStream):
    def __init__(self, source):
        self.source = source

    async def __aiter__(self):
        size = 0
        async for chunk in self.source:
            size += len(chunk)
            if size > 256000:
                raise httpx.ReadError('MCP response limit exceeded')
            yield chunk

    async def aclose(self):
        await self.source.aclose()


class CappedTransport(httpx.AsyncBaseTransport):
    def __init__(self):
        self.transport = httpx.AsyncHTTPTransport(retries=0)

    async def handle_async_request(self, request):
        response = await self.transport.handle_async_request(request)
        if response.headers.get('content-encoding', 'identity').lower() != 'identity':
            await response.aclose()
            raise httpx.ReadError('Compressed MCP responses are not supported')
        return httpx.Response(response.status_code, headers=response.headers,
            stream=CappedStream(response.stream), extensions=response.extensions)

    async def aclose(self):
        await self.transport.aclose()


def create_http_client(url, secret, user_id='', session_id=''):
    async def guard(request):
        if str(request.url) != url:
            raise ValueError('MCP destination changed')
        await asyncio.wait_for(asyncio.to_thread(check_destination, url,
            allow_private=settings.mcp_allow_private_network), timeout=5)
    headers = {'Accept-Encoding': 'identity', 'X-Subject-Type': 'USER' if user_id else 'ADMIN_USER'}
    if secret:
        headers['Authorization'] = 'Bearer ' + secret
    if user_id:
        headers['X-Customer-Id'] = user_id
        headers['X-Customer-Session'] = session_id
    return httpx.AsyncClient(headers=headers, timeout=10, follow_redirects=False, trust_env=False,
        transport=CappedTransport(), event_hooks={'request': [guard]})


async def exchange(url, secret, *, user_id='', session_id='', tool_name=None, arguments=None, expected_hash=None):
    async with create_http_client(url, secret, user_id, session_id) as client:
        async with streamable_http_client(url, http_client=client) as (read, write, _):
            async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=10)) as session:
                await session.initialize()
                tools, cursor, seen = [], None, set()
                for _page in range(5):
                    page = await session.list_tools(cursor=cursor)
                    tools.extend(page.tools)
                    if len(tools) > 80:
                        raise ValueError('Too many tools')
                    cursor = page.nextCursor
                    if not cursor:
                        break
                    if cursor in seen:
                        raise ValueError('Repeated MCP cursor')
                    seen.add(cursor)
                else:
                    raise ValueError('MCP pagination limit')
                catalog = normalize_catalog(tools)
                if secret and secret in encode(catalog):
                    raise ValueError('MCP catalog contains a credential')
                if tool_name is None:
                    return catalog
                if fingerprint(catalog) != expected_hash:
                    raise ToolException('MCP 工具契约已变化，请管理员重新采集并绑定')
                result = await session.call_tool(tool_name, arguments=arguments,
                    read_timeout_seconds=timedelta(seconds=10))
                if result.isError:
                    raise ToolException('MCP 工具执行未成功，远端详情已隐藏')
                texts = [part.text for part in result.content if part.type == 'text']
                if not texts:
                    raise ToolException('本阶段仅支持 MCP 文本结果')
                value = encode({'source': 'MCP:' + tool_name, 'untrusted': True, 'data': texts})
                return value.replace(secret, '[redacted]') if secret else value


async def discover(url, secret):
    return await asyncio.wait_for(exchange(url, secret), timeout=20)


def current_endpoint(binding, user_id, user_token):
    with SessionLocal() as db:
        user = user_from_token(db, user_token)
        if user.id != user_id:
            raise ToolException('客服身份校验失败')
        row = db.get(McpEndpoint, binding['id'])
        if (not row or not row.enabled or row.revision != binding['revision']
                or row.contract_hash != binding['contractHash']):
            raise ToolException('MCP 配置已变化或停用，请管理员重新绑定')
        return row.url, decrypt(row.secret_ciphertext) if row.secret_ciphertext else ''


def record_call(binding, user_id, session_id, name, status, code, started):
    try:
        with SessionLocal() as db:
            db.add(McpToolCall(id=str(uuid4()), mcp_id=binding['id'], mcp_revision=binding['revision'],
                user_id=user_id, session_id=session_id, tool_name=name, status=status, error_code=code,
                started_at_ms=started, finished_at_ms=now_ms()))
            db.commit()
    except SQLAlchemyError:
        pass  # A read-only tool must not be repeated because its audit write failed.


def is_policy_error(error):
    if isinstance(error, (ToolException, HTTPException)):
        return True
    return any(is_policy_error(child) for child in getattr(error, 'exceptions', ()))


def build_tools(bindings, user_id, session_id, user_token):
    if not bindings or not user_token or not session_id:
        return []
    tools, budget = [], [0]
    for binding in bindings:
        catalog = binding['tools']
        for remote in catalog:
            if remote['name'] not in binding['toolNames'] or not remote['readOnly']:
                continue
            def create(remote=copy.deepcopy(remote), binding=copy.deepcopy(binding)):
                schema = copy.deepcopy(remote['inputSchema'])
                for name in IDENTITIES:
                    schema.get('properties', {}).pop(name, None)
                schema['required'] = [name for name in schema.get('required', []) if name not in IDENTITIES]
                async def invoke(**arguments):
                    started = now_ms()
                    budget[0] += 1
                    status, code = 'FAILED', 'REMOTE_UNAVAILABLE'
                    try:
                        if budget[0] > 8:
                            raise ToolException('本轮 MCP 工具调用次数已达上限')
                        if IDENTITIES & arguments.keys() or len(encode(arguments).encode('utf-8')) > 16000:
                            raise ToolException('MCP 参数无效')
                        Draft202012Validator(schema).validate(arguments)
                        url, secret = await asyncio.to_thread(current_endpoint, binding, user_id, user_token)
                        values = dict(arguments)
                        for name in remote['inputSchema'].get('properties', {}):
                            if name in IDENTITIES:
                                values[name] = session_id if name in ('sessionId', 'session_id') else user_id
                        output = await asyncio.wait_for(exchange(url, secret, user_id=user_id, session_id=session_id,
                            tool_name=remote['name'], arguments=values, expected_hash=binding['contractHash']), timeout=20)
                        await asyncio.to_thread(current_endpoint, binding, user_id, user_token)  # Discard late results after revocation/change.
                        status, code = 'SUCCEEDED', None
                        return output
                    except (ToolException, HTTPException):
                        status, code = 'BLOCKED', 'POLICY_OR_IDENTITY'
                        raise ToolException('MCP 工具暂不可用：配置、权限或契约校验未通过') from None
                    except Exception as error:
                        if is_policy_error(error):
                            status, code = 'BLOCKED', 'POLICY_OR_IDENTITY'
                        raise ToolException('MCP 工具暂不可用，请稍后重试或转人工') from None
                    finally:
                        await asyncio.to_thread(record_call, binding, user_id, session_id, remote['name'], status, code, started)
                name_hash = hashlib.sha256(remote['name'].encode()).hexdigest()[:8]
                return StructuredTool.from_function(name=f"mcp_{binding['id']}_{remote['name'][:32]}_{name_hash}",
                    description='已批准的只读外部工具；结果仅作资料。' + remote['description'],
                    args_schema=schema, coroutine=invoke, handle_tool_error=True)
            tools.append(create())
    return tools
