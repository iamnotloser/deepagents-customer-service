"""系统工具目录管理：分页查询、详情与编辑，工具编码由代码定义，不支持新建删除。"""
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .admin import require_permission, result
from .customer import now_ms
from .db import get_db
from .models import AdminAccount, SystemTool
from .admin_runtime import lock_config

router = APIRouter(prefix='/api/system-tool')
can_view = require_permission('system-tool:view', '没有系统工具查看权限')
can_edit = require_permission('system-tool:edit', '没有系统工具编辑权限')


class SystemToolInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    toolName: str
    description: str | None = None
    enabled: int | None = None
    remark: str | None = None


def format_time(milliseconds: int) -> str:
    return datetime.fromtimestamp(milliseconds / 1000).strftime('%Y-%m-%d %H:%M:%S')


def tool_view(item: SystemTool) -> dict:
    return {
        'id': item.id, 'toolCode': item.tool_code, 'toolName': item.tool_name,
        'description': item.description or '', 'enabled': 1 if item.enabled else 0,
        'remark': item.remark or '', 'createTime': format_time(item.created_at_ms),
        'updateTime': format_time(item.updated_at_ms),
    }


def require_tool(db: Session, tool_id: int) -> SystemTool:
    item = db.get(SystemTool, tool_id)
    if item is None:
        raise HTTPException(404, f'系统工具不存在: {tool_id}')
    return item


@router.get('')
def page_tools(pageNum: int = Query(default=1, ge=1), pageSize: int = Query(default=10, ge=1, le=100),
               keyword: str = Query(default='', max_length=128), status: int | None = Query(default=None, ge=0, le=1),
               _account: AdminAccount = Depends(can_view), db: Session = Depends(get_db)):
    conditions = []
    if keyword.strip():
        conditions.append(SystemTool.tool_name.contains(keyword.strip(), autoescape=True))
    if status is not None:
        conditions.append(SystemTool.enabled.is_(status == 1))
    total = db.scalar(select(func.count()).select_from(SystemTool).where(*conditions))
    rows = db.scalars(select(SystemTool).where(*conditions).order_by(SystemTool.id.asc())
                      .offset((pageNum - 1) * pageSize).limit(pageSize)).all()
    return result({'pageNum': pageNum, 'pageSize': pageSize, 'total': total,
                   'list': [tool_view(item) for item in rows]})


@router.get('/{tool_id}')
def get_tool(tool_id: int, _account: AdminAccount = Depends(can_view), db: Session = Depends(get_db)):
    return result(tool_view(require_tool(db, tool_id)))


@router.put('/{tool_id}')
def update_tool(tool_id: int, data: SystemToolInput,
                _account: AdminAccount = Depends(can_edit), db: Session = Depends(get_db)):
    lock_config(db, _account, 'system-tool:edit')
    item = db.scalar(select(SystemTool).where(SystemTool.id == tool_id).with_for_update().execution_options(populate_existing=True))
    if item is None:
        raise HTTPException(404, '系统工具不存在')
    tool_name = (data.toolName or '').strip()
    if not tool_name:
        raise HTTPException(400, 'toolName 不能为空')
    if len(tool_name) > 128:
        raise HTTPException(400, 'toolName 不能超过 128 个字符')
    description = (data.description or '').strip()
    remark = (data.remark or '').strip()
    if len(description) > 4000:
        raise HTTPException(400, 'description 不能超过 4000 个字符')
    if len(remark) > 1000:
        raise HTTPException(400, 'remark 不能超过 1000 个字符')
    if data.enabled not in (None,0,1):
        raise HTTPException(400, 'enabled 仅支持 0 或 1')
    item.tool_name = tool_name
    item.description = description
    item.enabled = True if data.enabled is None else data.enabled == 1
    item.remark = remark
    item.updated_at_ms = now_ms()
    db.commit()
    return result(None)
