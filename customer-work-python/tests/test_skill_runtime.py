import asyncio
import base64
from dataclasses import replace
from typing import Any

import pytest
from deepagents.backends.utils import file_data_to_string
from fastapi import HTTPException
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field
from sqlalchemy import select

from test_customer_flow import client, ORIGINAL_AGENT_ANSWER
from test_runtime_config import management, create_agent, create_model
from test_mcp_drafts import save_draft
from app import admin_skills, agent, runtime_config, skill_runtime
from app.db import SessionLocal
from app.models import AgentSkillBinding, Skill, SkillVersion, SkillVersionFile


@pytest.fixture
def skill_management(management, monkeypatch, tmp_path):
    client, auth, operator, env = management
    monkeypatch.setattr(admin_skills, 'settings', replace(env, skill_storage_dir=str(tmp_path / 'skills')))
    return client, auth, operator, env, tmp_path


def skill_payload(code='order-policy', body='PINNED-V1', reference='REFERENCE-V1', status=1):
    return {'skillName': '订单售后步骤', 'skillCode': code, 'content': '# 售后步骤\n' + body,
        'description': '处理售后咨询时按需阅读的步骤与参考资料', 'status': status, 'storageTargets': ['local'],
        'files': [{'filePath': 'references/policy.txt', 'contentBase64': base64.b64encode(reference.encode()).decode()},
                  {'filePath': 'assets/data.bin', 'contentBase64': base64.b64encode(b'\x00\xff\x01').decode()}]}


def create_skill(client, auth, **changes):
    data = skill_payload()
    data.update(changes)
    response = client.post('/api/aiconfig/skill', headers=auth, json=data)
    assert response.status_code == 200, response.text
    rows = client.get('/api/aiconfig/skill?pageSize=100', headers=auth).json()['data']['list']
    return next(row for row in rows if row['skillCode'] == data['skillCode']), data


def test_skill_binding_freezes_versions_and_protects_references(skill_management):
    client, auth, operator, env, _ = skill_management
    skill, data = create_skill(client, auth)
    assert client.get('/api/aiconfig/skill-options', headers=operator).status_code == 403
    assert client.get('/api/aiconfig/skill-options').status_code == 401
    options = client.get('/api/aiconfig/skill-options', headers=auth).json()['data']
    assert options[0]['currentVersionId'] == skill['currentVersionId']
    model = create_model(client, auth)
    configured, request = create_agent(client, auth, model['id'], skillIds=[skill['id']])
    assert configured['skillVersionIds'] == [skill['currentVersionId']]
    client.post(f"/api/aiconfig/agent/{configured['id']}/default?revision=1", headers=auth)
    runtime = runtime_config.resolve(env, 'base')
    files = skill_runtime.prepare_files(runtime.skill_bindings)
    root = f"/skills/skill-{skill['id']}"
    assert 'PINNED-V1' in file_data_to_string(files[root + '/SKILL.md'])
    assert file_data_to_string(files[root + '/references/policy.txt']) == 'REFERENCE-V1'
    assert files[root + '/assets/data.bin']['encoding'] == 'base64'
    assert all(path.startswith(root + '/') for path in files)
    updated = skill_payload(body='PINNED-V2', reference='REFERENCE-V2')
    assert client.put(f"/api/aiconfig/skill/{skill['id']}", headers=auth, json=updated).status_code == 200
    old = skill_runtime.prepare_files(runtime_config.resolve(env, 'base').skill_bindings)
    assert 'PINNED-V1' in file_data_to_string(old[root + '/SKILL.md'])
    assert 'PINNED-V2' not in file_data_to_string(old[root + '/SKILL.md'])
    assert client.delete(f"/api/aiconfig/skill/{skill['id']}", headers=auth).status_code == 409
    request.update(revision=1)
    response = client.put(f"/api/aiconfig/agent/{configured['id']}", headers=auth, json=request)
    assert response.status_code == 200 and response.json()['data']['skillBindings'][0]['versionNo'] == 2
    assert 'PINNED-V2' in file_data_to_string(skill_runtime.prepare_files(runtime_config.resolve(env, 'base').skill_bindings)[root + '/SKILL.md'])
    # Java gate: disable prevents new associations; already pinned versions remain unchanged.
    updated['status'] = 0
    assert client.put(f"/api/aiconfig/skill/{skill['id']}", headers=auth, json=updated).status_code == 200
    request['revision'] = 2
    assert client.put(f"/api/aiconfig/agent/{configured['id']}", headers=auth, json=request).status_code == 400
    assert skill_runtime.prepare_files(runtime_config.resolve(env, 'base').skill_bindings)
    request.update(skillIds=[])
    assert client.put(f"/api/aiconfig/agent/{configured['id']}", headers=auth, json=request).status_code == 200
    with SessionLocal() as db:
        assert list(db.scalars(select(AgentSkillBinding))) == []
    assert client.delete(f"/api/aiconfig/skill/{skill['id']}", headers=auth).status_code == 200


def test_draft_publication_freezes_current_skill_and_receipt_is_stable(skill_management):
    client, auth, _, env, _ = skill_management
    skill, data = create_skill(client, auth)
    model = create_model(client, auth)
    configured, config = create_agent(client, auth, model['id'])
    config['skillIds'] = [skill['id']]
    draft = save_draft(client, auth, config, configured)
    assert client.get(f"/api/aiconfig/agent/{configured['id']}", headers=auth).json()['data']['skillIds'] == []
    changed = skill_payload(body='LATEST-AT-PUBLISH', reference='LATEST-REFERENCE')
    assert client.put(f"/api/aiconfig/skill/{skill['id']}", headers=auth, json=changed).status_code == 200
    path = '/api/aiconfig/agent-drafts/' + draft['id'] + '/publish'
    published = client.post(path, headers=auth, json={'expectedVersion': 1})
    assert published.status_code == 200, published.text
    receipt = published.json()['data']
    assert receipt['configuration']['skillBindings'][0]['versionNo'] == 2
    assert client.post(path, headers=auth, json={'expectedVersion': 1}).json()['data'] == receipt
    client.post(f"/api/aiconfig/agent/{configured['id']}/default?revision=2", headers=auth)
    changed['content'] = 'UNPUBLISHED-NEXT-VERSION'
    assert client.put(f"/api/aiconfig/skill/{skill['id']}", headers=auth, json=changed).status_code == 200
    runtime = runtime_config.resolve(env, 'base')
    assert runtime.skill_bindings[0]['versionNo'] == 2
    assert 'LATEST-AT-PUBLISH' in file_data_to_string(skill_runtime.prepare_files(runtime.skill_bindings)[f"/skills/skill-{skill['id']}/SKILL.md"])
    history = client.get(f"/api/aiconfig/agent/{configured['id']}/publications", headers=auth).json()['data']
    assert history[0]['configuration']['skillVersionIds'] == receipt['configuration']['skillVersionIds']


def test_invalid_skill_bindings_and_corrupted_snapshots_fail_closed(skill_management):
    client, auth, _, env, _ = skill_management
    skill, _ = create_skill(client, auth)
    model = create_model(client, auth)
    request = {'agentName': 'test', 'agentCode': 'test', 'modelId': model['id'], 'status': 1}
    for identities in ([skill['id'], skill['id']], [9999], [0]):
        assert client.post('/api/aiconfig/agent', headers=auth, json={**request, 'skillIds': identities}).status_code == 400
    configured, _ = create_agent(client, auth, model['id'], skillIds=[skill['id']])
    binding = configured['skillBindings']
    with SessionLocal() as db:
        resource = db.scalar(select(SkillVersionFile).where(SkillVersionFile.skill_version_id == binding[0]['versionId']))
        resource.content = b'corrupted immutable data'
        db.commit()
    with pytest.raises(HTTPException):
        skill_runtime.prepare_files(binding)
    assert client.post('/api/aiconfig/agent', headers=auth, json={**request, 'skillIds': [skill['id']]}).status_code == 409


def test_conflicting_draft_code_preserves_skill_bindings_and_can_be_corrected(skill_management):
    client, auth, _, _, _ = skill_management
    skill, _ = create_skill(client, auth)
    model = create_model(client, auth)
    original, config = create_agent(client, auth, model['id'], skillIds=[skill['id']])
    occupied, _ = create_agent(client, auth, model['id'], agentCode='occupied-code')
    draft = save_draft(client, auth, {**config, 'agentCode': occupied['agentCode'], 'skillIds': []}, original)
    path = '/api/aiconfig/agent-drafts/' + draft['id']
    response = client.post(path + '/publish', headers=auth, json={'expectedVersion': 1})
    assert response.status_code == 409
    current = client.get(f"/api/aiconfig/agent/{original['id']}", headers=auth).json()['data']
    assert current['revision'] == 1 and current['skillBindings'] == original['skillBindings']
    assert client.get(f"/api/aiconfig/agent/{original['id']}/publications", headers=auth).json()['data'] == []
    assert client.delete(f"/api/aiconfig/skill/{skill['id']}", headers=auth).status_code == 409
    corrected = save_draft(client, auth, {**config, 'skillIds': []}, original, identity=draft['id'], expected=1)
    assert corrected['version'] == 2
    assert client.post(path + '/publish', headers=auth, json={'expectedVersion': 2}).status_code == 200
    assert client.delete(f"/api/aiconfig/skill/{skill['id']}", headers=auth).status_code == 200


class SkillReaderModel(BaseChatModel):
    step: int = 0
    main_path: str
    resource_path: str
    seen: list[Any] = Field(default_factory=list, exclude=True)
    tool_names: list[str] = Field(default_factory=list, exclude=True)

    @property
    def _llm_type(self):
        return 'isolated-skill-reader'

    def bind_tools(self, tools, **kwargs):
        self.tool_names = [tool.name if hasattr(tool, 'name') else tool['name'] for tool in tools]
        return self

    def get_num_tokens(self, text):
        return len(text) // 3 + 1

    def get_num_tokens_from_messages(self, messages, tools=None):
        return sum(self.get_num_tokens(str(message.content)) for message in messages)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.seen.append(messages)
        actions = [
            ('read_file', {'file_path': self.main_path}),
            ('read_file', {'file_path': self.resource_path}),
            ('edit_file', {'file_path': self.main_path, 'old_string': 'PINNED-V1', 'new_string': 'MUTATED'}),
            ('read_file', {'file_path': self.main_path}),
        ]
        index = self.step
        self.step += 1
        if index < len(actions):
            name, arguments = actions[index]
            message = AIMessage(content='', tool_calls=[{'name': name, 'args': arguments, 'id': f'skill-{index}', 'type': 'tool_call'}])
        else:
            message = AIMessage(content='已读取固定技能与参考资料')
        return ChatResult(generations=[ChatGeneration(message=message)])


def test_real_deep_agent_discovers_reads_and_cannot_modify_bound_skill(skill_management, monkeypatch):
    client, auth, _, env, _ = skill_management
    skill, _ = create_skill(client, auth)
    model = create_model(client, auth)
    configured, _ = create_agent(client, auth, model['id'], skillIds=[skill['id']])
    client.post(f"/api/aiconfig/agent/{configured['id']}/default?revision=1", headers=auth)
    root = f"/skills/skill-{skill['id']}"
    scripted = SkillReaderModel(main_path=root + '/SKILL.md', resource_path=root + '/references/policy.txt')
    monkeypatch.setattr(agent, 'ChatOpenAI', lambda **_kwargs: scripted)
    monkeypatch.setattr(agent, 'check_destination', lambda _url: None)
    answer = asyncio.run(ORIGINAL_AGENT_ANSWER('user', [{'role': 'user', 'content': '请查看售后政策'}]))
    assert answer == '已读取固定技能与参考资料'
    assert len(scripted.seen) == 5
    first_prompt = str(scripted.seen[0][0].content)
    assert 'skill-' + str(skill['id']) in first_prompt and '订单售后步骤' in first_prompt
    assert 'PINNED-V1' not in first_prompt
    tool_messages = [str(message.content) for message in scripted.seen[-1] if message.type == 'tool']
    assert any('REFERENCE-V1' in value for value in tool_messages)
    assert any('denied' in value.lower() or 'not allowed' in value.lower() for value in tool_messages)
    assert 'PINNED-V1' in tool_messages[-1] and 'MUTATED' not in tool_messages[-1]
    assert 'execute' not in scripted.tool_names
    assert all(path.startswith(root + '/') for path in skill_runtime.prepare_files(runtime_config.resolve(env, 'base').skill_bindings))


def test_skill_disk_path_and_temporary_directory_collisions_are_blocked(skill_management):
    client, auth, _, _, tmp_path = skill_management
    sentinel = tmp_path / 'must-remain.txt'
    sentinel.write_text('preserve', encoding='utf-8')
    for code in ('.', '..', 'bad.'):
        response = client.post('/api/aiconfig/skill', headers=auth, json=skill_payload(code=code))
        assert response.status_code == 400
        assert sentinel.read_text(encoding='utf-8') == 'preserve'
    first, _ = create_skill(client, auth, skillCode='folder/name')
    response = client.post('/api/aiconfig/skill', headers=auth, json=skill_payload(code='folder_name'))
    assert response.status_code == 409
    assert (tmp_path / 'skills' / 'folder_name' / 'SKILL.md').is_file()
    create_skill(client, auth, skillCode='asset.tmp', content='existing temporary-looking skill')
    create_skill(client, auth, skillCode='asset')
    assert (tmp_path / 'skills' / 'asset.tmp' / 'SKILL.md').read_text(encoding='utf-8') == 'existing temporary-looking skill'
    assert not list((tmp_path / 'skills').glob('.skill-publish-*'))
