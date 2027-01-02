"""Read one immutable configuration snapshot per customer turn. No global model cache."""
import json
from dataclasses import dataclass, field

from fastapi import HTTPException
from sqlalchemy import case, select

from .db import SessionLocal
from .model_credentials import decrypt
from .models import AgentDefinition, ModelDeployment, RuntimeSelection


@dataclass(frozen=True)
class RuntimeConfig:
    model: str
    base_url: str
    api_key: str = field(repr=False)
    managed: bool = False
    system_prompt: str = ''
    recursion_limit: int = 20
    temperature: float | None = None
    top_p: float | None = None
    max_tokens: int | None = None
    mcp_bindings: tuple = ()
    skill_bindings: tuple = ()
    system_tool_bindings: tuple = ()
    agent_id: int | None = None
    agent_revision: int | None = None
    knowledge_bindings: tuple = ()


def model_secret(row: ModelDeployment, environment) -> str:
    if row.credential_source == 'ENV':
        return environment.model_api_key
    return decrypt(row.credential_ciphertext or '')


def resolve(environment, default_prompt: str) -> RuntimeConfig:
    # A single joined statement prevents a mixed model/agent snapshot during a config switch.
    with SessionLocal() as db:
        found = db.execute(select(RuntimeSelection, AgentDefinition, ModelDeployment)
            .outerjoin(AgentDefinition, AgentDefinition.id == RuntimeSelection.default_agent_id)
            .outerjoin(ModelDeployment, ModelDeployment.id == case(
                (RuntimeSelection.default_agent_id.is_not(None), AgentDefinition.model_id),
                else_=RuntimeSelection.default_model_id))
            .where(RuntimeSelection.id == 1)).first()
        if found and (found[0].default_agent_id is not None or found[0].default_model_id is not None):
            selected, agent, model = found
            if not model or not model.enabled or (selected.default_agent_id is not None and (not agent or not agent.enabled)):
                raise HTTPException(503, '当前客服配置不可用，请联系管理员')
            secret = model_secret(model, environment)
            if not secret:
                raise HTTPException(503, '当前客服模型未配置 API Key')
            return RuntimeConfig(model.model_key, model.base_url, secret, True,
                default_prompt + ('\n\n运营补充指令：\n' + agent.system_prompt if agent and agent.system_prompt else ''),
                agent.recursion_limit if agent else 20,
                agent.temperature if agent else None, agent.top_p if agent else None,
                agent.max_tokens if agent else None,
                tuple(json.loads(agent.mcp_bindings_json)) if agent else (),
                tuple(json.loads(agent.skill_bindings_json)) if agent else (),
                tuple(json.loads(agent.system_tool_bindings_json)) if agent else (),
                agent.id if agent else None, agent.revision if agent else None,
                tuple(json.loads(agent.knowledge_bindings_json)) if agent else ())
    if not environment.model_base_url or not environment.model or not environment.model_api_key:
        raise RuntimeError('尚未配置模型接口地址、模型名称或 API Key')
    return RuntimeConfig(environment.model, environment.model_base_url, environment.model_api_key, False, default_prompt)
