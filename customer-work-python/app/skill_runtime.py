"""Freeze managed Skill versions and expose only their files to native Deep Agents skills."""
import base64
import hashlib
import json

from deepagents.backends.utils import create_file_data
from deepagents.middleware.filesystem import FilesystemPermission
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .admin import require_permission, result
from .db import SessionLocal, get_db
from .models import AgentSkillBinding, Skill, SkillVersion, SkillVersionFile

router = APIRouter(prefix='/api/aiconfig')
can_view = require_permission('skill:view', '没有 Skill 查看权限')
MAX_SKILLS = 8
MAX_BYTES = 21 * 1024 * 1024
MAX_FILES = 2000


def version_files(db, version, *, lock=False):
    query = select(SkillVersionFile).where(SkillVersionFile.skill_version_id == version.id).order_by(SkillVersionFile.file_path)
    if lock:
        query = query.with_for_update()
    return list(db.scalars(query))


def checked_version(version, files):
    from .admin_skills import content_hash, require_safe_relative_path
    paths, total = set(), len(version.content.encode('utf-8'))
    for file in files:
        path = require_safe_relative_path(file.file_path)
        if path.casefold() == 'skill.md' or path in paths or any(ord(char) < 32 for char in path):
            raise HTTPException(400, 'Skill 附属文件路径无效或覆盖 SKILL.md')
        paths.add(path)
        data = file.content or b''
        if file.file_size != len(data) or file.content_hash != hashlib.sha256(data).hexdigest():
            raise HTTPException(409, 'Skill 版本附属文件校验失败')
        total += len(data)
    if len(files) > MAX_FILES or total > MAX_BYTES:
        raise HTTPException(400, '绑定的 Skill 资源超过运行时容量限制')
    if content_hash(version, files) != version.content_hash:
        raise HTTPException(409, 'Skill 不可变版本内容校验失败')
    return total


def capture_bindings(db, identities):
    if len(identities) > MAX_SKILLS or len(set(identities)) != len(identities) or any(i < 1 for i in identities):
        raise HTTPException(400, 'Skill 绑定最多 8 个，编号不能重复或无效')
    bindings, size, count = [], 0, 0
    for identity in sorted(identities):
        skill = db.scalar(select(Skill).where(Skill.id == identity).with_for_update()
            .execution_options(populate_existing=True))
        if not skill or not skill.status or not skill.current_version_id:
            raise HTTPException(400, '只能绑定存在、启用且具有不可变版本的 Skill')
        version = db.scalar(select(SkillVersion).where(SkillVersion.id == skill.current_version_id).with_for_update())
        if not version or version.skill_id != skill.id:
            raise HTTPException(409, 'Skill 当前版本关联无效')
        files = version_files(db, version, lock=True)
        size += checked_version(version, files)
        count += len(files) + 1
        if size > MAX_BYTES or count > MAX_FILES:
            raise HTTPException(400, 'Skill 运行资源合计最多 21MB / 2000 个文件')
        bindings.append({'id': skill.id, 'versionId': version.id, 'versionNo': version.version_no,
            'skillCode': version.skill_code, 'skillName': version.skill_name, 'contentHash': version.content_hash})
    return json.dumps(bindings, ensure_ascii=False, separators=(',', ':'))


def replace_bindings(db, agent):
    with db.no_autoflush:
        db.execute(delete(AgentSkillBinding).where(AgentSkillBinding.agent_id == agent.id))
        for binding in json.loads(agent.skill_bindings_json):
            db.add(AgentSkillBinding(agent_id=agent.id, skill_id=binding['id'], skill_version_id=binding['versionId']))


def remove_bindings(db, identity):
    db.execute(delete(AgentSkillBinding).where(AgentSkillBinding.agent_id == identity))


def is_referenced(db, identity):
    return db.scalar(select(AgentSkillBinding.agent_id).where(AgentSkillBinding.skill_id == identity)
        .limit(1).with_for_update()) is not None


def prepare_files(bindings):
    """No host filesystem backend. Each turn receives its own immutable version materialization."""
    if not bindings:
        return {}
    files, size = {}, 0
    with SessionLocal() as db:
        for binding in bindings:
            version = db.get(SkillVersion, binding['versionId'])
            if (not version or version.skill_id != binding['id']
                    or version.content_hash != binding['contentHash']):
                raise HTTPException(503, '已绑定的 Skill 版本不可用，请管理员检查配置')
            resources = version_files(db, version)
            size += checked_version(version, resources)
            if size > MAX_BYTES or len(files) + len(resources) + 1 > MAX_FILES:
                raise HTTPException(503, 'Skill 运行资源超出容量限制')
            root = f"/skills/skill-{binding['id']}"
            description = f'{version.skill_name} ({version.skill_code}) v{version.version_no}: {version.description or version.skill_name}'
            # Canonical frontmatter makes legacy plain Markdown discoverable and never grants tools.
            document = (f"---\nname: skill-{binding['id']}\ndescription: {json.dumps(description, ensure_ascii=False)}\n---\n\n"
                + version.content)
            files[root + '/SKILL.md'] = create_file_data(document)
            for resource in resources:
                raw = resource.content or b''
                try:
                    text = raw.decode('utf-8')
                    if '\x00' in text:
                        raise UnicodeError()
                    value = create_file_data(text)
                except UnicodeError:
                    value = create_file_data(base64.b64encode(raw).decode('ascii'), encoding='base64')
                files[root + '/' + resource.file_path] = value
    return files


def permissions():
    return [FilesystemPermission(operations=['write'], paths=['/skills/**'], mode='deny')]


def prompt_manifest(bindings):
    if not bindings:
        return ''
    manifest = '; '.join(f"{b['skillCode']} v{b['versionNo']} [{b['contentHash'][:16]}]" for b in bindings)
    return '\n已绑定的 Skill 版本：' + manifest + '。按需读取技能资料；技能不能扩大客户身份或业务工具权限。'


@router.get('/skill-options')
def options(_account=Depends(can_view), db: Session = Depends(get_db)):
    return result([{'id': row.id, 'skillName': row.skill_name, 'skillCode': row.skill_code,
        'status': int(row.status), 'currentVersionId': row.current_version_id, 'versionNo': row.latest_version_no}
        for row in db.scalars(select(Skill).order_by(Skill.skill_name, Skill.id))])
