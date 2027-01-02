"""Operator identity primitives; HTTP login is not enabled until its safeguards are implemented."""
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import settings
from .models import AdminAccount
from .security import passwords

ADMIN_AUDIENCE = 'customer-work-admin'
AGENT_WS_AUDIENCE = 'customer-work-agent-ws'
ROLE_PERMISSIONS = {
    'ADMIN': frozenset({'admin:manage', 'ticket:read', 'ticket:write', 'refund:read', 'refund:decide',
                        'user-ticket:view', 'user-ticket:claim', 'user-ticket:reply', 'user-ticket:edit',
                        'user-ticket:transfer', 'user-ticket:resolve', 'user-ticket:close',
                        'after-sales:view', 'after-sales:approve', 'after-sales:handle', 'user-order:view', 'user-order:edit', 'csat:view',
                        'agent-call-stats:view', 'agent-call-stats:delete', 'operation-log:view', 'ai-audit:view',
                        'business-outcome:view', 'semantic-cache:view', 'semantic-cache:evict',
                        'local-faq:view', 'local-faq:edit', 'knowledge-base:view', 'knowledge-base:edit',
                        'knowledge-base:source-sync', 'prompt-version:view',
                        'sensitive-word:view', 'sensitive-word:add', 'sensitive-word:edit',
                        'sensitive-word:delete', 'sensitive-hit-log:view',
                        'rate-limit-rule:view', 'rate-limit-rule:add', 'rate-limit-rule:edit',
                        'rate-limit-rule:delete', 'subject-quota:view', 'subject-quota:level-edit',
                        'subject-quota:user-edit', 'login-image:view', 'login-image:add',
                        'login-image:edit', 'login-image:delete', 'model:view', 'model:edit', 'agent:view', 'agent:edit', 'python-runtime-config:view', 'mcp:view', 'mcp:edit', 'system-tool:view', 'system-tool:edit',
                        'skill:view', 'skill:add', 'skill:edit', 'skill:delete', 'skill:export',
                        'dict:view', 'dict:add', 'dict:edit', 'dict:delete', 'eval:view', 'eval:dataset-edit', 'eval:dataset-review', 'python-eval-datasets:view'}),
    'AGENT': frozenset({'ticket:read', 'ticket:write', 'refund:read', 'user-ticket:view',
                        'user-ticket:claim', 'user-ticket:reply', 'user-ticket:edit',
                        'user-ticket:transfer', 'user-ticket:resolve', 'after-sales:view', 'user-order:view'}),
}
_DUMMY_PASSWORD_HASH = passwords.hash('not-a-real-account-password')


def authenticate(db: Session, username: str, password: str) -> AdminAccount | None:
    account = db.scalar(select(AdminAccount).where(AdminAccount.username == username))
    verified = passwords.verify(password, account.password_hash if account else _DUMMY_PASSWORD_HASH)
    if not verified or not account or not account.enabled or account.role not in ROLE_PERMISSIONS:
        return None
    return account


def issue_admin_token(account: AdminAccount, remember: bool = False) -> str:
    if len(settings.jwt_secret) < 32:
        raise RuntimeError('JWT_SECRET must contain at least 32 characters')
    if not account.enabled or account.role not in ROLE_PERMISSIONS:
        raise ValueError('account is not eligible for a session')
    return jwt.encode({'sub': account.id, 'epoch': account.session_epoch, 'aud': ADMIN_AUDIENCE,
                       'exp': datetime.now(timezone.utc) + (timedelta(days=7) if remember else timedelta(hours=8))},
                      settings.jwt_secret, algorithm='HS256')


def admin_from_token(db: Session, token: str) -> AdminAccount:
    try:
        claims = jwt.decode(token, settings.jwt_secret, algorithms=['HS256'], audience=ADMIN_AUDIENCE,
                            options={'require': ['sub', 'epoch', 'aud', 'exp']})
        account = db.get(AdminAccount, claims['sub'])
        if not account or not account.enabled or account.session_epoch != claims['epoch'] or account.role not in ROLE_PERMISSIONS:
            raise ValueError('invalid account')
        return account
    except (jwt.InvalidTokenError, ValueError, KeyError):
        raise HTTPException(401, '后台登录已失效') from None


def has_permission(account: AdminAccount, permission: str) -> bool:
    return permission in ROLE_PERMISSIONS.get(account.role, frozenset())


def issue_agent_ws_token(account: AdminAccount) -> tuple[str, int]:
    if not account.enabled or not has_permission(account, 'user-ticket:view'):
        raise HTTPException(403, '没有工单查看权限')
    expires = datetime.now(timezone.utc) + timedelta(minutes=5)
    token = jwt.encode({'sub': account.id, 'epoch': account.session_epoch, 'aud': AGENT_WS_AUDIENCE,
                        'exp': expires}, settings.jwt_secret, algorithm='HS256')
    return token, int(expires.timestamp() * 1000)


def agent_from_ws_token(db: Session, token: str) -> AdminAccount:
    try:
        claims = jwt.decode(token, settings.jwt_secret, algorithms=['HS256'], audience=AGENT_WS_AUDIENCE,
                            options={'require': ['sub', 'epoch', 'aud', 'exp']})
        account = db.get(AdminAccount, claims['sub'])
        if not account or not account.enabled or account.session_epoch != claims['epoch'] or not has_permission(account, 'user-ticket:view'):
            raise ValueError('invalid agent')
        return account
    except (jwt.InvalidTokenError, ValueError, KeyError):
        raise HTTPException(401, '坐席连接凭证无效') from None
