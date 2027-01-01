"""Validation for administrator-configured OpenAI-compatible endpoints."""
import ipaddress
import re
import socket
from urllib.parse import urlsplit
from fastapi import HTTPException
from .config import settings


def base_url(value: str) -> str:
    value = value.strip().rstrip('/')
    try:
        parsed = urlsplit(value)
        valid = parsed.hostname and parsed.port != 0 and parsed.username is None and parsed.password is None
    except ValueError:
        valid = False
        parsed = None
    if (not valid or parsed is None or parsed.scheme not in ('https', 'http')
            or parsed.query or parsed.fragment or re.search(r'[\s\\]', value)):
        raise HTTPException(400, '请填写有效的 API Base URL，不包含认证信息、查询参数或片段')
    if parsed.scheme == 'http' and not settings.model_allow_private_network:
        raise HTTPException(400, '默认要求 HTTPS；自建内网接口需显式启用 MODEL_ALLOW_PRIVATE_NETWORK')
    return value


def check_destination(url: str):
    """Defense in depth for privileged outbound calls; production also needs egress policy."""
    parsed = urlsplit(base_url(url))
    if settings.model_allow_private_network:
        return
    try:
        addresses = socket.getaddrinfo(parsed.hostname, parsed.port or 443, type=socket.SOCK_STREAM)
        if not addresses or any(not ipaddress.ip_address(address[4][0]).is_global for address in addresses):
            raise ValueError()
    except (OSError, ValueError):
        raise HTTPException(400, '模型地址不可解析或指向受限网络，请检查接口地址与出站网络配置') from None
