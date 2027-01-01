"""登录页轮播图：本地存储、后台管理以及登录前公开拉取/出图。"""
import mimetypes
import re
import time
from datetime import datetime
from pathlib import Path, PurePosixPath
from uuid import uuid4

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .admin import require_permission, result
from .config import settings
from .db import get_db
from .models import AdminAccount, LoginCarouselImage

router = APIRouter(prefix='/api')
URL_PREFIX = '/api/login-images/'
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_IMAGE_COUNT = 10
MIN_WIDTH = 1280
MIN_HEIGHT = 720
ALLOWED_EXTENSIONS = frozenset({'png', 'jpg', 'jpeg', 'webp'})
OWNED_KEY_PATTERN = re.compile(
    r'^\d{6}/login-image-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.'
    r'(png|jpg|jpeg|webp)$')

can_view = require_permission('login-image:view', '没有登录页图片查看权限')
can_add = require_permission('login-image:add', '没有登录页图片上传权限')
can_edit = require_permission('login-image:edit', '没有登录页图片编辑权限')
can_delete = require_permission('login-image:delete', '没有登录页图片删除权限')


class EnabledInput(BaseModel):
    enabled: bool


class ReorderInput(BaseModel):
    ids: list[int]


def now_ms() -> int:
    return time.time_ns() // 1_000_000


def format_time(milliseconds: int) -> str:
    return datetime.fromtimestamp(milliseconds / 1000).strftime('%Y-%m-%d %H:%M:%S')


def image_view(item: LoginCarouselImage) -> dict:
    return {
        'id': item.id, 'imageName': item.image_name or '', 'imageUrl': item.image_url,
        'sortOrder': item.sort_order, 'enabled': bool(item.enabled),
        'createTime': format_time(item.created_at_ms), 'updateTime': format_time(item.updated_at_ms),
    }


def extract_extension(file_name: str | None) -> str:
    if not file_name or '.' not in file_name:
        raise HTTPException(400, '文件名缺少扩展名')
    extension = file_name.rsplit('.', 1)[-1].lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise HTTPException(400, '仅支持 png/jpg/jpeg/webp 格式图片')
    return extension


def png_dimensions(data: bytes) -> tuple[int, int]:
    if len(data) < 24 or data[12:16] != b'IHDR':
        raise ValueError('invalid png')
    return int.from_bytes(data[16:20], 'big'), int.from_bytes(data[20:24], 'big')


def jpeg_dimensions(data: bytes) -> tuple[int, int]:
    index = 2
    length = len(data)
    while index + 4 <= length:
        if data[index] != 0xFF:
            raise ValueError('invalid jpeg marker')
        while index < length and data[index] == 0xFF:
            index += 1
        if index >= length:
            break
        marker = data[index]
        index += 1
        if marker in (0xD8, 0xD9, 0x01) or 0xD0 <= marker <= 0xD7:
            continue
        if index + 2 > length:
            break
        segment_length = int.from_bytes(data[index:index + 2], 'big')
        if segment_length < 2 or index + segment_length > length:
            break
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            if segment_length < 7:
                raise ValueError('invalid jpeg sof')
            height = int.from_bytes(data[index + 3:index + 5], 'big')
            width = int.from_bytes(data[index + 5:index + 7], 'big')
            return width, height
        index += segment_length
    raise ValueError('jpeg dimensions missing')


def check_min_resolution(data: bytes, extension: str) -> None:
    # JDK ImageIO 不识别 webp，解不出尺寸时放行，与 Java 基线一致。
    if extension == 'webp':
        return
    try:
        if data.startswith(b'\x89PNG\r\n\x1a\n'):
            width, height = png_dimensions(data)
        elif data.startswith(b'\xff\xd8'):
            width, height = jpeg_dimensions(data)
        else:
            raise ValueError('unsupported image')
    except ValueError:
        raise HTTPException(400, '图片读取失败') from None
    if width < MIN_WIDTH or height < MIN_HEIGHT:
        raise HTTPException(400, f'图片分辨率过低（{width}×{height}），背景图会铺满整屏，'
                                 f'低于 {MIN_WIDTH}×{MIN_HEIGHT} 会被拉伸模糊，请换高清图')


def store_image(data: bytes, extension: str) -> str:
    month = datetime.now().strftime('%Y%m')
    key = f'{month}/login-image-{uuid4()}.{extension}'
    root = Path(settings.login_image_dir).expanduser().resolve()
    target = root.joinpath(*key.split('/'))
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + '.tmp')
    try:
        temporary.write_bytes(data)
        temporary.replace(target)
    finally:
        if temporary.exists():
            temporary.unlink(missing_ok=True)
    return key


def resolve_image_path(key: str) -> Path | None:
    if not key or '\\' in key:
        return None
    relative = PurePosixPath(key)
    if relative.is_absolute() or any(part in ('', '.', '..') for part in relative.parts):
        return None
    root = Path(settings.login_image_dir).expanduser().resolve()
    candidate = (root / Path(*relative.parts)).resolve()
    if not candidate.is_relative_to(root):
        return None
    return candidate if candidate.is_file() else None


def delete_stored_image(image_url: str) -> None:
    if not image_url or not image_url.startswith(URL_PREFIX):
        return
    key = image_url[len(URL_PREFIX):]
    try:
        target = resolve_image_path(key)
        if target is not None:
            target.unlink(missing_ok=True)
    except OSError:
        pass


def ordered_images(db: Session) -> list[LoginCarouselImage]:
    return list(db.scalars(select(LoginCarouselImage).order_by(
        LoginCarouselImage.sort_order.asc(), LoginCarouselImage.id.asc())).all())


@router.get('/login-images/list')
def public_login_images(db: Session = Depends(get_db)):
    urls = [item.image_url for item in ordered_images(db) if item.enabled]
    return result(urls)


@router.get('/login-images/{key:path}')
def public_login_image(key: str, db: Session = Depends(get_db)):
    image_url = URL_PREFIX + key
    owned = bool(OWNED_KEY_PATTERN.match(key))
    referenced = db.scalar(select(LoginCarouselImage.id).where(LoginCarouselImage.image_url == image_url))
    if not owned and not referenced:
        raise HTTPException(404, '图片不存在')
    path = resolve_image_path(key)
    if path is None:
        raise HTTPException(404, '图片不存在')
    media_type = mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
    return Response(content=path.read_bytes(), media_type=media_type,
                    headers={'Cache-Control': 'public, max-age=604800'})


@router.get('/system/login-image')
def list_login_images(_account: AdminAccount = Depends(can_view), db: Session = Depends(get_db)):
    return result([image_view(item) for item in ordered_images(db)])


@router.post('/system/login-image')
async def upload_login_image(file: UploadFile = File(...), _account: AdminAccount = Depends(can_add),
                             db: Session = Depends(get_db)):
    existing = ordered_images(db)
    if len(existing) >= MAX_IMAGE_COUNT:
        raise HTTPException(400, f'轮播图数量已达上限 {MAX_IMAGE_COUNT} 张，请先删除旧图')
    data = await file.read()
    if not data:
        raise HTTPException(400, '请选择要上传的图片')
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(400, '图片大小超过 5MB 限制')
    original_name = Path(file.filename or '').name[:255]
    extension = extract_extension(file.filename)
    check_min_resolution(data, extension)
    key = store_image(data, extension)
    timestamp = now_ms()
    next_sort = existing[-1].sort_order + 1 if existing else 1
    item = LoginCarouselImage(image_name=original_name, image_url=URL_PREFIX + key,
                              sort_order=next_sort, enabled=True,
                              created_at_ms=timestamp, updated_at_ms=timestamp)
    db.add(item)
    try:
        db.commit()
    except Exception:
        db.rollback()
        delete_stored_image(item.image_url)
        raise
    db.refresh(item)
    return result(image_view(item))


@router.put('/system/login-image/{image_id}/enabled')
def update_login_image_enabled(image_id: int, data: EnabledInput,
                               _account: AdminAccount = Depends(can_edit), db: Session = Depends(get_db)):
    item = db.get(LoginCarouselImage, image_id)
    if item is None:
        raise HTTPException(404, f'轮播图不存在: {image_id}')
    item.enabled = data.enabled
    item.updated_at_ms = now_ms()
    db.commit()
    return result(None)


@router.put('/system/login-image/reorder')
def reorder_login_images(data: ReorderInput, _account: AdminAccount = Depends(can_edit),
                         db: Session = Depends(get_db)):
    existing = ordered_images(db)
    existing_ids = {item.id for item in existing}
    request_ids = {item for item in data.ids if item is not None}
    if existing_ids != request_ids:
        raise HTTPException(400, '排序列表与当前数据不一致，请刷新后重试')
    timestamp = now_ms()
    for index, image_id in enumerate(data.ids):
        item = db.get(LoginCarouselImage, image_id)
        if item is not None:
            item.sort_order = index + 1
            item.updated_at_ms = timestamp
    db.commit()
    return result(None)


@router.delete('/system/login-image/{image_id}')
def delete_login_image(image_id: int, _account: AdminAccount = Depends(can_delete),
                       db: Session = Depends(get_db)):
    item = db.get(LoginCarouselImage, image_id)
    if item is None:
        raise HTTPException(404, f'轮播图不存在: {image_id}')
    image_url = item.image_url
    db.delete(item)
    db.commit()
    delete_stored_image(image_url)
    return result(None)
