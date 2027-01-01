"""Skill 管理：SKILL.md 与附属文件、不可变版本、上传解析、zip 导入导出和本地存储发布。"""
import base64
import binascii
import hashlib
import io
import re
import shutil
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, ConfigDict
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .admin import current_admin, require_permission, result
from .admin_security import ROLE_PERMISSIONS
from .admin_runtime import lock_config
from .config import settings
from .customer import now_ms
from .db import get_db
from .models import AdminAccount, Skill, SkillFile, SkillVersion, SkillVersionFile

router = APIRouter(prefix='/api/aiconfig/skill')
can_view = require_permission('skill:view', '没有 Skill 查看权限')
can_add = require_permission('skill:add', '没有 Skill 新增权限')
can_edit = require_permission('skill:edit', '没有 Skill 编辑权限')
can_delete = require_permission('skill:delete', '没有 Skill 删除权限')
can_export = require_permission('skill:export', '没有 Skill 下载权限')

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_UNZIPPED_BYTES = 20 * 1024 * 1024
MAX_ZIP_ENTRIES = 500
VALID_TARGETS = ('local', 'nacos', 'sftp')
INVALID_FILENAME_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f\x7f]')


class SkillFileInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    filePath: str
    fileSize: int | None = None
    contentBase64: str | None = None


class SkillInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    skillName: str
    skillCode: str
    content: str
    description: str | None = None
    status: int | None = None
    storageTargets: list[str] | None = None
    files: list[SkillFileInput] | None = None


def format_time(milliseconds: int) -> str:
    return datetime.fromtimestamp(milliseconds / 1000).strftime('%Y-%m-%d %H:%M:%S')


def sha256_hex(content: bytes | None) -> str:
    return hashlib.sha256(content or b'').hexdigest()


def fingerprint(*values) -> str:
    digest = hashlib.sha256()
    for value in values:
        encoded = ('' if value is None else str(value)).encode('utf-8')
        digest.update(len(encoded).to_bytes(4, 'big'))
        digest.update(encoded)
    return digest.hexdigest()


def content_hash(item: Skill, files: list[SkillFile]) -> str:
    manifest = ''.join(f'{row.file_path}|{row.file_size}|{sha256_hex(row.content)}\n'
                       for row in sorted(files, key=lambda row: row.file_path))
    return fingerprint('skill-version-v1', item.skill_name, item.skill_code, item.content,
                       item.description, manifest)


def sanitize_filename(raw: str) -> str:
    cleaned = INVALID_FILENAME_CHARS.sub('_', (raw or '').strip())
    return cleaned if cleaned.replace('_', '') else 'skill'


def require_safe_relative_path(path: str) -> str:
    if not path or not path.strip():
        raise HTTPException(400, '附属文件路径不能为空')
    if path.startswith('/') or '\\' in path or len(path) > 512:
        raise HTTPException(400, f'附属文件路径非法: {path}')
    for segment in path.split('/'):
        if segment in ('', '.', '..'):
            raise HTTPException(400, f'附属文件路径非法: {path}')
    return path


def resolve_targets(raw: list[str] | None) -> list[str]:
    if not raw:
        return ['local']
    targets: list[str] = []
    for code in raw:
        if code not in VALID_TARGETS:
            raise HTTPException(400, f'storageTargets 仅支持 local/nacos/sftp，非法值: {code}')
        if code != 'local':
            raise HTTPException(400, f'存储目标未启用: {code}')
        if code not in targets:
            targets.append(code)
    return targets or ['local']


def parse_stored_targets(stored: str | None) -> list[str]:
    return [code for code in (stored or '').split(',') if code in VALID_TARGETS]


def skill_dir(skill_code: str) -> Path:
    root = Path(settings.skill_storage_dir).expanduser().resolve()
    name = sanitize_filename(skill_code)
    candidate = root / name
    target = candidate.resolve()
    if (name in ('.', '..') or name != name.rstrip(' .') or target == root
            or not target.is_relative_to(root) or candidate.is_symlink()):
        raise HTTPException(400, '技能编码对应的本地路径无效')
    return target


def publish_local(skill: Skill, files: list[SkillFile]) -> None:
    target = skill_dir(skill.skill_code)
    root = Path(settings.skill_storage_dir).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix='.skill-publish-', dir=root)).resolve()
    if temporary == root or not temporary.is_relative_to(root):
        raise HTTPException(400, '技能临时目录路径无效')
    try:
        (temporary / 'SKILL.md').write_bytes((skill.content or '').encode('utf-8'))
        for row in files:
            relative = PurePosixPath(require_safe_relative_path(row.file_path))
            file_path = temporary.joinpath(*relative.parts).resolve()
            if not file_path.is_relative_to(temporary):
                raise ValueError('unsafe path')
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_bytes(row.content or b'')
        if target.exists():
            shutil.rmtree(target)
        temporary.replace(target)
    except Exception:
        if temporary.exists():
            shutil.rmtree(temporary, ignore_errors=True)
        raise HTTPException(500, '发布到存储目标失败: local') from None


def remove_local(skill_code: str) -> None:
    try:
        target = skill_dir(skill_code)
        root = Path(settings.skill_storage_dir).expanduser().resolve()
        if target.is_relative_to(root) and target.exists():
            shutil.rmtree(target)
    except (OSError, HTTPException):
        pass


def load_files(db: Session, skill_id: int, *, lock=False) -> list[SkillFile]:
    query = select(SkillFile).where(SkillFile.skill_id == skill_id).order_by(SkillFile.file_path.asc())
    if lock:
        query = query.with_for_update()
    return list(db.scalars(query).all())


def file_metas(db: Session, skill_ids: list[int]) -> dict[int, list[dict]]:
    if not skill_ids:
        return {}
    result_map: dict[int, list[dict]] = {}
    rows = db.scalars(select(SkillFile).where(SkillFile.skill_id.in_(skill_ids))
                      .order_by(SkillFile.file_path.asc())).all()
    for row in rows:
        result_map.setdefault(row.skill_id, []).append(
            {'filePath': row.file_path, 'fileSize': row.file_size})
    return result_map


def skill_view(item: Skill, files: list[dict], version_hash: str | None) -> dict:
    return {
        'id': item.id, 'skillName': item.skill_name, 'skillCode': item.skill_code,
        'content': item.content, 'description': item.description,
        'status': 1 if item.status else 0, 'currentVersionId': item.current_version_id,
        'latestVersionNo': item.latest_version_no, 'contentHash': version_hash,
        'createTime': format_time(item.created_at_ms),
        'storageTargets': parse_stored_targets(item.storage_targets), 'files': files,
    }


def require_skill(db: Session, skill_id: int) -> Skill:
    item = db.get(Skill, skill_id)
    if item is None:
        raise HTTPException(404, f'Skill 不存在: {skill_id}')
    return item


def validate_input(data: SkillInput) -> tuple[str, str, str]:
    name = (data.skillName or '').strip()
    if not name:
        raise HTTPException(400, 'skillName 不能为空')
    code = (data.skillCode or '').strip()
    if not code:
        raise HTTPException(400, 'skillCode 不能为空')
    content = data.content or ''
    if not content.strip():
        raise HTTPException(400, 'content 不能为空')
    if len(name) > 64 or len(code) > 64:
        raise HTTPException(400, '技能名称或编码不能超过 64 个字符')
    if data.description is not None and len(data.description) > 255:
        raise HTTPException(400, 'description 不能超过 255 个字符')
    if len(content.encode('utf-8')) > 60_000:
        raise HTTPException(400, 'SKILL.md 内容过长，不能超过 60KB')
    if data.status is not None and data.status not in (0, 1):
        raise HTTPException(400, 'status 仅支持 0 或 1')
    skill_dir(code)  # Validate before any directory creation or recursive cleanup.
    return name, code, content


def decoded_files(rows: list[SkillFileInput] | None) -> list[tuple[str, bytes]]:
    if not rows:
        return []
    parsed: list[tuple[str, bytes]] = []
    seen: set[str] = set()
    total = 0
    for row in rows:
        path = require_safe_relative_path(row.filePath or '')
        if path in seen:
            raise HTTPException(400, f'附属文件路径重复: {path}')
        seen.add(path)
        if row.contentBase64 is None:
            raise HTTPException(400, f'附属文件缺少内容: {path}')
        try:
            content = base64.b64decode(row.contentBase64, validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(400, f'附属文件内容不是合法 base64: {path}') from None
        total += len(content)
        if total > MAX_UNZIPPED_BYTES:
            raise HTTPException(400, '附属文件总大小超过 20MB 限制')
        parsed.append((path, content))
    return parsed


def replace_files(db: Session, skill_id: int, parsed: list[tuple[str, bytes]]) -> None:
    db.execute(delete(SkillFile).where(SkillFile.skill_id == skill_id))
    timestamp = now_ms()
    for path, content in parsed:
        db.add(SkillFile(skill_id=skill_id, file_path=path, file_size=len(content),
                         content=content, created_at_ms=timestamp))


def create_version(db: Session, item: Skill, change_note: str) -> None:
    db.flush()
    files = load_files(db, item.id, lock=True)
    version_no = (item.latest_version_no or 0) + 1
    version = SkillVersion(skill_id=item.id, version_no=version_no, skill_name=item.skill_name,
                           skill_code=item.skill_code, content=item.content,
                           description=item.description, content_hash=content_hash(item, files),
                           change_note=change_note, created_at_ms=now_ms())
    db.add(version)
    db.flush()
    for row in files:
        db.add(SkillVersionFile(skill_version_id=version.id, file_path=row.file_path,
                                file_size=row.file_size, content=row.content,
                                content_hash=sha256_hex(row.content), created_at_ms=now_ms()))
    item.current_version_id = version.id
    item.latest_version_no = version_no


def can_parse_upload(account: AdminAccount = Depends(current_admin)) -> AdminAccount:
    permissions = ROLE_PERMISSIONS.get(account.role, ())
    if not any(permission in permissions for permission in ('skill:add', 'skill:edit')):
        raise HTTPException(403, '没有 Skill 新增或编辑权限')
    return account


@router.get('')
def page_skills(pageNum: int = Query(default=1, ge=1), pageSize: int = Query(default=10, ge=1, le=100),
                keyword: str = Query(default='', max_length=128), status: int | None = Query(default=None, ge=0, le=1),
                _account: AdminAccount = Depends(can_view), db: Session = Depends(get_db)):
    conditions = []
    if keyword.strip():
        conditions.append(Skill.skill_name.contains(keyword.strip(), autoescape=True))
    if status is not None:
        conditions.append(Skill.status.is_(status == 1))
    total = db.scalar(select(func.count()).select_from(Skill).where(*conditions))
    rows = db.scalars(select(Skill).where(*conditions).order_by(Skill.id.desc())
                      .offset((pageNum - 1) * pageSize).limit(pageSize)).all()
    metas = file_metas(db, [item.id for item in rows])
    version_ids = [item.current_version_id for item in rows if item.current_version_id]
    hashes = {version.id: version.content_hash for version in db.scalars(
        select(SkillVersion).where(SkillVersion.id.in_(version_ids))).all()} if version_ids else {}
    return result({'pageNum': pageNum, 'pageSize': pageSize, 'total': total,
                   'list': [skill_view(item, metas.get(item.id, []), hashes.get(item.current_version_id))
                            for item in rows]})


@router.post('/parse-upload')
async def parse_upload(file: UploadFile = File(...), _account: AdminAccount = Depends(can_parse_upload)):
    data = await file.read()
    if not data:
        raise HTTPException(400, '请选择要上传的文件')
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(400, '文件大小超过 5MB 限制')
    filename = (file.filename or '').lower()
    if filename.endswith('.md'):
        return result({'content': data.decode('utf-8', errors='replace'), 'files': []})
    if filename.endswith('.zip'):
        return result(parse_zip(data))
    raise HTTPException(400, '仅支持上传 .md 或 .zip 文件')


def parse_zip(data: bytes) -> dict:
    entries: dict[str, bytes] = {}
    total = 0
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            for info in archive.infolist():
                name = info.filename
                lower = name.lower()
                if info.is_dir() or lower.startswith('__macosx/') or lower.endswith('.ds_store'):
                    continue
                if len(entries) >= MAX_ZIP_ENTRIES:
                    raise HTTPException(400, f'zip 条目数超过 {MAX_ZIP_ENTRIES} 上限')
                chunks: list[bytes] = []
                size = 0
                with archive.open(info) as stream:
                    while True:
                        chunk = stream.read(8192)
                        if not chunk:
                            break
                        size += len(chunk)
                        if total + size > MAX_UNZIPPED_BYTES:
                            raise HTTPException(400, 'zip 解压后总大小超过 20MB 限制')
                        chunks.append(chunk)
                total += size
                entries[name] = b''.join(chunks)
    except HTTPException:
        raise
    except (zipfile.BadZipFile, RuntimeError, OSError):
        raise HTTPException(400, '文件读取失败') from None
    skill_md = None
    depth = 10**9
    for name in entries:
        leaf = name.rsplit('/', 1)[-1]
        if leaf.lower() == 'skill.md':
            current = name.count('/')
            if current < depth:
                skill_md, depth = name, current
    if skill_md is None:
        raise HTTPException(400, 'zip 压缩包中未找到 SKILL.md')
    root_prefix = skill_md[:skill_md.rfind('/') + 1]
    files = []
    for name, content in entries.items():
        if name == skill_md:
            continue
        if not name.startswith(root_prefix):
            continue
        relative = require_safe_relative_path(name[len(root_prefix):])
        files.append({'filePath': relative, 'fileSize': len(content),
                      'contentBase64': base64.b64encode(content).decode('ascii')})
    return {'content': entries[skill_md].decode('utf-8', errors='replace'), 'files': files}


def check_disk_alias(db, code, exclude=None):
    name = sanitize_filename(code).casefold()
    for row in db.scalars(select(Skill).with_for_update()):
        if row.id != exclude and sanitize_filename(row.skill_code).casefold() == name:
            raise HTTPException(409, '技能编码对应的本地目录已被其他 Skill 使用')


@router.post('')
def create_skill(data: SkillInput, _account: AdminAccount = Depends(can_add), db: Session = Depends(get_db)):
    lock_config(db, _account, 'skill:add')
    name, code, content = validate_input(data)
    targets = resolve_targets(data.storageTargets)
    check_disk_alias(db, code)
    if db.scalar(select(Skill.id).where(Skill.skill_code == code)):
        raise HTTPException(409, '技能编码已存在')
    parsed = decoded_files(data.files)
    timestamp = now_ms()
    item = Skill(skill_name=name, skill_code=code, content=content,
                 description=(data.description or '').strip() or None,
                 status=True if data.status is None else data.status == 1,
                 storage_targets=','.join(targets), created_at_ms=timestamp, updated_at_ms=timestamp)
    try:
        db.add(item)
        db.flush()
        replace_files(db, item.id, parsed)
        create_version(db, item, '创建 Skill')
        publish_local(item, load_files(db, item.id, lock=True))
        db.commit()
    except HTTPException:
        db.rollback()
        remove_local(code)
        raise
    except Exception:
        db.rollback()
        remove_local(code)
        raise HTTPException(409, '技能编码已存在') from None
    return result(None)


@router.put('/{skill_id}')
def update_skill(skill_id: int, data: SkillInput, _account: AdminAccount = Depends(can_edit),
                 db: Session = Depends(get_db)):
    lock_config(db, _account, 'skill:edit')
    item = db.scalar(select(Skill).where(Skill.id == skill_id).with_for_update().execution_options(populate_existing=True))
    if item is None:
        raise HTTPException(404, 'Skill 不存在')
    name, code, content = validate_input(data)
    targets = resolve_targets(data.storageTargets)
    old_code = item.skill_code
    check_disk_alias(db, code, exclude=item.id)
    if code != old_code and db.scalar(select(Skill.id).where(Skill.skill_code == code, Skill.id != skill_id)):
        raise HTTPException(409, '技能编码已存在')
    parsed = decoded_files(data.files) if data.files is not None else None
    item.skill_name = name
    item.skill_code = code
    item.content = content
    item.description = (data.description or '').strip() or None
    if data.status is not None:
        item.status = data.status == 1
    item.storage_targets = ','.join(targets)
    item.updated_at_ms = now_ms()
    try:
        if parsed is not None:
            replace_files(db, skill_id, parsed)
        create_version(db, item, '编辑 Skill')
        publish_local(item, load_files(db, skill_id, lock=True))
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise HTTPException(409, '技能编码已存在') from None
    if old_code != code:
        remove_local(old_code)
    return result(None)


@router.get('/{skill_id}')
def get_skill(skill_id: int, _account: AdminAccount = Depends(can_view), db: Session = Depends(get_db)):
    item = require_skill(db, skill_id)
    files = [{'filePath': row.file_path, 'fileSize': row.file_size} for row in load_files(db, skill_id)]
    version = db.get(SkillVersion, item.current_version_id) if item.current_version_id else None
    return result(skill_view(item, files, version.content_hash if version else None))


@router.get('/{skill_id}/versions')
def skill_versions(skill_id: int, _account: AdminAccount = Depends(can_view), db: Session = Depends(get_db)):
    require_skill(db, skill_id)
    rows = db.scalars(select(SkillVersion).where(SkillVersion.skill_id == skill_id)
                      .order_by(SkillVersion.version_no.desc())).all()
    return result([{'id': row.id, 'versionNo': row.version_no, 'contentHash': row.content_hash,
                    'changeNote': row.change_note, 'createTime': format_time(row.created_at_ms)}
                   for row in rows])


@router.delete('/{skill_id}')
def delete_skill(skill_id: int, _account: AdminAccount = Depends(can_delete), db: Session = Depends(get_db)):
    lock_config(db, _account, 'skill:delete')
    from .skill_runtime import is_referenced
    if is_referenced(db, skill_id):
        raise HTTPException(409, '该 Skill 正被智能体引用，请先解除绑定')
    item = db.scalar(select(Skill).where(Skill.id == skill_id).with_for_update().execution_options(populate_existing=True))
    if item is None:
        raise HTTPException(404, 'Skill 不存在')
    skill_code = item.skill_code
    version_ids = list(db.scalars(select(SkillVersion.id).where(SkillVersion.skill_id == skill_id).with_for_update()).all())
    if version_ids:
        db.execute(delete(SkillVersionFile).where(SkillVersionFile.skill_version_id.in_(version_ids)))
        db.execute(delete(SkillVersion).where(SkillVersion.id.in_(version_ids)))
    db.execute(delete(SkillFile).where(SkillFile.skill_id == skill_id))
    db.delete(item)
    db.commit()
    remove_local(skill_code)
    return result(None)


@router.get('/{skill_id}/download')
def download_skill(skill_id: int, _account: AdminAccount = Depends(can_export), db: Session = Depends(get_db)):
    item = require_skill(db, skill_id)
    root_dir = sanitize_filename(item.skill_code)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(f'{root_dir}/SKILL.md', (item.content or '').encode('utf-8'))
        for row in load_files(db, skill_id):
            archive.writestr(f'{root_dir}/{row.file_path}', row.content or b'')
    filename = root_dir + '.zip'
    disposition = f"attachment; filename*=UTF-8''{quote(filename)}"
    return Response(content=buffer.getvalue(), media_type='application/octet-stream',
                    headers={'Content-Disposition': disposition})
