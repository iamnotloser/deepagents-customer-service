from contextlib import asynccontextmanager
import logging
import re

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pathlib import Path
from sqlalchemy import inspect as inspect_schema, text

from . import admin, admin_after_sales, admin_ai_audit, admin_business_outcome, admin_call_stats, admin_csat, admin_faq, admin_logs, admin_orders, admin_semantic_cache, admin_tickets, avatars, complaints, customer, customer_after_sales, login_images, managed_knowledge, member, prompt_versions, rate_limit, sensitive_words, socket, subject_quota, support
from . import admin_runtime, admin_mcp, agent_drafts, admin_system_tools, admin_skills, site_messages, admin_dict
from . import skill_runtime
from . import system_tool_runtime
from . import knowledge_runtime
from . import knowledge_vectors, draft_trials, eval_datasets
from .config import settings
from .db import Base, engine


class RedactWebSocketToken(logging.Filter):
    """The legacy frontend sends its token in a WebSocket query string."""
    def filter(self, record: logging.LogRecord) -> bool:
        def redact(value):
            return re.sub(r'([?&]token=)[^&\s"\]]+', r'\1[redacted]', value, flags=re.IGNORECASE) if isinstance(value, str) else value
        # Uvicorn's AccessFormatter consumes the original five typed arguments.
        # Redact each string without flattening that structured log record.
        record.msg = redact(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(redact(value) for value in record.args)
        elif isinstance(record.args, dict):
            record.args = {key: redact(value) for key, value in record.args.items()}
        return True


for name in ('uvicorn.error', 'uvicorn.access'):
    logging.getLogger(name).addFilter(RedactWebSocketToken())


@asynccontextmanager
async def lifespan(app: FastAPI):
    if len(settings.jwt_secret) < 32:
        raise RuntimeError('Set a strong JWT_SECRET in .env before starting')
    yield


app = FastAPI(title='Customer Work Python', lifespan=lifespan)
app.include_router(customer.router)
app.include_router(customer_after_sales.router)
app.include_router(member.router)
app.include_router(complaints.router)
app.include_router(socket.router)
app.include_router(support.router)
app.include_router(admin.router)
app.include_router(admin_runtime.router)
app.include_router(admin_mcp.router)
app.include_router(agent_drafts.router)
app.include_router(draft_trials.router)
app.include_router(eval_datasets.router)
app.include_router(admin_system_tools.router)
app.include_router(admin_skills.router)
app.include_router(skill_runtime.router)
app.include_router(system_tool_runtime.router)
app.include_router(knowledge_runtime.router)
app.include_router(knowledge_vectors.router)
app.include_router(site_messages.router)
app.include_router(admin_dict.router)
app.include_router(admin_tickets.router)
app.include_router(admin_after_sales.router)
app.include_router(admin_faq.router)
app.include_router(managed_knowledge.router)
app.include_router(admin_orders.router)
app.include_router(admin_csat.router)
app.include_router(admin_call_stats.router)
app.include_router(admin_logs.router)
app.include_router(admin_ai_audit.router)
app.include_router(admin_business_outcome.router)
app.include_router(admin_semantic_cache.router)
app.include_router(prompt_versions.router)
app.include_router(sensitive_words.router)
app.include_router(rate_limit.router)
app.include_router(subject_quota.router)
app.include_router(login_images.router)


@app.middleware('http')
async def rate_limit_middleware(request: Request, call_next):
    retry_after = rate_limit.check_request(request)
    if retry_after is not None:
        return JSONResponse(status_code=429, content={'message': '请求过于频繁，请稍后重试'},
                            headers={'Retry-After': str(retry_after)})
    denied = subject_quota.enforce_http(request)
    if denied is not None:
        return denied
    return await call_next(request)


@app.middleware('http')
async def source_cache_control(request: Request,call_next):
    response=await call_next(request)
    if (re.fullmatch(r'/api/customer/user/sessions/[^/]+/messages/[^/]+/sources(?:/[^/]+)?',request.url.path)
            or re.fullmatch(r'/api/aiconfig/agent-drafts/[^/]+/trials(?:/[^/]+)?',request.url.path)
            or request.url.path.startswith('/api/eval/datasets/')):
        response.headers['Cache-Control']='no-store'
    return response


@app.get('/api/avatars/{key:path}', include_in_schema=False)
def avatar_resource(key: str):
    try:
        path = avatars.resolve_avatar_path(key)
    except avatars.AvatarValidationError as error:
        raise HTTPException(error.status_code, str(error)) from None
    if path is None:
        raise HTTPException(404, '头像不存在')
    return FileResponse(
        path, media_type=avatars.content_type(path),
        headers={'Cache-Control': 'public, max-age=604800'},
    )


@app.get('/support', include_in_schema=False)
def support_page():
    return FileResponse(Path(__file__).resolve().parent.parent / 'support' / 'index.html')


@app.exception_handler(HTTPException)
async def http_error(_request: Request, exc: HTTPException):
    return JSONResponse(status_code=exc.status_code, content={'message': str(exc.detail)})


@app.exception_handler(RequestValidationError)
async def invalid_request(_request: Request, exc: RequestValidationError):
    # Validation input can contain passwords or invalid Unicode; never echo it.
    def safe(value):
        return str(value).encode('utf-8', 'replace').decode('utf-8')
    detail = [{'type': safe(error.get('type', 'invalid')),
               'loc': [part if isinstance(part, int) else safe(part) for part in error.get('loc', ())],
               'msg': safe(error.get('msg', 'Invalid input'))} for error in exc.errors()]
    return JSONResponse(status_code=422, content={'detail': detail})


@app.get('/health')
def health():
    try:
        with engine.connect() as conn:
            conn.execute(text('SELECT 1'))
            if set(Base.metadata.tables) - set(inspect_schema(conn).get_table_names()):
                return JSONResponse(status_code=503, content={'status': 'DOWN', 'database': 'UP', 'schema': 'DOWN'})
        return {'status': 'UP', 'database': 'UP', 'schema': 'UP'}
    except Exception:
        return JSONResponse(status_code=503, content={'status': 'DOWN', 'database': 'DOWN'})
