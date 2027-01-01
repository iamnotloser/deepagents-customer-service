"""Code-only system tool bindings, live authorization, bounded calls and metadata-only audit."""
import asyncio
import copy
import hashlib
import json
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from jsonschema import Draft202012Validator, ValidationError
from langchain_core.tools import StructuredTool, ToolException
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from .admin import require_permission, result
from .customer import now_ms
from .db import SessionLocal, get_db
from . import devtool_ops, system_http
from .models import AgentDefinition, Message, RuntimeSelection, SystemTool, SystemToolCall, Ticket
from .security import user_from_token

router = APIRouter(prefix='/api/aiconfig')
can_view = require_permission('system-tool:view', '没有系统工具查看权限')
REGISTRIES = {'devtoolbox':devtool_ops.REGISTRY, 'httpclient':system_http.REGISTRY}


def capture_bindings(db, identities):
    if len(identities) > 2 or len(set(identities)) != len(identities) or any(i < 1 for i in identities):
        raise HTTPException(400, '系统工具绑定编号不能重复或无效，最多两个工具组')
    values = []
    for identity in sorted(identities):
        row = db.scalar(select(SystemTool).where(SystemTool.id==identity).with_for_update().execution_options(populate_existing=True))
        if not row or row.tool_code not in REGISTRIES:
            raise HTTPException(400, '系统工具不存在或没有对应的代码实现')
        # Match Java: a disabled group may stay bound, but is not registered/executable.
        values.append({'id':row.id,'toolCode':row.tool_code,'toolName':row.tool_name})
    return json.dumps(values,ensure_ascii=False,separators=(',',':'))


def authorize(runtime, binding, user_id, session_id, message_id, token):
    with SessionLocal() as db:
        user = user_from_token(db,token)
        selected = db.get(RuntimeSelection,1)
        definition = db.get(AgentDefinition,runtime.agent_id)
        ticket = db.scalar(select(Ticket).where(Ticket.session_id==session_id,Ticket.user_id==user_id))
        latest = db.scalar(select(Message.message_id).where(Message.session_id==session_id,Message.sender_type=='USER',
            Message.sender_id==user_id).order_by(Message.id.desc()).limit(1))
        group = db.get(SystemTool,binding['id'])
        if (user.id!=user_id or not selected or selected.default_agent_id!=runtime.agent_id
                or not definition or not definition.enabled or definition.revision!=runtime.agent_revision
                or not any(item['id']==binding['id'] and item['toolCode']==binding['toolCode'] for item in json.loads(definition.system_tool_bindings_json))
                or not group or not group.enabled or group.tool_code!=binding['toolCode']
                or not ticket or ticket.status!='AI_SERVING' or not latest or latest!=message_id):
            raise ToolException('系统工具配置或客服身份已变化，请重新发起请求')


def record_call(runtime, binding, user_id, session_id, message_id, name, status, error, started):
    try:
        with SessionLocal() as db:
            db.add(SystemToolCall(id=str(uuid4()),system_tool_id=binding['id'],agent_id=runtime.agent_id,
                agent_revision=runtime.agent_revision,user_id=user_id,session_id=session_id,message_id=message_id,tool_name=name,status=status,
                error_code=error,started_at_ms=started,finished_at_ms=now_ms()))
            db.commit()
    except SQLAlchemyError:
        pass  # Retrying a completed external write because its audit failed would be incorrect.


def serialize(value):
    encoded = json.dumps(value,ensure_ascii=False,allow_nan=False,separators=(',',':'))
    if len(encoded)>8000:
        return json.dumps({'truncated':True,'originalLength':len(encoded),'result':encoded[:8000]},ensure_ascii=False)
    return encoded


def build_tools(runtime, user_id, session_id, message_id, token):
    if not runtime.system_tool_bindings or not runtime.agent_id or not all((user_id,session_id,message_id,token)):
        return []
    with SessionLocal() as db:
        enabled = {row.id:row.tool_code for row in db.scalars(select(SystemTool).where(SystemTool.enabled.is_(True)))}
    tools, budget, write_attempts = [], [0], set()
    for binding in runtime.system_tool_bindings:
        if enabled.get(binding['id'])!=binding['toolCode']:
            continue
        registry = REGISTRIES.get(binding['toolCode'],{})
        for name, template in registry.items():
            def create(name=name, template=template, binding=copy.deepcopy(binding)):
                schema = copy.deepcopy(template.args_schema) if isinstance(template.args_schema,dict) else template.args_schema.model_json_schema()
                schema['additionalProperties'] = False
                async def invoke(**arguments):
                    started = now_ms()
                    status, code = 'FAILED','EXECUTION_ERROR'
                    write = name in ('http_delete','http_post','http_put','http_post_form')
                    executed = False
                    budget[0] += 1
                    try:
                        if budget[0]>12:
                            raise ToolException('本轮系统工具调用次数已达上限')
                        if len(json.dumps(arguments,ensure_ascii=False).encode('utf-8'))>65536:
                            raise ToolException('系统工具参数总量超过 64KB')
                        Draft202012Validator(schema).validate(arguments)
                        await asyncio.to_thread(authorize,runtime,binding,user_id,session_id,message_id,token)
                        values = dict(arguments) if isinstance(template.args_schema,dict) else template.args_schema.model_validate(arguments).model_dump()
                        if write:
                            fingerprint = hashlib.sha256(json.dumps([name,values],sort_keys=True,ensure_ascii=False).encode('utf-8')).digest()
                            if fingerprint in write_attempts:
                                raise ToolException('本轮同一远端写请求已经尝试，请先核实结果')
                            write_attempts.add(fingerprint)
                        executed = True
                        output = await asyncio.to_thread(template.func,**values)
                        await asyncio.to_thread(authorize,runtime,binding,user_id,session_id,message_id,token)
                        if isinstance(output,dict) and output.get('error'):
                            status,code = ('UNCERTAIN','REMOTE_RESULT_UNKNOWN') if name in ('http_delete','http_post','http_put','http_post_form') else ('FAILED','REMOTE_UNAVAILABLE')
                        else:
                            status,code = 'SUCCEEDED',None
                        return serialize(output)
                    except system_http.HttpPolicyError:
                        status,code = 'BLOCKED','NETWORK_POLICY'
                        return serialize({'error':'HTTP 目标地址、请求头或正文被网络策略阻止，未发起请求'})
                    except (ToolException,HTTPException):
                        status,code = ('UNCERTAIN','REMOTE_RESULT_UNKNOWN') if write and executed else ('BLOCKED','POLICY_OR_IDENTITY')
                        return serialize({'error':'远端写入结果待核实，请勿重复提交' if write and executed else '系统工具未执行或结果已丢弃：配置、身份或网络策略校验未通过'})
                    except json.JSONDecodeError as error:
                        status,code = 'FAILED','INVALID_INPUT'
                        return serialize({'error':f'JSON 格式非法：line {error.lineno}, column {error.colno}。{error.msg}'})
                    except (ValidationError, ValueError, TypeError, UnicodeError, RecursionError):
                        status,code = 'FAILED','INVALID_INPUT'
                        return serialize({'error':'系统工具输入无效，请检查格式、编码、日期或参数范围'})
                    except Exception:
                        if write and executed:
                            status,code = 'UNCERTAIN','REMOTE_RESULT_UNKNOWN'
                        return serialize({'error':'系统工具执行失败或超过限制，请检查输入'})
                    finally:
                        await asyncio.to_thread(record_call,runtime,binding,user_id,session_id,message_id,name,status,code,started)
                return StructuredTool.from_function(name=name,description=template.description,args_schema=schema,
                    coroutine=invoke,handle_tool_error=True)
            tools.append(create())
    return tools


@router.get('/system-tool-options')
def options(_account=Depends(can_view), db: Session=Depends(get_db)):
    return result([{'id':row.id,'toolCode':row.tool_code,'toolName':row.tool_name,'enabled':int(row.enabled),
        'operationCount':len(REGISTRIES.get(row.tool_code,{}))} for row in db.scalars(select(SystemTool).order_by(SystemTool.id))])


@router.get('/system-tool/{identity}/calls')
def calls(identity: int, pageNum: int=Query(default=1,ge=1),pageSize: int=Query(default=20,ge=1,le=100),
          _account=Depends(can_view),db: Session=Depends(get_db)):
    from sqlalchemy import func
    base = select(SystemToolCall).where(SystemToolCall.system_tool_id==identity)
    total = db.scalar(select(func.count()).select_from(SystemToolCall).where(SystemToolCall.system_tool_id==identity))
    rows = db.scalars(base.order_by(SystemToolCall.started_at_ms.desc(),SystemToolCall.id)
        .offset((pageNum-1)*pageSize).limit(pageSize))
    return result({'total':total,'pageNum':pageNum,'pageSize':pageSize,'list':[{
        'id':row.id,'agentId':row.agent_id,'agentRevision':row.agent_revision,'userId':row.user_id,
        'sessionId':row.session_id,'messageId':row.message_id,'toolName':row.tool_name,'status':row.status,'errorCode':row.error_code,
        'startedAtMs':row.started_at_ms,'finishedAtMs':row.finished_at_ms} for row in rows]})
