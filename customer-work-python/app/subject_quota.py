"""主体级速率配额：等级维护、滚动窗口判定、超限命中与运行时入口。"""
import hashlib
import logging
import re
import threading
import time
from dataclasses import dataclass

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from .admin import require_permission, result
from .admin_security import admin_from_token
from .config import settings
from .db import SessionLocal, get_db
from .models import AdminAccount, SubjectQuotaHit, SubjectQuotaLevel, User
from .security import user_from_token

logger = logging.getLogger(__name__)

router = APIRouter(prefix='/api/subject-quota')
SUBJECT_TYPES = ('USER', 'ADMIN_USER', 'IP', 'API_KEY')
EXCEED_ACTIONS = ('BLOCK', 'WARN')
LIMIT_KINDS = ('TOKEN', 'REQUEST')
TENANT_ID = 'default'
DEFAULT_WINDOW_SECONDS = 1800
DEFAULT_USER_LEVEL = 'free'
DEFAULT_ADMIN_LEVEL = 'admin-default'
ANONYMOUS_LEVEL = 'anonymous'
API_KEY_LEVEL = 'api-key'
LEVEL_CACHE_TTL_SECONDS = 60.0
BINDING_CACHE_TTL_SECONDS = 60.0
BINDING_CACHE_MAX_SIZE = 10_000
HIT_MAX_LIMIT = 500
HOUR_MS = 3_600_000
CUSTOMER_PATH_PREFIXES = ('/api/customer/chat', '/api/customer/intent', '/api/customer/consult',
                          '/api/customer/agui', '/api/customer/user/')
ADMIN_PATH_PATTERNS = ('/api/workspace/*/chat/stream', '/api/workspace/*/vibecoding/**',
                       '/api/aiconfig/agent-task/**')
RECOVERY_READ_PATTERNS = ('/api/customer/user/sessions/*/receipts/*',
                          '/api/customer/user/sessions/*/messages',
                          '/api/customer/user/tickets/*')

can_view = require_permission('subject-quota:view', '没有主体配额查看权限')
can_edit_level = require_permission('subject-quota:level-edit', '没有配额等级维护权限')
can_edit_user = require_permission('subject-quota:user-edit', '没有用户分档权限')


def now_ms() -> int:
    return time.time_ns() // 1_000_000


def ant_pattern(pattern: str) -> re.Pattern:
    """把 Ant 风格路径模式转成正则，只支持 * 与 ** 两种通配。"""
    parts = []
    index = 0
    while index < len(pattern):
        if pattern.startswith('/**', index):
            parts.append('/.*')
            index += 3
        elif pattern[index] == '*':
            parts.append('[^/]*')
            index += 1
        else:
            parts.append(re.escape(pattern[index]))
            index += 1
    return re.compile('^' + ''.join(parts) + '$')


ADMIN_PATH_REGEXES = tuple(ant_pattern(item) for item in ADMIN_PATH_PATTERNS)
RECOVERY_READ_REGEXES = tuple(ant_pattern(item) for item in RECOVERY_READ_PATTERNS)


@dataclass(frozen=True)
class QuotaLevel:
    id: int | None
    level_code: str
    level_name: str
    subject_type: str
    window_seconds: int
    token_limit: int
    request_limit: int
    exceed_action: str
    enabled: bool
    remark: str | None = None

    @property
    def has_token_limit(self) -> bool:
        return self.token_limit > 0

    @property
    def has_request_limit(self) -> bool:
        return self.request_limit > 0

    @property
    def effective_window_seconds(self) -> int:
        return self.window_seconds if self.window_seconds > 0 else DEFAULT_WINDOW_SECONDS

    @property
    def effective(self) -> bool:
        return self.enabled and (self.has_token_limit or self.has_request_limit)


BUILTIN_LEVELS = {
    'free': QuotaLevel(None, 'free', '免费用户', 'USER', 1800, 50000, 100, 'BLOCK', True, 'builtin'),
    'admin-default': QuotaLevel(None, 'admin-default', '后台用户', 'ADMIN_USER', 3600, 2000000, 200,
                                'BLOCK', True, 'builtin'),
    'anonymous': QuotaLevel(None, 'anonymous', '匿名访客', 'IP', 1800, 10000, 20, 'BLOCK', True, 'builtin'),
    'api-key': QuotaLevel(None, 'api-key', '接入方', 'API_KEY', 3600, 1000000, 2000, 'BLOCK', True, 'builtin'),
}


@dataclass(frozen=True)
class QuotaSubject:
    subject_type: str
    subject_id: str

    @property
    def counter_key(self) -> str:
        return f'squota:{self.subject_type}:{self.subject_id}'

    @staticmethod
    def user(user_id: str | None) -> 'QuotaSubject':
        return QuotaSubject('USER', user_id.strip() if user_id and user_id.strip() else 'unknown')

    @staticmethod
    def admin_user(admin_id: object) -> 'QuotaSubject':
        value = str(admin_id).strip() if admin_id is not None else ''
        return QuotaSubject('ADMIN_USER', value or 'unknown')

    @staticmethod
    def ip(address: str | None) -> 'QuotaSubject':
        value = address.strip() if address and address.strip() else 'unknown'
        return QuotaSubject('IP', value)

    @staticmethod
    def api_key(raw_api_key: str | None) -> 'QuotaSubject':
        raw = raw_api_key.strip() if raw_api_key else ''
        if not raw:
            return QuotaSubject('API_KEY', 'unknown')
        fingerprint = hashlib.sha256(raw.encode('utf-8')).hexdigest()[:16]
        return QuotaSubject('API_KEY', fingerprint)


@dataclass(frozen=True)
class QuotaDecision:
    allowed: bool
    kind: str | None = None
    action: str | None = None
    level_code: str | None = None
    used: int = 0
    limit: int = 0
    window_seconds: int = 0

    @staticmethod
    def allow() -> 'QuotaDecision':
        return QuotaDecision(True)

    @property
    def should_block(self) -> bool:
        return not self.allowed and self.action == 'BLOCK'

    @property
    def retry_after_seconds(self) -> int:
        return self.window_seconds

    @property
    def message(self) -> str:
        minutes = max(1, self.window_seconds // 60)
        if self.kind == 'REQUEST':
            return f'提问太频繁了：最近 {minutes} 分钟内已达 {self.limit} 次上限，请稍后再试。'
        return f'最近 {minutes} 分钟的用量额度已用完，请稍后再试或联系管理员提升额度。'


@dataclass(frozen=True)
class QuotaUsage:
    level_code: str | None
    window_seconds: int
    token_used: int
    token_limit: int
    request_used: int
    request_limit: int

    @staticmethod
    def unlimited() -> 'QuotaUsage':
        return QuotaUsage(None, 0, 0, 0, 0, 0)

    @property
    def token_remaining(self) -> int:
        return -1 if self.token_limit <= 0 else max(0, self.token_limit - self.token_used)

    @property
    def request_remaining(self) -> int:
        return -1 if self.request_limit <= 0 else max(0, self.request_limit - self.request_used)

    def view(self) -> dict:
        return {
            'levelCode': self.level_code,
            'windowSeconds': self.window_seconds,
            'tokenUsed': self.token_used,
            'tokenLimit': self.token_limit,
            'tokenRemaining': self.token_remaining,
            'requestUsed': self.request_used,
            'requestLimit': self.request_limit,
            'requestRemaining': self.request_remaining,
            'limited': self.level_code is not None,
        }


class LevelProvider:
    """等级快照：热路径读内存，后台改档后立即重载，其它场景最长 60 秒刷新。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._snapshot: dict[str, QuotaLevel] = {}
        self._loaded_at: float | None = None

    def reset(self) -> None:
        with self._lock:
            self._snapshot = {}
            self._loaded_at = None

    def reload(self) -> None:
        with SessionLocal() as db:
            rows = db.scalars(select(SubjectQuotaLevel)).all()
            snapshot = {item.level_code.strip().lower(): level_from_row(item) for item in rows}
        with self._lock:
            self._snapshot = snapshot
            self._loaded_at = time.monotonic()

    def find(self, level_code: str | None) -> QuotaLevel | None:
        if not level_code:
            return None
        due = self._loaded_at is None or time.monotonic() - self._loaded_at >= LEVEL_CACHE_TTL_SECONDS
        if due:
            try:
                self.reload()
            except SQLAlchemyError:
                logger.warning('主体配额等级快照刷新失败，沿用上次快照')
                with self._lock:
                    self._loaded_at = time.monotonic()
        with self._lock:
            return self._snapshot.get(level_code.strip().lower())


class WindowCounter:
    """进程内滑动窗口计数；重启清零，不持久化。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._entries: dict[str, list[tuple[float, int]]] = {}

    def reset(self) -> None:
        with self._lock:
            self._entries.clear()

    def _prune(self, key: str, now: float, window_seconds: int) -> list[tuple[float, int]]:
        entries = self._entries.get(key)
        if not entries:
            return []
        cutoff = now - window_seconds
        kept = [(stamp, amount) for stamp, amount in entries if stamp > cutoff]
        if kept:
            self._entries[key] = kept
        else:
            self._entries.pop(key, None)
        return kept

    def current_sum(self, key: str, window_seconds: int) -> int:
        with self._lock:
            now = time.monotonic()
            return sum(amount for _stamp, amount in self._prune(key, now, window_seconds))

    def increment(self, key: str, amount: int, window_seconds: int) -> None:
        with self._lock:
            now = time.monotonic()
            self._prune(key, now, window_seconds)
            self._entries.setdefault(key, []).append((now, amount))


COUNTER = WindowCounter()
LEVEL_PROVIDER = LevelProvider()
_binding_lock = threading.Lock()
_binding_cache: dict[tuple[str, str], tuple[str | None, float]] = {}


def reset_runtime() -> None:
    """清空进程内快照、绑定缓存与计数，供测试隔离使用。"""
    COUNTER.reset()
    LEVEL_PROVIDER.reset()
    with _binding_lock:
        _binding_cache.clear()


def evict_binding(subject_type: str, subject_id: str) -> None:
    with _binding_lock:
        _binding_cache.pop((subject_type, subject_id), None)


def subject_active(subject: QuotaSubject | None) -> bool:
    if subject is not None and subject.subject_type == 'ADMIN_USER':
        return bool(settings.admin_subject_quota_enabled)
    return bool(settings.subject_quota_enabled)


def bound_level_code(subject: QuotaSubject) -> str | None:
    key = (subject.subject_type, subject.subject_id)
    now = time.monotonic()
    with _binding_lock:
        cached = _binding_cache.get(key)
        if cached is not None and cached[1] > now:
            return cached[0]
    value = None
    try:
        with SessionLocal() as db:
            if subject.subject_type == 'USER':
                row = db.get(User, subject.subject_id)
            else:
                row = db.get(AdminAccount, subject.subject_id)
            value = row.level_code if row is not None else None
    except SQLAlchemyError:
        logger.warning('主体配额等级绑定查询失败')
    normalized = value.strip() if isinstance(value, str) and value.strip() else None
    with _binding_lock:
        if len(_binding_cache) > BINDING_CACHE_MAX_SIZE:
            expired = [item for item, entry in _binding_cache.items() if entry[1] <= now]
            for item in expired:
                _binding_cache.pop(item, None)
        _binding_cache[key] = (normalized, now + BINDING_CACHE_TTL_SECONDS)
    return normalized


def resolve_level(subject: QuotaSubject) -> QuotaLevel | None:
    if subject.subject_type == 'USER':
        level_code = bound_level_code(subject) or DEFAULT_USER_LEVEL
    elif subject.subject_type == 'ADMIN_USER':
        level_code = bound_level_code(subject) or DEFAULT_ADMIN_LEVEL
    elif subject.subject_type == 'IP':
        level_code = ANONYMOUS_LEVEL
    elif subject.subject_type == 'API_KEY':
        level_code = API_KEY_LEVEL
    else:
        return None
    if not level_code:
        return None
    configured = LEVEL_PROVIDER.find(level_code)
    if configured is not None:
        return configured
    return BUILTIN_LEVELS.get(level_code.strip().lower())


def record_hit(decision: QuotaDecision, subject: QuotaSubject, resource: str) -> None:
    logger.warning('主体配额超限: subject=%s:%s level=%s kind=%s used=%s limit=%s action=%s resource=%s',
                   subject.subject_type, subject.subject_id, decision.level_code, decision.kind,
                   decision.used, decision.limit, decision.action, resource)
    try:
        with SessionLocal() as db:
            db.add(SubjectQuotaHit(
                subject_type=subject.subject_type, subject_id=subject.subject_id,
                level_code=decision.level_code, limit_kind=decision.kind, used=decision.used,
                limit_value=decision.limit, window_seconds=decision.window_seconds,
                action=decision.action or 'BLOCK', resource=resource[:255] if resource else None,
                created_at_ms=now_ms(),
            ))
            db.commit()
    except SQLAlchemyError:
        logger.warning('主体配额命中记录写入失败')


def check(subject: QuotaSubject | None, resource: str) -> QuotaDecision:
    """请求准入判定；先判次数再判 token，被拒请求不占额度。"""
    if subject is None or not subject_active(subject):
        return QuotaDecision.allow()
    level = resolve_level(subject)
    if level is None or not level.effective:
        return QuotaDecision.allow()
    window = level.effective_window_seconds
    if level.has_request_limit:
        used = COUNTER.current_sum(subject.counter_key + ':req', window)
        if used >= level.request_limit:
            decision = QuotaDecision(False, 'REQUEST', level.exceed_action, level.level_code,
                                     used, level.request_limit, window)
            record_hit(decision, subject, resource)
            return decision
    if level.has_token_limit:
        used = COUNTER.current_sum(subject.counter_key + ':tok', window)
        if used >= level.token_limit:
            decision = QuotaDecision(False, 'TOKEN', level.exceed_action, level.level_code,
                                     used, level.token_limit, window)
            record_hit(decision, subject, resource)
            return decision
    return QuotaDecision.allow()


def record_request(subject: QuotaSubject | None) -> None:
    if subject is None or not subject_active(subject):
        return
    level = resolve_level(subject)
    if level is None or not level.has_request_limit:
        return
    COUNTER.increment(subject.counter_key + ':req', 1, level.effective_window_seconds)


def record_tokens(subject: QuotaSubject | None, tokens: int) -> None:
    if subject is None or tokens <= 0 or not subject_active(subject):
        return
    level = resolve_level(subject)
    if level is None or not level.has_token_limit:
        return
    COUNTER.increment(subject.counter_key + ':tok', tokens, level.effective_window_seconds)


def usage(subject: QuotaSubject | None) -> QuotaUsage:
    if subject is None or not subject_active(subject):
        return QuotaUsage.unlimited()
    level = resolve_level(subject)
    if level is None or not level.effective:
        return QuotaUsage.unlimited()
    window = level.effective_window_seconds
    return QuotaUsage(
        level_code=level.level_code,
        window_seconds=window,
        token_used=COUNTER.current_sum(subject.counter_key + ':tok', window),
        token_limit=level.token_limit,
        request_used=COUNTER.current_sum(subject.counter_key + ':req', window),
        request_limit=level.request_limit,
    )


def customer_exempt(path: str, method: str) -> bool:
    if path.startswith('/actuator') or path == '/health' or path == '/api/customer/health':
        return True
    if path.startswith('/api/customer/user/quota'):
        return True
    return method == 'GET' and any(regex.match(path) for regex in RECOVERY_READ_REGEXES)


def resolve_customer_subject(request: Request) -> QuotaSubject:
    header = request.headers.get('Authorization', '')
    if header.startswith('Bearer '):
        try:
            with SessionLocal() as db:
                user = user_from_token(db, header[7:].strip())
            return QuotaSubject.user(user.id)
        except HTTPException:
            pass
    api_key = request.headers.get('x-api-key', '').strip()
    if api_key:
        return QuotaSubject.api_key(api_key)
    return QuotaSubject.ip(request.client.host if request.client else None)


def enforce_customer_http(request: Request) -> JSONResponse | None:
    if not settings.subject_quota_enabled:
        return None
    path = request.url.path
    if not path.startswith(CUSTOMER_PATH_PREFIXES) or customer_exempt(path, request.method):
        return None
    subject = resolve_customer_subject(request)
    decision = check(subject, path)
    if decision.should_block:
        return JSONResponse(status_code=429, content={
            'status': 429, 'error': 'Too Many Requests', 'kind': decision.kind,
            'retryAfterSeconds': decision.retry_after_seconds, 'message': decision.message,
        }, headers={'Retry-After': str(decision.retry_after_seconds)})
    record_request(subject)
    return None


def enforce_admin_http(request: Request) -> JSONResponse | None:
    if not settings.admin_subject_quota_enabled:
        return None
    path = request.url.path
    if not any(regex.match(path) for regex in ADMIN_PATH_REGEXES):
        return None
    header = request.headers.get('Authorization', '')
    if not header.startswith('Bearer '):
        return None
    try:
        with SessionLocal() as db:
            account = admin_from_token(db, header[7:].strip())
    except HTTPException:
        return None
    subject = QuotaSubject.admin_user(account.id)
    decision = check(subject, path)
    if decision.should_block:
        return JSONResponse(status_code=429, content={
            'code': 40043, 'message': decision.message, 'data': None, 'timestamp': now_ms(),
        }, headers={'Retry-After': str(decision.retry_after_seconds)})
    record_request(subject)
    return None


def enforce_http(request: Request) -> JSONResponse | None:
    denied = enforce_admin_http(request)
    if denied is not None:
        return denied
    return enforce_customer_http(request)


# ---------- 后台管理接口 ----------

class LevelSaveInput(BaseModel):
    levelCode: str = Field(max_length=64)
    levelName: str = Field(max_length=128)
    subjectType: str = Field(default='USER', max_length=32)
    windowSeconds: int = Field(default=DEFAULT_WINDOW_SECONDS, ge=60)
    tokenLimit: int = Field(default=0, ge=0)
    requestLimit: int = Field(default=0, ge=0)
    exceedAction: str = Field(default='BLOCK', max_length=16)
    enabled: bool = True
    remark: str | None = Field(default=None, max_length=255)


class UserLevelInput(BaseModel):
    userId: str = Field(max_length=64)
    levelCode: str | None = Field(default=None, max_length=64)


class AdminUserLevelInput(BaseModel):
    userId: int | str
    levelCode: str | None = Field(default=None, max_length=64)


def level_from_row(item: SubjectQuotaLevel) -> QuotaLevel:
    return QuotaLevel(item.id, item.level_code, item.level_name, item.subject_type,
                      item.window_seconds or DEFAULT_WINDOW_SECONDS, item.token_limit or 0,
                      item.request_limit or 0, item.exceed_action or 'BLOCK', bool(item.enabled),
                      item.remark)


def level_view(level: QuotaLevel) -> dict:
    return {
        'tenantId': TENANT_ID, 'levelCode': level.level_code, 'levelName': level.level_name,
        'subjectType': level.subject_type, 'windowSeconds': level.effective_window_seconds,
        'tokenLimit': level.token_limit, 'requestLimit': level.request_limit,
        'exceedAction': level.exceed_action, 'enabled': level.enabled, 'remark': level.remark,
    }


def hit_view(item: SubjectQuotaHit) -> dict:
    return {
        'subjectType': item.subject_type, 'subjectId': item.subject_id, 'levelCode': item.level_code,
        'limitKind': item.limit_kind, 'used': item.used, 'limitValue': item.limit_value,
        'windowSeconds': item.window_seconds, 'action': item.action, 'resource': item.resource,
        'createdAtMs': item.created_at_ms,
    }


def validate_level(data: LevelSaveInput) -> tuple[str, str, str, str, str | None]:
    level_code = data.levelCode.strip()
    if not level_code:
        raise HTTPException(400, '等级编码不能为空')
    level_name = data.levelName.strip()
    if not level_name:
        raise HTTPException(400, '等级名称不能为空')
    subject_type = data.subjectType.strip().upper()
    if subject_type not in SUBJECT_TYPES:
        raise HTTPException(400, '适用主体不正确')
    exceed_action = data.exceedAction.strip().upper()
    if exceed_action not in EXCEED_ACTIONS:
        raise HTTPException(400, '超限处置不正确')
    remark = data.remark.strip() if data.remark and data.remark.strip() else None
    return level_code, level_name, subject_type, exceed_action, remark


def assert_level_exists(db: Session, level_code: str | None) -> str | None:
    if level_code is None:
        return None
    normalized = level_code.strip()
    if not normalized:
        return None
    exists = db.scalar(select(SubjectQuotaLevel.id).where(
        func.lower(SubjectQuotaLevel.level_code) == normalized.lower()))
    if not exists:
        raise HTTPException(400, f'等级不存在：{normalized}')
    return normalized


@router.get('/levels')
def list_levels(_account: AdminAccount = Depends(can_view), db: Session = Depends(get_db)):
    rows = db.scalars(select(SubjectQuotaLevel).order_by(SubjectQuotaLevel.level_code.asc())).all()
    return result([level_view(level_from_row(item)) for item in rows])


@router.post('/levels')
def save_level(data: LevelSaveInput, _account: AdminAccount = Depends(can_edit_level),
               db: Session = Depends(get_db)):
    level_code, level_name, subject_type, exceed_action, remark = validate_level(data)
    item = db.scalar(select(SubjectQuotaLevel).where(SubjectQuotaLevel.level_code == level_code))
    timestamp = now_ms()
    if item is None:
        db.add(SubjectQuotaLevel(
            level_code=level_code, level_name=level_name, subject_type=subject_type,
            window_seconds=data.windowSeconds, token_limit=data.tokenLimit,
            request_limit=data.requestLimit, exceed_action=exceed_action, enabled=data.enabled,
            remark=remark, created_at_ms=timestamp, updated_at_ms=timestamp,
        ))
    else:
        item.level_name = level_name
        item.subject_type = subject_type
        item.window_seconds = data.windowSeconds
        item.token_limit = data.tokenLimit
        item.request_limit = data.requestLimit
        item.exceed_action = exceed_action
        item.enabled = data.enabled
        item.remark = remark
        item.updated_at_ms = timestamp
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, '等级编码已存在') from None
    LEVEL_PROVIDER.reload()
    return result(None)


@router.delete('/levels')
def delete_level(levelCode: str = Query(...), _account: AdminAccount = Depends(can_edit_level),
                 db: Session = Depends(get_db)):
    item = db.scalar(select(SubjectQuotaLevel).where(
        SubjectQuotaLevel.level_code == levelCode.strip()))
    if item is not None:
        db.delete(item)
        db.commit()
        LEVEL_PROVIDER.reload()
    return result(None)


@router.get('/users')
def page_users(pageNum: int = Query(default=1, ge=1), pageSize: int = Query(default=10, ge=1, le=100),
               keyword: str | None = None, _account: AdminAccount = Depends(can_view),
               db: Session = Depends(get_db)):
    conditions = []
    if keyword and keyword.strip():
        needle = keyword.strip().lower()
        conditions.append(func.lower(User.username).contains(needle)
                          | func.lower(User.nickname).contains(needle))
    total = db.scalar(select(func.count()).select_from(User).where(*conditions))
    rows = db.scalars(select(User).where(*conditions)
        .order_by(User.username.asc(), User.id.asc())
        .offset((pageNum - 1) * pageSize).limit(pageSize)).all()
    return result({
        'pageNum': pageNum, 'pageSize': pageSize, 'total': total,
        'list': [{'userId': item.id, 'username': item.username, 'nickname': item.nickname,
                  'levelCode': item.level_code, 'status': 'ACTIVE'} for item in rows],
    })


@router.post('/users/level')
def assign_user_level(data: UserLevelInput, _account: AdminAccount = Depends(can_edit_user),
                      db: Session = Depends(get_db)):
    user_id = data.userId.strip()
    if not user_id:
        raise HTTPException(400, '用户不能为空')
    level_code = assert_level_exists(db, data.levelCode)
    db.execute(update(User).where(User.id == user_id).values(level_code=level_code))
    db.commit()
    evict_binding('USER', user_id)
    return result(None)


@router.get('/admin-users')
def page_admin_users(pageNum: int = Query(default=1, ge=1), pageSize: int = Query(default=10, ge=1, le=100),
                     keyword: str | None = None, _account: AdminAccount = Depends(can_view),
                     db: Session = Depends(get_db)):
    conditions = []
    if keyword and keyword.strip():
        needle = keyword.strip().lower()
        conditions.append(func.lower(AdminAccount.username).contains(needle)
                          | func.lower(AdminAccount.nickname).contains(needle))
    total = db.scalar(select(func.count()).select_from(AdminAccount).where(*conditions))
    rows = db.scalars(select(AdminAccount).where(*conditions)
        .order_by(AdminAccount.username.asc(), AdminAccount.id.asc())
        .offset((pageNum - 1) * pageSize).limit(pageSize)).all()
    return result({
        'pageNum': pageNum, 'pageSize': pageSize, 'total': total,
        'list': [{'userId': item.id, 'username': item.username, 'nickname': item.nickname,
                  'levelCode': item.level_code, 'status': 1 if item.enabled else 0} for item in rows],
    })


@router.post('/admin-users/level')
def assign_admin_user_level(data: AdminUserLevelInput, _account: AdminAccount = Depends(can_edit_user),
                            db: Session = Depends(get_db)):
    user_id = str(data.userId).strip()
    if not user_id:
        raise HTTPException(400, '用户不能为空')
    level_code = assert_level_exists(db, data.levelCode)
    db.execute(update(AdminAccount).where(AdminAccount.id == user_id).values(level_code=level_code))
    db.commit()
    evict_binding('ADMIN_USER', user_id)
    return result(None)


def hit_window(hours: int, limit: int, default_limit: int) -> tuple[int, int]:
    effective_hours = hours if hours > 0 else 24
    effective_limit = default_limit if limit <= 0 else min(limit, HIT_MAX_LIMIT)
    return now_ms() - effective_hours * HOUR_MS, effective_limit


@router.get('/hits')
def list_hits(hours: int = Query(default=24), limit: int = Query(default=100),
              _account: AdminAccount = Depends(can_view), db: Session = Depends(get_db)):
    since_ms, effective_limit = hit_window(hours, limit, 100)
    rows = db.scalars(select(SubjectQuotaHit).where(SubjectQuotaHit.created_at_ms >= since_ms)
        .order_by(SubjectQuotaHit.created_at_ms.desc(), SubjectQuotaHit.id.desc())
        .limit(effective_limit)).all()
    return result([hit_view(item) for item in rows])


@router.get('/hits/rank')
def rank_hits(hours: int = Query(default=24), limit: int = Query(default=20),
              _account: AdminAccount = Depends(can_view), db: Session = Depends(get_db)):
    since_ms, effective_limit = hit_window(hours, limit, 100)
    hit_count = func.count(SubjectQuotaHit.id)
    last_hit = func.max(SubjectQuotaHit.created_at_ms)
    rows = db.execute(
        select(SubjectQuotaHit.subject_type, SubjectQuotaHit.subject_id,
               func.max(SubjectQuotaHit.level_code), hit_count, last_hit)
        .where(SubjectQuotaHit.created_at_ms >= since_ms)
        .group_by(SubjectQuotaHit.subject_type, SubjectQuotaHit.subject_id)
        .order_by(hit_count.desc(), last_hit.desc())
        .limit(effective_limit)
    ).all()
    return result([{
        'subjectType': row[0], 'subjectId': row[1], 'levelCode': row[2],
        'hitCount': row[3], 'lastHitAtMs': row[4],
    } for row in rows])
