"""Initial local admin login and empty menu bootstrap; business APIs are added separately."""
import hashlib
import time

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .admin_captcha import CaptchaStore, TTL
from .admin_security import admin_from_token, authenticate, has_permission, issue_admin_token
from .db import get_db
from .models import AdminAccount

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


@router.post('/auth/logout')
def logout(account: AdminAccount = Depends(current_admin), db: Session = Depends(get_db)):
    account.session_epoch += 1
    db.commit()
    return result(None)


@router.get('/auth/register-options')
def register_options():
    return result({'selfServiceEnabled': False, 'captchaRequired': False,
                   'emailCodeResendCooldownSeconds': 60, 'passwordResetEnabled': False})


@router.get('/auth/permissions')
def permissions(account: AdminAccount = Depends(current_admin)):
    names = ('admin:manage', 'ticket:read', 'ticket:write', 'refund:read', 'refund:decide')
    return result([name for name in names if has_permission(account, name)])


@router.get('/menu/routes')
def menu_routes(_account: AdminAccount = Depends(current_admin)):
    # Do not advertise unsupported pages; populated as their Python APIs are integrated.
    return result([])


@router.get('/menu/version')
def menu_version(_account: AdminAccount = Depends(current_admin)):
    return result(1)
