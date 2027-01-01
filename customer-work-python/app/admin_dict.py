"""业务字典管理：类型与字典项两级 CRUD，以及登录可读的启用下拉选项。"""
import re

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .admin import current_admin, require_permission, result
from .customer import now_ms
from .db import get_db
from .models import AdminAccount, DictItem, DictType

router = APIRouter(prefix='/api/dict')
can_view = require_permission('dict:view', '没有字典查看权限')
can_add = require_permission('dict:add', '没有字典新增权限')
can_edit = require_permission('dict:edit', '没有字典编辑权限')
can_delete = require_permission('dict:delete', '没有字典删除权限')
DICT_TYPE_PATTERN = re.compile(r'^[a-z][a-z0-9_]{1,63}$')


class DictTypeInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    dictType: str = ''
    typeName: str = ''
    remark: str | None = None
    enabled: bool | None = None


class DictItemInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    itemKey: str = ''
    itemLabel: str = ''
    sort: int | None = None
    enabled: bool | None = None
    remark: str | None = None


def type_view(row: DictType, item_count: int) -> dict:
    return {
        'id': row.id, 'dictType': row.dict_type, 'typeName': row.type_name,
        'remark': row.remark, 'enabled': bool(row.enabled), 'itemCount': item_count,
        'createdAtMs': row.created_at_ms, 'updatedAtMs': row.updated_at_ms,
    }


def item_view(row: DictItem) -> dict:
    return {
        'id': row.id, 'dictType': row.dict_type, 'itemKey': row.item_key,
        'itemLabel': row.item_label, 'sort': row.sort, 'enabled': bool(row.enabled),
        'remark': row.remark, 'createdAtMs': row.created_at_ms, 'updatedAtMs': row.updated_at_ms,
    }


def validate_type(data: DictTypeInput) -> tuple[str, str, str | None]:
    code = (data.dictType or '').strip()
    if not code:
        raise HTTPException(400, '字典类型编码不能为空')
    if not DICT_TYPE_PATTERN.fullmatch(code):
        raise HTTPException(400, '类型编码须为小写字母开头的小写字母/数字/下划线，2-64 位')
    name = (data.typeName or '').strip()
    if not name:
        raise HTTPException(400, '类型名称不能为空')
    if len(name) > 64:
        raise HTTPException(400, '类型名称最长 64 字符')
    remark = (data.remark or '').strip() or None
    if remark is not None and len(remark) > 255:
        raise HTTPException(400, '备注最长 255 字符')
    return code, name, remark


def validate_item(data: DictItemInput) -> tuple[str, str, int | None, str | None]:
    key = (data.itemKey or '').strip()
    if not key:
        raise HTTPException(400, '字典项键不能为空')
    if len(key) > 128:
        raise HTTPException(400, '字典项键最长 128 字符')
    label = (data.itemLabel or '').strip()
    if not label:
        raise HTTPException(400, '字典项标签不能为空')
    if len(label) > 128:
        raise HTTPException(400, '字典项标签最长 128 字符')
    remark = (data.remark or '').strip() or None
    if remark is not None and len(remark) > 255:
        raise HTTPException(400, '备注最长 255 字符')
    return key, label, data.sort, remark


def require_type(db: Session, type_id: int) -> DictType:
    row = db.get(DictType, type_id)
    if row is None:
        raise HTTPException(404, f'字典类型不存在: {type_id}')
    return row


def require_item(db: Session, item_id: int) -> DictItem:
    row = db.get(DictItem, item_id)
    if row is None:
        raise HTTPException(404, f'字典项不存在: {item_id}')
    return row


@router.get('/types')
def list_types(_account: AdminAccount = Depends(can_view), db: Session = Depends(get_db)):
    rows = db.scalars(select(DictType).order_by(DictType.dict_type.asc())).all()
    counts = dict(db.execute(select(DictItem.dict_type, func.count()).group_by(DictItem.dict_type)).all())
    return result([type_view(row, counts.get(row.dict_type, 0)) for row in rows])


@router.post('/types')
def create_type(data: DictTypeInput, _account: AdminAccount = Depends(can_add), db: Session = Depends(get_db)):
    code, name, remark = validate_type(data)
    if db.scalar(select(DictType.id).where(DictType.dict_type == code)):
        raise HTTPException(409, f'字典类型已存在: {code}')
    timestamp = now_ms()
    db.add(DictType(dict_type=code, type_name=name, remark=remark,
                    enabled=True if data.enabled is None else data.enabled,
                    created_at_ms=timestamp, updated_at_ms=timestamp))
    db.commit()
    return result(None)


@router.put('/types/{type_id}')
def update_type(type_id: int, data: DictTypeInput, _account: AdminAccount = Depends(can_edit),
                db: Session = Depends(get_db)):
    row = require_type(db, type_id)
    code, name, remark = validate_type(data)
    if row.dict_type != code:
        raise HTTPException(400, f'字典类型编码不允许变更: {row.dict_type}')
    row.type_name = name
    row.remark = remark
    if data.enabled is not None:
        row.enabled = data.enabled
    row.updated_at_ms = now_ms()
    db.commit()
    return result(None)


@router.delete('/types/{type_id}')
def delete_type(type_id: int, _account: AdminAccount = Depends(can_delete), db: Session = Depends(get_db)):
    row = require_type(db, type_id)
    count = db.scalar(select(func.count()).select_from(DictItem).where(DictItem.dict_type == row.dict_type))
    if count:
        raise HTTPException(409, f'该类型下仍有 {count} 个字典项，请先删除字典项')
    db.delete(row)
    db.commit()
    return result(None)


@router.get('/items')
def list_items(dictType: str = Query(default=''), _account: AdminAccount = Depends(can_view),
               db: Session = Depends(get_db)):
    code = (dictType or '').strip()
    if not code:
        raise HTTPException(400, '缺少字典类型编码')
    rows = db.scalars(select(DictItem).where(DictItem.dict_type == code)
                      .order_by(DictItem.sort.asc(), DictItem.id.asc())).all()
    return result([item_view(row) for row in rows])


@router.post('/items')
def create_item(data: DictItemInput, dictType: str = Query(default=''),
                _account: AdminAccount = Depends(can_add), db: Session = Depends(get_db)):
    code = (dictType or '').strip()
    if not code:
        raise HTTPException(400, '缺少字典类型编码')
    if not db.scalar(select(DictType.id).where(DictType.dict_type == code)):
        raise HTTPException(404, f'字典类型不存在: {code}')
    key, label, sort, remark = validate_item(data)
    if db.scalar(select(DictItem.id).where(DictItem.dict_type == code, DictItem.item_key == key)):
        raise HTTPException(409, f'字典项已存在: {key}')
    timestamp = now_ms()
    db.add(DictItem(dict_type=code, item_key=key, item_label=label, sort=0 if sort is None else sort,
                    enabled=True if data.enabled is None else data.enabled, remark=remark,
                    created_at_ms=timestamp, updated_at_ms=timestamp))
    db.commit()
    return result(None)


@router.put('/items/{item_id}')
def update_item(item_id: int, data: DictItemInput, _account: AdminAccount = Depends(can_edit),
                db: Session = Depends(get_db)):
    row = require_item(db, item_id)
    key, label, sort, remark = validate_item(data)
    if key != row.item_key and db.scalar(select(DictItem.id).where(
            DictItem.dict_type == row.dict_type, DictItem.item_key == key, DictItem.id != item_id)):
        raise HTTPException(409, f'字典项已存在: {key}')
    row.item_key = key
    row.item_label = label
    if sort is not None:
        row.sort = sort
    if data.enabled is not None:
        row.enabled = data.enabled
    row.remark = remark
    row.updated_at_ms = now_ms()
    db.commit()
    return result(None)


@router.delete('/items/{item_id}')
def delete_item(item_id: int, _account: AdminAccount = Depends(can_delete), db: Session = Depends(get_db)):
    row = require_item(db, item_id)
    db.delete(row)
    db.commit()
    return result(None)


@router.get('/options/{dict_type}')
def dict_options(dict_type: str, _account: AdminAccount = Depends(current_admin), db: Session = Depends(get_db)):
    code = (dict_type or '').strip()
    if not code:
        raise HTTPException(400, '缺少字典类型编码')
    if not db.scalar(select(DictType.id).where(DictType.dict_type == code, DictType.enabled.is_(True))):
        return result([])
    rows = db.scalars(select(DictItem).where(DictItem.dict_type == code, DictItem.enabled.is_(True))
                      .order_by(DictItem.sort.asc(), DictItem.id.asc())).all()
    return result([{'value': row.item_key, 'label': row.item_label} for row in rows])
