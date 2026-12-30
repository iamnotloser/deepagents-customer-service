import mimetypes
from datetime import datetime
from pathlib import Path, PurePosixPath
from uuid import uuid4

from .config import settings

MAX_AVATAR_SIZE_BYTES = 2 * 1024 * 1024
ALLOWED_EXTENSIONS = frozenset({'png', 'jpg', 'jpeg', 'gif'})
URL_PREFIX = '/api/avatars/'


class AvatarValidationError(ValueError):
    """头像不满足上传或访问前置条件，由路由转换成对应 HTTP 状态码。"""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def validate_file_name(file_name: str) -> str:
    """只接受 Java 基线约定的头像扩展名，返回规范化扩展名。"""
    if not file_name or not file_name.strip():
        raise AvatarValidationError('文件名缺少扩展名')
    dot = file_name.rfind('.')
    if dot < 0 or dot == len(file_name) - 1:
        raise AvatarValidationError('文件名缺少扩展名')
    extension = file_name[dot + 1:].lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise AvatarValidationError('仅支持 png/jpg/jpeg/gif 格式头像')
    return extension


def store_avatar(data: bytes, extension: str) -> tuple[str, str]:
    """以服务端生成的 UUID 路径落盘，返回存储 key 和可公开访问的相对 URL。"""
    if not data:
        raise AvatarValidationError('头像文件为空')
    if len(data) > MAX_AVATAR_SIZE_BYTES:
        raise AvatarValidationError(
            f'头像文件超过大小限制（{MAX_AVATAR_SIZE_BYTES} bytes）', 413
        )
    if extension not in ALLOWED_EXTENSIONS:
        raise AvatarValidationError('仅支持 png/jpg/jpeg/gif 格式头像')

    month = datetime.now().strftime('%Y%m')
    storage_path = f'{month}/{uuid4().hex}.{extension}'
    root = Path(settings.avatar_dir).expanduser().resolve()
    target = root.joinpath(*storage_path.split('/'))
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + '.tmp')
    try:
        temporary.write_bytes(data)
        temporary.replace(target)
    finally:
        if temporary.exists():
            temporary.unlink(missing_ok=True)
    return storage_path, URL_PREFIX + storage_path


def resolve_avatar_path(key: str) -> Path | None:
    """把公开 URL 剩余路径安全映射到头像目录；拒绝绝对路径、穿越和越界符号链接。"""
    if not key or key.startswith('/') or '\\' in key:
        raise AvatarValidationError('非法的头像路径')
    relative = PurePosixPath(key)
    if relative.is_absolute() or any(part in ('', '.', '..') for part in relative.parts):
        raise AvatarValidationError('非法的头像路径')
    if relative.suffix.lower().lstrip('.') not in ALLOWED_EXTENSIONS:
        raise AvatarValidationError('非法的头像路径')

    root = Path(settings.avatar_dir).expanduser().resolve()
    candidate = (root / Path(*relative.parts)).resolve()
    if not candidate.is_relative_to(root):
        raise AvatarValidationError('非法的头像路径')
    return candidate if candidate.is_file() else None


def delete_avatar(storage_path: str) -> None:
    """数据库更新失败时尽力清理刚写入的头像，避免留下无主文件。"""
    try:
        relative = PurePosixPath(storage_path)
        if relative.is_absolute() or any(part in ('', '.', '..') for part in relative.parts):
            return
        root = Path(settings.avatar_dir).expanduser().resolve()
        target = (root / Path(*relative.parts)).resolve()
        if target.is_relative_to(root):
            target.unlink(missing_ok=True)
    except OSError:
        pass


def content_type(path: Path) -> str:
    return mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
