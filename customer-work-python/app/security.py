from datetime import datetime, timedelta, timezone
from secrets import compare_digest

import jwt
from fastapi import Depends, Header, HTTPException, Request
from pwdlib import PasswordHash
from sqlalchemy.orm import Session

from .config import settings
from .db import get_db
from .models import User

passwords = PasswordHash.recommended()


def require_support(x_support_token: str = Header(default='')):
    if len(settings.support_token) < 32 or not compare_digest(x_support_token, settings.support_token):
        raise HTTPException(401, '坐席凭证无效')

def issue_token(user: User) -> tuple[str, int]:
    if len(settings.jwt_secret) < 32:
        raise RuntimeError('JWT_SECRET must contain at least 32 characters')
    expires = datetime.now(timezone.utc) + timedelta(hours=24)
    token = jwt.encode({'sub': user.id, 'epoch': user.session_epoch, 'exp': expires}, settings.jwt_secret, algorithm='HS256')
    return token, int(expires.timestamp() * 1000)


def user_from_token(db: Session, token: str) -> User:
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=['HS256'], options={'require': ['sub', 'epoch', 'exp']})
        user = db.get(User, payload['sub'])
        if user is None or user.session_epoch != payload['epoch']:
            raise ValueError('revoked')
        return user
    except (jwt.InvalidTokenError, ValueError, KeyError):
        raise HTTPException(status_code=401, detail='登录已失效，请重新登录') from None


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    header = request.headers.get('Authorization', '')
    if not header.startswith('Bearer '):
        raise HTTPException(status_code=401, detail='请先登录')
    return user_from_token(db, header[7:])
