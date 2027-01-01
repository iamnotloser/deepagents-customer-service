"""本地限流规则管理与 HTTP 限流中间件支持。"""
import threading
import time

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from .admin import require_permission, result
from .customer import now_ms
from .db import SessionLocal, get_db
from .models import AdminAccount, RateLimitRule

router = APIRouter(prefix='/api/contentguard/rate-limit-rule')
DIMENSIONS = ('API_KEY', 'IP', 'GLOBAL')
ALGORITHMS = ('FIXED_WINDOW', 'SLIDING_WINDOW')

can_view = require_permission('rate-limit-rule:view', '没有限流规则查看权限')
can_add = require_permission('rate-limit-rule:add', '没有限流规则新增权限')
can_edit = require_permission('rate-limit-rule:edit', '没有限流规则编辑权限')
can_delete = require_permission('rate-limit-rule:delete', '没有限流规则删除权限')


class RateLimitRuleInput(BaseModel):
    ruleName: str = Field(max_length=128)
    pathPrefix: str = Field(max_length=256)
    dimension: str = Field(max_length=16)
    limitCount: int = Field(ge=1, le=1_000_000)
    algorithm: str = Field(max_length=24)
    windowSeconds: int = Field(ge=1, le=3600)
    priority: int = Field(ge=0, le=9999)
    enabled: bool = True


def rule_view(item: RateLimitRule) -> dict:
    return {'id': item.id, 'ruleName': item.rule_name, 'pathPrefix': item.path_prefix,
            'dimension': item.dimension, 'limitCount': item.limit_count, 'algorithm': item.algorithm,
            'windowSeconds': item.window_seconds, 'priority': item.priority, 'enabled': bool(item.enabled),
            'createdAtMs': item.created_at_ms, 'updatedAtMs': item.updated_at_ms}


def validate_rule(data: RateLimitRuleInput) -> tuple[str, str]:
    rule_name = data.ruleName.strip()
    path_prefix = data.pathPrefix.strip()
    if not rule_name:
        raise HTTPException(400, '规则名不能为空')
    if not path_prefix.startswith('/') or not path_prefix.strip('/'):
        raise HTTPException(400, '路径前缀必须以 / 开头且不能为空')
    if data.dimension not in DIMENSIONS:
        raise HTTPException(400, '计数维度不正确')
    if data.algorithm not in ALGORITHMS:
        raise HTTPException(400, '限流算法不正确')
    return rule_name, path_prefix


def ensure_unique_name(db: Session, rule_name: str, rule_id: int | None = None) -> None:
    query = select(RateLimitRule.id).where(RateLimitRule.rule_name == rule_name)
    if rule_id is not None:
        query = query.where(RateLimitRule.id != rule_id)
    if db.scalar(query):
        raise HTTPException(409, '规则名已存在')


@router.get('/dimensions')
def dimensions(_account: AdminAccount = Depends(can_view)):
    return result(list(DIMENSIONS))


@router.get('/algorithms')
def algorithms(_account: AdminAccount = Depends(can_view)):
    return result(list(ALGORITHMS))


@router.get('/page')
def page_rules(pageNum: int = Query(default=1, ge=1), pageSize: int = Query(default=10, ge=1, le=100),
               keyword: str | None = None, status: int | None = Query(default=None, ge=0, le=1),
               _account: AdminAccount = Depends(can_view), db: Session = Depends(get_db)):
    conditions = []
    if keyword and keyword.strip():
        needle = keyword.strip().lower()
        conditions.append(func.lower(RateLimitRule.rule_name).contains(needle)
                          | func.lower(RateLimitRule.path_prefix).contains(needle))
    if status is not None:
        conditions.append(RateLimitRule.enabled.is_(status == 1))
    total = db.scalar(select(func.count()).select_from(RateLimitRule).where(*conditions))
    rows = db.scalars(select(RateLimitRule).where(*conditions)
        .order_by(RateLimitRule.priority.asc(), RateLimitRule.id.asc())
        .offset((pageNum - 1) * pageSize).limit(pageSize)).all()
    return result({'pageNum': pageNum, 'pageSize': pageSize, 'total': total,
                   'list': [rule_view(item) for item in rows]})


@router.post('')
def create_rule(data: RateLimitRuleInput, _account: AdminAccount = Depends(can_add),
                db: Session = Depends(get_db)):
    rule_name, path_prefix = validate_rule(data)
    ensure_unique_name(db, rule_name)
    timestamp = now_ms()
    db.add(RateLimitRule(rule_name=rule_name, path_prefix=path_prefix, dimension=data.dimension,
                         limit_count=data.limitCount, algorithm=data.algorithm, window_seconds=data.windowSeconds,
                         priority=data.priority, enabled=data.enabled, created_at_ms=timestamp,
                         updated_at_ms=timestamp))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, '规则名已存在') from None
    return result(None)


@router.put('/{rule_id}')
def update_rule(rule_id: int, data: RateLimitRuleInput, _account: AdminAccount = Depends(can_edit),
                db: Session = Depends(get_db)):
    item = db.get(RateLimitRule, rule_id)
    if not item:
        raise HTTPException(404, '限流规则不存在')
    rule_name, path_prefix = validate_rule(data)
    ensure_unique_name(db, rule_name, rule_id)
    item.rule_name = rule_name
    item.path_prefix = path_prefix
    item.dimension = data.dimension
    item.limit_count = data.limitCount
    item.algorithm = data.algorithm
    item.window_seconds = data.windowSeconds
    item.priority = data.priority
    item.enabled = data.enabled
    item.updated_at_ms = now_ms()
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, '规则名已存在') from None
    return result(None)


@router.put('/{rule_id}/enabled')
def toggle_rule(rule_id: int, enabled: bool, _account: AdminAccount = Depends(can_edit),
                db: Session = Depends(get_db)):
    item = db.get(RateLimitRule, rule_id)
    if not item:
        raise HTTPException(404, '限流规则不存在')
    item.enabled = enabled
    item.updated_at_ms = now_ms()
    db.commit()
    return result(None)


@router.delete('/{rule_id}')
def delete_rule(rule_id: int, _account: AdminAccount = Depends(can_delete), db: Session = Depends(get_db)):
    item = db.get(RateLimitRule, rule_id)
    if not item:
        raise HTTPException(404, '限流规则不存在')
    db.delete(item)
    db.commit()
    return result(None)


class RuleLimiter:
    """进程内限流计数；重启后计数清零，不回写流水。"""

    def __init__(self):
        self.lock = threading.Lock()
        self.fixed: dict[tuple[int, str], list[int]] = {}
        self.sliding: dict[tuple[int, str], list[float]] = {}

    def reset(self) -> None:
        with self.lock:
            self.fixed.clear()
            self.sliding.clear()

    def allow(self, rule_id: int, dimension: str, identity: str, limit: int, algorithm: str,
              window_seconds: int) -> bool:
        key = (rule_id, f'{dimension}:{identity}')
        with self.lock:
            if algorithm == 'FIXED_WINDOW':
                window = int(time.time() // window_seconds)
                state = self.fixed.get(key)
                if not state or state[0] != window:
                    self.fixed[key] = [window, 1]
                    return True
                if state[1] >= limit:
                    return False
                state[1] += 1
                return True
            now = time.monotonic()
            stamps = [value for value in self.sliding.get(key, []) if value > now - window_seconds]
            if len(stamps) >= limit:
                self.sliding[key] = stamps
                return False
            stamps.append(now)
            self.sliding[key] = stamps
            return True


LIMITER = RuleLimiter()


def request_identity(request: Request, dimension: str) -> str:
    ip = request.client.host if request.client else 'unknown'
    if dimension == 'GLOBAL':
        return 'global'
    if dimension == 'API_KEY':
        api_key = request.headers.get('x-api-key', '').strip()
        return api_key if api_key else f'anonymous:{ip}'
    return ip


def active_rules() -> list[tuple[int, str, int, str, int, str]]:
    try:
        with SessionLocal() as db:
            rows = db.scalars(select(RateLimitRule).where(RateLimitRule.enabled.is_(True))
                              .order_by(RateLimitRule.priority.asc(), RateLimitRule.id.asc())).all()
            return [(item.id, item.path_prefix, item.limit_count, item.algorithm,
                     item.window_seconds, item.dimension) for item in rows]
    except SQLAlchemyError:
        return []


def check_request(request: Request) -> int | None:
    """返回需要等待的秒数表示被限流；未命中规则或允许通过返回 None。"""
    path = request.url.path
    if not path.startswith('/api/') or request.method == 'OPTIONS':
        return None
    rule = next((item for item in active_rules() if path.startswith(item[1])), None)
    if rule is None:
        return None
    rule_id, _prefix, limit, algorithm, window_seconds, dimension = rule
    identity = request_identity(request, dimension)
    if LIMITER.allow(rule_id, dimension, identity, limit, algorithm, window_seconds):
        return None
    return max(1, window_seconds)
