"""HTTP system tool: validate all DNS answers, connect to a checked IP, preserve Host/TLS SNI."""
import http.client
import ipaddress
import re
import socket
import ssl
import time
from urllib.parse import quote, urlencode, urlsplit, urlunsplit

from langchain_core.tools import StructuredTool, ToolException

from .config import settings

MAX_BODY = 256 * 1024
MAX_REQUEST = 64 * 1024
REGISTRY = {}


class HttpPolicyError(ToolException):
    """Raised before any network connection, so the caller can distinguish a rejected write."""


def host_matches(host, pattern):
    pattern = pattern.strip().lower().rstrip('.')
    if pattern.startswith('*.'):
        suffix = pattern[1:]
        return host.endswith(suffix) and host != suffix[1:]
    return host == pattern


def target(url):
    if len(url) > 4096 or any(ord(char) < 33 for char in url) or '\\' in url:
        raise HttpPolicyError('HTTP 目标地址格式无效')
    try:
        parts = urlsplit(url)
        if parts.scheme not in ('http','https') or not parts.hostname or parts.username is not None or parts.password is not None or parts.fragment:
            raise ValueError()
        host = parts.hostname.encode('idna').decode('ascii').lower().rstrip('.')
        port = parts.port or (443 if parts.scheme == 'https' else 80)
        if not host or not 1 <= port <= 65535 or '%' in host:
            raise ValueError()
        allowlist = [value.strip().lower() for value in settings.system_tool_http_allowed_hosts.split(',') if value.strip()]
        explicit = bool(allowlist) and any(host_matches(host, value) for value in allowlist)
        if allowlist and not explicit:
            raise HttpPolicyError('HTTP 目标不在允许主机名单内')
        addresses = list(dict.fromkeys(item[4][0] for item in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)))
        if not addresses or len(addresses)>8:
            raise ValueError()
        for address in addresses:
            ip = ipaddress.ip_address(address)
            if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
                ip = ip.ipv4_mapped
            if (ip.is_link_local or ip.is_multicast or ip.is_unspecified or (ip.is_reserved and not ip.is_loopback)
                    or (not ip.is_global and not (explicit and (ip.is_private or ip.is_loopback)))):
                raise HttpPolicyError('HTTP 目标地址被网络策略阻止')
        authority = '[' + host + ']' if ':' in host else host
        if parts.port:
            authority += ':' + str(port)
        path = quote(parts.path or '/', safe="/%:@!$&'()*+,;=-._~")
        query = quote(parts.query, safe="%/?@!$&'()*+,;=:-._~")
        normalized = urlunsplit((parts.scheme, authority, path, query, ''))
        return normalized, parts.scheme, host, port, authority, path + ('?' + query if query else ''), addresses
    except (ValueError, UnicodeError, OSError):
        raise HttpPolicyError('HTTP 目标地址无效或解析失败') from None


class PinnedConnection(http.client.HTTPConnection):
    def __init__(self, host, port, addresses, secure):
        super().__init__(host, port, timeout=2)
        self.addresses, self.secure = addresses, secure

    def connect(self):
        error = None
        for address in self.addresses:
            try:
                # Address is a numeric, already validated IP, never the original hostname.
                self.sock = socket.create_connection((address,self.port), timeout=2)
                if self.secure:
                    self.sock = ssl.create_default_context().wrap_socket(self.sock, server_hostname=self.host)
                return
            except OSError as caught:
                error = caught
                self.close()
        raise error or OSError('no destination')


def request(method, url, header=None, body=None, form=None):
    normalized, scheme, host, port, authority, path, addresses = target(url)
    headers = {}
    forbidden = {'host','content-length','connection','transfer-encoding','proxy-authorization','proxy-connection','upgrade','te','trailer','expect'}
    for name, value in (header or {}).items():
        if (len(headers) >= 40 or not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+",name)
                or name.lower() in forbidden or len(value)>4096 or any(ord(char)<32 or ord(char)>255 for char in value)):
            raise HttpPolicyError('HTTP 请求头无效或包含受保护的头')
        if name.lower() in {key.lower() for key in headers}:
            raise HttpPolicyError('HTTP 请求头不能重复')
        headers[name] = value
    raw = body.encode('utf-8') if body is not None else None
    content_type = None
    if form is not None:
        if len(form) > 100:
            raise HttpPolicyError('HTTP 表单字段过多')
        raw = urlencode(form).encode('utf-8')
        content_type = 'application/x-www-form-urlencoded'
    elif body is not None:
        content_type = 'application/json'
    if raw is not None and len(raw) > MAX_REQUEST:
        raise HttpPolicyError('HTTP 请求正文过大')
    headers = {key:value for key,value in headers.items() if key.lower() not in ('accept-encoding','content-type')}
    headers.update({'Host':authority, 'Accept-Encoding':'identity', 'Connection':'close'})
    if content_type:
        headers['Content-Type'] = content_type
    started = time.monotonic()
    connection = PinnedConnection(host,port,addresses,scheme=='https')
    try:
        connection.connect()
        transport_socket = connection.sock
        transport_socket.settimeout(max(0.1,30-(time.monotonic()-started)))
        connection.request(method,path,body=raw,headers=headers)
        response = connection.getresponse()
        chunks, total = [], 0
        while total <= MAX_BODY:
            if response.isclosed():
                break
            remaining = 30-(time.monotonic()-started)
            if remaining <= 0:
                raise TimeoutError()
            # The HTTP response may detach the socket from HTTPConnection on Connection: close.
            transport_socket.settimeout(remaining)
            chunk = response.read1(min(8192, MAX_BODY+1-total))
            if not chunk:
                break
            total += len(chunk); chunks.append(chunk)
        raw_response = b''.join(chunks)
        encoding = response.headers.get_content_charset() or 'utf-8'
        try:
            text = raw_response[:MAX_BODY].decode(encoding,errors='replace')
        except LookupError:
            text = raw_response[:MAX_BODY].decode('utf-8',errors='replace')
        return {'url':normalized,'method':method,'statusCode':response.status,'body':text,
            'location':response.getheader('Location'),'error':None,'truncated':total>MAX_BODY}
    except (OSError, http.client.HTTPException):
        # A write may have reached the remote endpoint. Never retry automatically.
        return {'url':normalized,'method':method,'statusCode':None,'body':None,'location':None,
            'error':'请求结果待核实，请勿直接重复写入' if method!='GET' else 'HTTP 请求失败或超时'}
    finally:
        connection.close()


def operation(function):
    REGISTRY[function.__name__] = StructuredTool.from_function(function)
    return function


@operation
def http_get(url: str, header: dict[str,str] | None = None) -> dict:
    """发送一次受网络策略限制的 HTTP GET；返回状态、正文及 Location，不自动跟随重定向。"""
    return request('GET',url,header)


@operation
def http_delete(url: str, header: dict[str,str] | None = None) -> dict:
    """仅按用户明确要求发送 HTTP DELETE；可能改变远端数据，无自动重试，不能声称执行平台退款。"""
    return request('DELETE',url,header)


@operation
def http_post(url: str, body: str, header: dict[str,str] | None = None) -> dict:
    """仅按用户明确要求发送 HTTP POST JSON 正文；可能改变远端数据，不自动重试。"""
    return request('POST',url,header,body)


@operation
def http_put(url: str, body: str, header: dict[str,str] | None = None) -> dict:
    """仅按用户明确要求发送 HTTP PUT JSON 正文；可能改变远端数据，不自动重试。"""
    return request('PUT',url,header,body)


@operation
def http_post_form(url: str, params: dict[str,str | int | float | bool], header: dict[str,str] | None = None) -> dict:
    """仅按用户明确要求发送 URL 编码的 HTTP POST 表单；不自动重试或跟随重定向。"""
    return request('POST',url,header,form=params)
