"""Initial local admin login and empty menu bootstrap; business APIs are added separately."""
import hashlib
import time

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import update
from sqlalchemy.orm import Session

from .admin_captcha import CaptchaStore, TTL
from .admin_security import ROLE_PERMISSIONS, admin_from_token, authenticate, issue_admin_token
from .db import get_db
from .models import AdminAccount
from .security import passwords

router = APIRouter(prefix='/api')
captcha = CaptchaStore()


def result(data):
    return JSONResponse({'code': 0, 'message': 'success', 'data': data,
                         'timestamp': time.time_ns() // 1_000_000}, headers={'Cache-Control': 'no-store'})


def client_details(request: Request) -> tuple[str, str]:
    # Do not trust forwarded headers until a trusted reverse proxy is configured.
    ip = (request.client.host if request.client else 'unknown')[:128]
    ua = ' '.join(request.headers.get('user-agent', '').split())[:512]
    fingerprint = hashlib.sha256((ip + '\0' + ua).encode()).hexdigest()
    return ip, fingerprint


def current_admin(authorization: str = Header(default=''), db: Session = Depends(get_db)) -> AdminAccount:
    token = authorization.removeprefix('Bearer ').strip()
    if not token:
        raise HTTPException(401, '请先登录后台')
    return admin_from_token(db, token)


def require_permission(permission: str, message: str):
    def check(account: AdminAccount = Depends(current_admin)) -> AdminAccount:
        if permission not in ROLE_PERMISSIONS.get(account.role, ()):
            raise HTTPException(403, message)
        return account
    return check


class TrackPoint(BaseModel):
    x: int
    y: int
    t: int


class CaptchaVerification(BaseModel):
    challengeId: str = Field(min_length=1, max_length=100)
    placementX: int
    trajectory: list[TrackPoint] = Field(min_length=6, max_length=80)


class LoginInput(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=64)
    captchaProof: str = Field(min_length=1, max_length=256)
    rememberMe: bool = False


class ChangePasswordInput(BaseModel):
    oldPassword: str = Field(min_length=1, max_length=64)
    newPassword: str = Field(min_length=6, max_length=32)


@router.post('/auth/login-captcha/challenge')
def challenge(request: Request):
    ip, fingerprint = client_details(request)
    captcha.rate('issue', ip, 30, 120)
    return result(captcha.issue(fingerprint))


@router.post('/auth/login-captcha/verify')
def verify(data: CaptchaVerification, request: Request):
    ip, fingerprint = client_details(request)
    captcha.rate('verify', ip, 10, 120)
    proof = captcha.verify(data.challengeId, fingerprint, data.placementX,
                           [point.model_dump() for point in data.trajectory])
    return result({'proof': proof, 'ttlSeconds': TTL})


@router.post('/auth/login')
def login(data: LoginInput, request: Request, db: Session = Depends(get_db)):
    ip, fingerprint = client_details(request)
    captcha.rate('login', ip, 10, 300)
    captcha.consume(data.captchaProof, fingerprint)
    account = authenticate(db, data.username.strip(), data.password)
    if not account:
        raise HTTPException(401, '用户名或密码错误')
    return result({'token': issue_admin_token(account, data.rememberMe), 'nickname': account.nickname,
                   'forceChangePassword': False, 'approvalStatus': 'APPROVED', 'approvalRemark': None})


@router.get('/tenant/current-view')
def current_tenant_view(_account: AdminAccount = Depends(current_admin)):
    # 本地单租户部署：固定归属并生效于默认租户，不具备跨租户切换能力。
    return result({'userTenantId': 'default', 'effectiveTenantId': 'default',
                   'crossTenantAuthority': False})


@router.post('/auth/logout')
def logout(account: AdminAccount = Depends(current_admin), db: Session = Depends(get_db)):
    account.session_epoch += 1
    db.commit()
    return result(None)


@router.post('/auth/change-password')
def change_password(data: ChangePasswordInput, account: AdminAccount = Depends(current_admin),
                    db: Session = Depends(get_db)):
    if not data.oldPassword.strip() or not data.newPassword.strip():
        raise HTTPException(400, '密码不能为空')
    if not passwords.verify(data.oldPassword, account.password_hash):
        raise HTTPException(400, '原密码不正确')
    new_hash = passwords.hash(data.newPassword)
    updated = db.execute(
        update(AdminAccount)
        .where(AdminAccount.id == account.id, AdminAccount.enabled.is_(True),
               AdminAccount.session_epoch == account.session_epoch,
               AdminAccount.password_hash == account.password_hash)
        .values(password_hash=new_hash, session_epoch=AdminAccount.session_epoch + 1)
        .execution_options(synchronize_session=False)
    )
    if updated.rowcount != 1:
        db.rollback()
        raise HTTPException(401, '后台登录已失效')
    db.commit()
    return result(None)


@router.get('/auth/register-options')
def register_options():
    return result({'selfServiceEnabled': False, 'captchaRequired': False,
                   'emailCodeResendCooldownSeconds': 60, 'passwordResetEnabled': False})


@router.get('/auth/permissions')
def permissions(account: AdminAccount = Depends(current_admin)):
    return result(sorted(ROLE_PERMISSIONS.get(account.role, ())))


@router.get('/menu/routes')
def menu_routes(account: AdminAccount = Depends(current_admin)):
    permissions = ROLE_PERMISSIONS.get(account.role, ())
    groups = []
    if 'user-ticket:view' in permissions:
        child = {'id': 131, 'name': '用户工单', 'path': '/ticket/user-ticket', 'icon': 'Tickets',
                 'iconType': 'library', 'permCode': 'user-ticket', 'sort': 1, 'agentCode': None,
                 'capabilities': None, 'dynamic': False, 'children': []}
        after_sales = {'id': 132, 'name': '售后处理', 'path': '/ticket/after-sales', 'icon': 'RefreshLeft',
                       'iconType': 'library', 'permCode': 'after-sales', 'sort': 2, 'agentCode': None,
                       'capabilities': None, 'dynamic': False, 'children': []}
        orders = {'id': 133, 'name': '用户订单', 'path': '/ticket/user-order', 'icon': 'List',
                  'iconType': 'library', 'permCode': 'user-order', 'sort': 3, 'agentCode': None,
                  'capabilities': None, 'dynamic': False, 'children': []}
        children = [child, after_sales, orders]
        if 'csat:view' in permissions:
            children.append({'id': 134, 'name': '满意度分析', 'path': '/ops/csat', 'icon': 'DataAnalysis',
                             'iconType': 'library', 'permCode': 'csat', 'sort': 4, 'agentCode': None,
                             'capabilities': None, 'dynamic': False, 'children': []})
        if 'business-outcome:view' in permissions:
            children.append({'id': 135, 'name': '业务结果', 'path': '/ops/business-outcome', 'icon': 'TrendCharts',
                             'iconType': 'library', 'permCode': 'business-outcome', 'sort': 5, 'agentCode': None,
                             'capabilities': None, 'dynamic': False, 'children': []})
        groups.append({'id': 130, 'name': '客服运营', 'path': None, 'icon': 'Service',
                       'iconType': 'library', 'permCode': 'ticket', 'sort': 1, 'agentCode': None,
                       'capabilities': None, 'dynamic': False, 'children': children})
    if any(permission in permissions for permission in ('agent-call-stats:view', 'operation-log:view',
                                                        'ai-audit:view', 'semantic-cache:view',
                                                        'prompt-version:view', 'login-image:view', 'dict:view')):
        children = []
        if 'agent-call-stats:view' in permissions:
            children.append({'id': 141, 'name': '调用统计', 'path': '/system/agent-call-stats', 'icon': 'DataAnalysis',
                             'iconType': 'library', 'permCode': 'agent-call-stats', 'sort': 1, 'agentCode': None,
                             'capabilities': None, 'dynamic': False, 'children': []})
        if 'operation-log:view' in permissions:
            children.append({'id': 142, 'name': '操作日志', 'path': '/system/log', 'icon': 'Document',
                             'iconType': 'library', 'permCode': 'operation-log', 'sort': 2, 'agentCode': None,
                             'capabilities': None, 'dynamic': False, 'children': []})
        if 'ai-audit:view' in permissions:
            children.append({'id': 143, 'name': 'AI 审计', 'path': '/system/ai-audit', 'icon': 'View',
                             'iconType': 'library', 'permCode': 'ai-audit', 'sort': 3, 'agentCode': None,
                             'capabilities': None, 'dynamic': False, 'children': []})
        if 'semantic-cache:view' in permissions:
            children.append({'id': 144, 'name': '语义缓存', 'path': '/ops/semantic-cache', 'icon': 'Coin',
                             'iconType': 'library', 'permCode': 'semantic-cache', 'sort': 4, 'agentCode': None,
                             'capabilities': None, 'dynamic': False, 'children': []})
        if 'prompt-version:view' in permissions:
            children.append({'id': 145, 'name': 'Prompt 版本', 'path': '/ops/prompt-version', 'icon': 'Tickets',
                             'iconType': 'library', 'permCode': 'prompt-version', 'sort': 5, 'agentCode': None,
                             'capabilities': None, 'dynamic': False, 'children': []})
        if 'login-image:view' in permissions:
            children.append({'id': 146, 'name': '登录页图片', 'path': '/system/login-image', 'icon': 'Picture',
                             'iconType': 'library', 'permCode': 'login-image', 'sort': 6, 'agentCode': None,
                             'capabilities': None, 'dynamic': False, 'children': []})
        if 'dict:view' in permissions:
            children.append({'id': 147, 'name': '字典管理', 'path': '/system/dict', 'icon': 'Collection',
                             'iconType': 'library', 'permCode': 'dict', 'sort': 7, 'agentCode': None,
                             'capabilities': None, 'dynamic': False, 'children': []})
        groups.append({'id': 140, 'name': '系统', 'path': None, 'icon': 'Setting',
                       'iconType': 'library', 'permCode': 'system', 'sort': 2, 'agentCode': None,
                       'capabilities': None, 'dynamic': False, 'children': children})
    if 'local-faq:view' in permissions or 'knowledge-base:view' in permissions:
        children = []
        if 'local-faq:view' in permissions:
            children.append({'id': 151, 'name': '本地 FAQ', 'path': '/aiconfig/local-faq', 'icon': 'Document',
                             'iconType': 'library', 'permCode': 'local-faq', 'sort': 1, 'agentCode': None,
                             'capabilities': None, 'dynamic': False, 'children': []})
        if 'knowledge-base:view' in permissions:
            children.append({'id': 152, 'name': '知识库（本地同步）', 'path': '/aiconfig/managed-knowledge',
                             'icon': 'Collection', 'iconType': 'library', 'permCode': 'knowledge-base', 'sort': 2,
                             'agentCode': None, 'capabilities': None, 'dynamic': False, 'children': []})
        groups.append({'id': 150, 'name': '知识管理', 'path': None, 'icon': 'Collection',
                       'iconType': 'library', 'permCode': 'local-faq', 'sort': 3, 'agentCode': None,
                       'capabilities': None, 'dynamic': False, 'children': children})
    if 'eval:view' in permissions:
        groups.append({'id': 180, 'name': '运营治理', 'path': None, 'icon': 'DataAnalysis',
            'iconType': 'library', 'permCode': 'ops', 'sort': 4, 'agentCode': None, 'capabilities': None, 'dynamic': False,
            'children': [{'id': 181, 'name': '评测中心', 'path': '/ops/eval', 'icon': 'DataAnalysis',
                'iconType': 'library', 'permCode': 'eval', 'sort': 1, 'agentCode': None, 'capabilities': None, 'dynamic': False, 'children': []}]})
    if any(permission in permissions for permission in ('sensitive-word:view', 'sensitive-hit-log:view',
                                                        'rate-limit-rule:view', 'subject-quota:view')):
        children = []
        if 'sensitive-word:view' in permissions:
            children.append({'id': 161, 'name': '敏感词库', 'path': '/contentguard/sensitive-word',
                             'icon': 'Filter', 'iconType': 'library', 'permCode': 'sensitive-word', 'sort': 1,
                             'agentCode': None, 'capabilities': None, 'dynamic': False, 'children': []})
        if 'sensitive-hit-log:view' in permissions:
            children.append({'id': 162, 'name': '命中看板', 'path': '/contentguard/hit-log', 'icon': 'DataLine',
                             'iconType': 'library', 'permCode': 'sensitive-hit-log', 'sort': 2,
                             'agentCode': None, 'capabilities': None, 'dynamic': False, 'children': []})
        if 'rate-limit-rule:view' in permissions:
            children.append({'id': 163, 'name': '限流规则', 'path': '/contentguard/rate-limit',
                             'icon': 'Timer', 'iconType': 'library', 'permCode': 'rate-limit-rule', 'sort': 3,
                             'agentCode': None, 'capabilities': None, 'dynamic': False, 'children': []})
        if 'subject-quota:view' in permissions:
            children.append({'id': 164, 'name': '主体配额', 'path': '/contentguard/subject-quota',
                             'icon': 'Stopwatch', 'iconType': 'library', 'permCode': 'subject-quota', 'sort': 4,
                             'agentCode': None, 'capabilities': None, 'dynamic': False, 'children': []})
        groups.append({'id': 160, 'name': '内容风控', 'path': None, 'icon': 'Warning',
                       'iconType': 'library', 'permCode': 'contentguard', 'sort': 4, 'agentCode': None,
                       'capabilities': None, 'dynamic': False, 'children': children})
    if any(permission in permissions for permission in ('model:view', 'agent:view', 'mcp:view', 'system-tool:view', 'skill:view')):
        children = []
        for index, (kind, name, icon) in enumerate((('model', '模型管理', 'Connection'), ('agent', '智能体管理', 'Cpu'), ('mcp', 'MCP 工具', 'Connection'), ('system-tool', '系统工具', 'SetUp'), ('skill', 'Skill 管理', 'Notebook'))):
            if kind + ':view' in permissions:
                children.append({'id': 171 + index, 'name': name, 'path': '/aiconfig/' + kind,
                    'icon': icon, 'iconType': 'library', 'permCode': kind, 'sort': index + 1,
                    'agentCode': None, 'capabilities': None, 'dynamic': False, 'children': []})
        groups.append({'id': 170, 'name': '智能体构建', 'path': None, 'icon': 'Cpu', 'iconType': 'library',
            'permCode': 'aiconfig', 'sort': 5, 'agentCode': None, 'capabilities': None, 'dynamic': False, 'children': children})
    return result(groups)


@router.get('/menu/version')
def menu_version(_account: AdminAccount = Depends(current_admin)):
    return result(1)
