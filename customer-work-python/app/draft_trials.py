"""Owner-scoped, at-most-once draft trials; no production agent/session mutations."""
import asyncio
import json
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .admin import result
from .admin_runtime import AgentInput, agent_edit, agent_values, commit, find
from .admin_security import has_permission
from .config import settings
from .customer import now_ms
from .db import SessionLocal, get_db
from .faq_versions import lock_runtime
from .managed_knowledge import canonical, digest
from .mcp_runtime import encode
from .models import AdminAccount, AgentDraft, AgentDraftTrial, ModelDeployment, SystemTool
from .runtime_config import model_secret

router=APIRouter(prefix='/api/aiconfig/agent-drafts/{draftId}/trials')
TIMEOUT_MS=120_000
POLICY='python-agent-draft-readonly-trial-v1'


class TrialInput(BaseModel):
    model_config=ConfigDict(extra='forbid')
    expectedDraftVersion:int=Field(ge=1,le=2147483647)
    input:str=Field(min_length=1,max_length=4000)


def authorize(db,owner,epoch,*,lock=False):
    query=select(AdminAccount).where(AdminAccount.id==owner).execution_options(populate_existing=True)
    account=db.scalar(query.with_for_update() if lock else query)
    if not account or not account.enabled or account.session_epoch!=epoch:
        raise HTTPException(401,'后台登录已失效')
    if not has_permission(account,'agent:edit'):
        raise HTTPException(403,'没有草稿试用权限')
    return account


def draft(db,identity,owner):
    row=db.scalar(select(AgentDraft).where(AgentDraft.id==str(identity),AgentDraft.owner_id==owner)
        .with_for_update().execution_options(populate_existing=True))
    if not row or row.deleted_at_ms is not None:
        raise HTTPException(404,'草稿不存在')
    return row


def freeze(db,row):
    try:
        data=AgentInput.model_validate_json(row.configuration_json)
    except ValidationError:
        raise HTTPException(422,'请先完成草稿名称、编码和模型配置') from None
    values=agent_values(db,data)
    model=find(db,ModelDeployment,data.modelId,lock=True)
    if not model.enabled or not model_secret(model,settings):
        raise HTTPException(400,'试用需要已启用且已配置密钥的模型')
    tools=[]
    for binding in json.loads(values['system_tool_bindings_json']):
        group=find(db,SystemTool,binding['id'],lock=True)
        tools.append({**binding,'enabled':bool(group.enabled)})
    restrictions=['独立单轮试用，不读取或写入正式客服会话、订单、审批和长期记忆',
        '仅执行冻结知识检索、Skill 文本读取及已启用的 devtoolbox 本地计算；不执行脚本、子智能体或文件写入',
        '回答完成不等于通过发布评测；当前为单实例开发环境，尚无分布式调度与自动恢复执行']
    if data.mcpIds: restrictions.append('MCP 工具不执行，本次不能验证外部工具行为')
    if any(not item['enabled'] or item['toolCode']!='devtoolbox' for item in tools):
        restrictions.append('HTTP 等外部系统工具及停用工具不在本次执行范围')
    if data.skillIds: restrictions.append('Skill 只读取冻结说明及 UTF-8 文本附件，不执行脚本')
    snapshot={'policy':POLICY,'agentId':row.agent_id,'baseRevision':row.base_revision,
        'configuration':data.model_dump(exclude={'revision'}),
        'model':{'id':model.id,'revision':model.revision,'model':model.model_key,'name':model.model_name,
            'endpointHash':digest(model.base_url),'credentialSource':model.credential_source},
        'skills':json.loads(values['skill_bindings_json']),
        'knowledge':json.loads(values['knowledge_bindings_json']),
        'mcp':json.loads(values['mcp_bindings_json']),'systemTools':tools,'restrictions':restrictions}
    try: encode(snapshot)
    except ValueError: raise HTTPException(400,'试用配置快照过大，请减少提示词或资源绑定') from None
    return snapshot


def fingerprint(snapshot): return digest(canonical(snapshot))


def preview_json(row,snapshot):
    resource=lambda item:{'id':item['id'],'versionId':item['versionId'],
        'name':item.get('skillCode',item.get('name')),'contentHash':item.get('contentHash',item.get('snapshotHash'))}
    return {'draftVersion':row.version,'configurationFingerprint':fingerprint(snapshot),
        'models':[f"{snapshot['model']['id']}: {snapshot['model']['model']}"],
        'skills':[resource(item) for item in snapshot['skills']],
        'knowledgeBases':[resource(item) for item in snapshot['knowledge']],
        'restrictions':snapshot['restrictions']}


def receipt_key(owner,draft_id,trial_id): return (owner,str(draft_id),str(trial_id))


def expire(db,owner,draft_id):
    db.execute(update(AgentDraftTrial).where(AgentDraftTrial.owner_id==owner,AgentDraftTrial.draft_id==str(draft_id),
        AgentDraftTrial.phase=='RUNNING',AgentDraftTrial.deadline_at_ms<=now_ms())
        .values(phase='UNKNOWN',error_code='TRIAL_RESULT_UNKNOWN',finished_at_ms=now_ms()))
    db.flush()


def view(db,current,row):
    match='CHANGED'
    if current.version==row.draft_version:
        try: match='MATCH' if fingerprint(freeze(db,current))==row.configuration_fingerprint else 'CHANGED'
        except HTTPException: match='UNAVAILABLE'
    return {'id':row.id,'draftVersion':row.draft_version,'input':row.input,
        'configurationFingerprint':row.configuration_fingerprint,'configurationMatch':match,'phase':row.phase,
        'errorCode':row.error_code,'acceptedAtMs':row.accepted_at_ms,'deadlineAtMs':row.deadline_at_ms,
        'finishedAtMs':row.finished_at_ms,'result':json.loads(row.result_json) if row.result_json else None,
        'restrictions':json.loads(row.snapshot_json)['restrictions']}


@router.get('/preview')
def preview(draft_id:Annotated[UUID,Path(alias='draftId')],account=Depends(agent_edit),db:Session=Depends(get_db)):
    authorize(db,account.id,account.session_epoch,lock=True); lock_runtime(db)
    row=draft(db,draft_id,account.id)
    return result(preview_json(row,freeze(db,row)))


@router.get('')
def history(draft_id:Annotated[UUID,Path(alias='draftId')],account=Depends(agent_edit),db:Session=Depends(get_db)):
    authorize(db,account.id,account.session_epoch,lock=True)
    draft(db,draft_id,account.id); expire(db,account.id,draft_id)
    rows=db.scalars(select(AgentDraftTrial).where(AgentDraftTrial.owner_id==account.id,
        AgentDraftTrial.draft_id==str(draft_id)).order_by(AgentDraftTrial.accepted_at_ms.desc(),AgentDraftTrial.id).limit(20))
    output=[{'id':row.id,'draftVersion':row.draft_version,'inputExcerpt':row.input[:120],
        'configurationFingerprint':row.configuration_fingerprint,'phase':row.phase,'errorCode':row.error_code,
        'acceptedAtMs':row.accepted_at_ms,'finishedAtMs':row.finished_at_ms} for row in rows]
    commit(db)
    return result(output)


@router.get('/{trialId}')
def get_trial(draft_id:Annotated[UUID,Path(alias='draftId')],trial_id:Annotated[UUID,Path(alias='trialId')],
              account=Depends(agent_edit),db:Session=Depends(get_db)):
    return result(read_receipt(db,account.id,account.session_epoch,draft_id,trial_id))


def read_receipt(db,owner,epoch,draft_id,trial_id):
    authorize(db,owner,epoch,lock=True); lock_runtime(db)
    current=draft(db,draft_id,owner); expire(db,owner,draft_id)
    row=db.get(AgentDraftTrial,receipt_key(owner,draft_id,trial_id),populate_existing=True)
    if not row: raise HTTPException(404,'试用回执尚未找到，请保留原标识继续核对')
    output=view(db,current,row); commit(db)
    return output


def fresh_receipt(owner,epoch,draft_id,trial_id):
    with SessionLocal() as db: return read_receipt(db,owner,epoch,draft_id,trial_id)


def accept(draft_id,trial_id,data,owner,epoch):
    try:
        text=data.input.strip()
        if not text or len(text.encode('utf-8'))>16000 or any(ord(c)<32 and c not in '\n\t\r' for c in text):
            raise ValueError()
    except (ValueError,UnicodeError): raise HTTPException(400,'试用问题为空、过长或包含无效字符') from None
    request_hash=digest(canonical({'draftVersion':data.expectedDraftVersion,'input':data.input}))
    with SessionLocal() as db:
        authorize(db,owner,epoch,lock=True); lock_runtime(db)
        current=draft(db,draft_id,owner); expire(db,owner,draft_id)
        key=receipt_key(owner,draft_id,trial_id)
        existing=db.get(AgentDraftTrial,key,populate_existing=True)
        if existing:
            if existing.request_fingerprint!=request_hash: raise HTTPException(409,'试用标识已对应其他问题或版本，请保留原标识核对')
            output=view(db,current,existing); commit(db)
            return False,output
        if current.version!=data.expectedDraftVersion or current.published_at_ms is not None:
            raise HTTPException(409,'草稿已修改或已发布，请重新核对配置')
        snapshot=freeze(db,current); accepted=now_ms()
        row=AgentDraftTrial(owner_id=owner,draft_id=str(draft_id),id=str(trial_id),draft_version=current.version,
            input=data.input,request_fingerprint=request_hash,configuration_fingerprint=fingerprint(snapshot),
            snapshot_json=canonical(snapshot),phase='RUNNING',accepted_at_ms=accepted,deadline_at_ms=accepted+TIMEOUT_MS)
        db.add(row); commit(db)
        return True,(snapshot,row.deadline_at_ms)


def finish(key,phase,error=None,payload=None):
    with SessionLocal() as db:
        if phase=='SUCCEEDED' and getattr(payload,'resources',None) is not None:
            from .draft_trial_runner import TrialFailure
            try: payload.resources.validate(db,lock=True)
            except (HTTPException,TrialFailure): phase,error,payload='FAILED','TRIAL_EXECUTION_FAILED',None
        # Deadline expiry and terminal writes compete in the database; late work cannot replace UNKNOWN.
        conditions=[AgentDraftTrial.owner_id==key[0],AgentDraftTrial.draft_id==key[1],
            AgentDraftTrial.id==key[2],AgentDraftTrial.phase=='RUNNING']
        if phase=='SUCCEEDED': conditions.append(AgentDraftTrial.deadline_at_ms>now_ms())
        db.execute(update(AgentDraftTrial).where(*conditions).values(phase=phase,error_code=error,
                result_json=canonical(payload) if payload is not None else None,finished_at_ms=now_ms()))
        expire(db,key[0],key[1])
        commit(db)


@router.put('/{trialId}')
async def start(draft_id:Annotated[UUID,Path(alias='draftId')],trial_id:Annotated[UUID,Path(alias='trialId')],
                data:TrialInput,account=Depends(agent_edit)):
    from .draft_trial_runner import run_trial,TrialFailure
    owner,epoch=account.id,account.session_epoch
    acquired,value=await asyncio.to_thread(accept,draft_id,trial_id,data,owner,epoch)
    if not acquired: return result(value)
    snapshot,deadline=value; key=receipt_key(owner,draft_id,trial_id)
    try:
        from . import subject_quota
        subject=subject_quota.QuotaSubject.admin_user(owner)
        decision=await asyncio.to_thread(subject_quota.check,subject,'/api/aiconfig/agent-drafts/trials')
        if decision.should_block: raise TrialFailure('TRIAL_QUOTA_EXCEEDED')
        await asyncio.to_thread(subject_quota.record_request,subject)
        remaining=max(0,(deadline-now_ms())/1000)
        payload=await asyncio.wait_for(run_trial(snapshot,data.input,owner,epoch,subject),timeout=remaining)
    except asyncio.CancelledError:
        await asyncio.to_thread(finish,key,'UNKNOWN','TRIAL_RESULT_UNKNOWN'); raise
    except TimeoutError:
        await asyncio.to_thread(finish,key,'FAILED','TRIAL_TIMEOUT')
    except TrialFailure as error:
        await asyncio.to_thread(finish,key,'FAILED',error.code)
    except Exception:
        await asyncio.to_thread(finish,key,'FAILED','TRIAL_EXECUTION_FAILED')
    else:
        # A failed terminal write is recoverable by ID; never execute the model again.
        await asyncio.to_thread(finish,key,'SUCCEEDED',payload=payload)
    return result(await asyncio.to_thread(fresh_receipt,owner,epoch,draft_id,trial_id))
