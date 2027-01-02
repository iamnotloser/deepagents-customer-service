"""Java-aligned dataset catalog, immutable snapshots, independent review and diff."""
import hashlib
import json
from pathlib import Path as FilePath
from typing import Annotated, Literal
from uuid import UUID,uuid4

from fastapi import APIRouter,Depends,Header,HTTPException,Path,Query
from pydantic import BaseModel,ConfigDict,Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .admin import require_permission,result
from .admin_runtime import commit,text
from .admin_security import has_permission
from .customer import now_ms
from .db import get_db
from .faq_versions import lock_runtime
from .models import AdminAccount,EvalCaseOverride,EvalDatasetSnapshot,EvalDatasetRelease,EvalDatasetEvent

router=APIRouter(prefix='/api/eval/datasets')
can_view=require_permission('eval:view','没有评测查看权限')
can_edit=require_permission('eval:dataset-edit','没有数据集编辑权限')
can_review=require_permission('eval:dataset-review','没有数据集审核权限')
EvalType=Literal['INTENT','QUALITY']
MAX_CASES=10000
MAX_SNAPSHOT_BYTES=20*1024*1024
DIRECTORY=FilePath(__file__).parent/'data/eval'


class CaseInput(BaseModel):
    # Export/import roundtrips may contain read-only metadata. Only declared fields are consumed.
    model_config=ConfigDict(extra='ignore')
    caseId:str=Field(min_length=1,max_length=64)
    input:str=Field(min_length=1,max_length=1024)
    expected:str|None=Field(default=None,max_length=1024)
    category:str|None=Field(default=None,max_length=64)
    enabled:bool|None=None
    originRef:str|None=Field(default=None,max_length=64)


class ImportInput(BaseModel):
    model_config=ConfigDict(extra='forbid')
    cases:list[CaseInput]=Field(min_length=1,max_length=1000)


class VersionInput(BaseModel):
    model_config=ConfigDict(extra='forbid')
    versionName:str=Field(min_length=1,max_length=128)


class ReviewInput(BaseModel):
    model_config=ConfigDict(extra='forbid')
    decision:Literal['APPROVED','REJECTED']
    comment:str|None=Field(default=None,max_length=500)


def canonical(value): return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
def key(value): return hashlib.sha256(value.encode('utf-8')).hexdigest()


def fingerprint(*values):
    """Same UTF-8 length-prefixed SHA-256 content fingerprint as Java EvalFingerprint."""
    digest=hashlib.sha256()
    for value in values:
        data=('' if value is None else str(value)).encode('utf-8')
        digest.update(len(data).to_bytes(4,'big')); digest.update(data)
    return digest.hexdigest()


def case_values(kind,data):
    identity,question=text(data.caseId),text(data.input)
    expected=text(data.expected) or None if data.expected is not None else None
    if not identity or not question: raise HTTPException(400,'用例编号和用户输入不能为空')
    if kind=='QUALITY' and not expected: raise HTTPException(400,'质量评测用例必须填写期望要点')
    return {'case_id':identity,'input':question,'expected':expected,
        'category':text(data.category) or None if data.category is not None else None,
        'enabled':True if data.enabled is None else data.enabled,
        'origin_ref':text(data.originRef) or None if data.originRef is not None else None}


def case_json(row):
    return {'caseId':row.case_id,'evalType':row.eval_type,'input':row.input,'expected':row.expected,
        'category':row.category,'source':row.source,'enabled':row.enabled,'originRef':row.origin_ref,
        'createdAtMs':row.created_at_ms,'revision':row.revision}


def seeds(kind):
    """Read pinned source assets. A corrupt/missing baseline is an error, never an empty dataset."""
    try:
        manifest=json.loads((DIRECTORY/'manifest.json').read_text(encoding='utf-8'))
        descriptor=manifest[kind]; raw=(DIRECTORY/descriptor['file']).read_bytes()
        if hashlib.sha256(raw).hexdigest()!=descriptor['sha256']: raise ValueError()
        values=json.loads(raw)
        if not isinstance(values,list) or not values or len(values)!=descriptor['count']: raise ValueError()
        output={}
        for item in values:
            data=CaseInput(caseId=item['id'],input=item['input'],expected=item.get('expectedIntent' if kind=='INTENT' else 'expected'),category=item.get('category'))
            checked=case_values(kind,data)
            if checked['case_id'] in output: raise ValueError()
            output[checked['case_id']]={'caseId':checked['case_id'],'evalType':kind,'input':checked['input'],
                'expected':checked['expected'],'category':checked['category'],'source':'SEED','enabled':True,
                'originRef':None,'createdAtMs':0,'revision':0}
        return output
    except (OSError,ValueError,KeyError,TypeError,HTTPException):
        raise HTTPException(503,'代码种子数据集无法核验，请检查部署资源') from None


def effective(db,kind):
    merged=seeds(kind)
    rows=db.scalars(select(EvalCaseOverride).where(EvalCaseOverride.eval_type==kind)
        .order_by(EvalCaseOverride.sequence).limit(MAX_CASES+1)).all()
    if len(rows)>MAX_CASES: raise HTTPException(400,'数据集覆盖记录超过 10000 条容量限制')
    for row in rows: merged[row.case_id]=case_json(row)
    output=[item for item in merged.values() if item['enabled']]
    if len(output)>MAX_CASES: raise HTTPException(400,'有效数据集最多 10000 条用例')
    return output


def lock(db,account,permission):
    identity,epoch=account.id,account.session_epoch
    current=db.scalar(select(AdminAccount).where(AdminAccount.id==identity).with_for_update()
        .execution_options(populate_existing=True))
    if not current or not current.enabled or current.session_epoch!=epoch: raise HTTPException(401,'后台登录已失效')
    if not has_permission(current,permission): raise HTTPException(403,'没有数据集治理权限')
    lock_runtime(db)  # Shared mutation mutex, without changing the formal runtime revision.


def find_case(db,kind,identity):
    row=db.scalar(select(EvalCaseOverride).where(EvalCaseOverride.eval_type==kind,EvalCaseOverride.case_key==key(identity))
        .with_for_update().execution_options(populate_existing=True))
    if row and row.case_id!=identity: raise HTTPException(409,'用例身份校验失败')
    return row


def check_revision(row,expected):
    if expected is not None and expected!=(row.revision if row else 0):
        raise HTTPException(409,'用例已被修改，请刷新后重试')


def event(db,account,kind,action,identity,revision=None):
    db.add(EvalDatasetEvent(actor_id=account.id,eval_type=kind,action=action,resource_id=identity,
        revision=revision,created_at_ms=now_ms()))


def save_values(db,kind,values,source,row=None):
    if row is None:
        row=EvalCaseOverride(eval_type=kind,case_key=key(values['case_id']),created_at_ms=now_ms(),revision=1)
        db.add(row)
    else: row.revision+=1
    for name,value in values.items(): setattr(row,name,value)
    row.source=source
    return row


def flush(db):
    try: db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409,'数据集已被并发修改，请刷新后重试') from None


@router.get('/{type}/cases')
@router.get('/{type}/export')
def list_cases(type:EvalType,_account=Depends(can_view),db:Session=Depends(get_db)):
    return result(effective(db,type))


@router.post('/{type}/cases')
def create_case(type:EvalType,data:CaseInput,account=Depends(can_edit),db:Session=Depends(get_db)):
    values=case_values(type,data); lock(db,account,'eval:dataset-edit')
    identity=values['case_id']
    if find_case(db,type,identity) or identity in seeds(type): raise HTTPException(409,'评测用例编号已存在')
    row=save_values(db,type,values,'MANUAL'); flush(db); effective(db,type)
    event(db,account,type,'CREATE_CASE',identity,row.revision); commit(db)
    return result(case_json(row))


@router.put('/{type}/cases/{caseId:path}')
def update_case(type:EvalType,case_id:Annotated[str,Path(alias='caseId',min_length=1,max_length=64)],data:CaseInput,
                expected_revision:Annotated[int|None,Header(alias='X-Eval-Revision',ge=0)]=None,
                account=Depends(can_edit),db:Session=Depends(get_db)):
    values=case_values(type,data); identity=text(case_id)
    if identity!=values['case_id']: raise HTTPException(400,'URL 与请求体用例编号不一致')
    lock(db,account,'eval:dataset-edit'); row=find_case(db,type,identity)
    if not row and identity not in seeds(type): raise HTTPException(404,'评测用例不存在')
    check_revision(row,expected_revision)
    row=save_values(db,type,values,'MANUAL',row); flush(db); effective(db,type)
    event(db,account,type,'UPDATE_CASE',identity,row.revision); commit(db)
    return result(case_json(row))


@router.delete('/{type}/cases/{caseId:path}')
def delete_case(type:EvalType,case_id:Annotated[str,Path(alias='caseId',min_length=1,max_length=64)],
                expected_revision:Annotated[int|None,Header(alias='X-Eval-Revision',ge=0)]=None,
                account=Depends(can_edit),db:Session=Depends(get_db)):
    lock(db,account,'eval:dataset-edit'); identity=text(case_id); row=find_case(db,type,identity)
    if not row: raise HTTPException(400,'没有数据库覆盖可删除；种子请通过 enabled=false 停用')
    check_revision(row,expected_revision)
    event(db,account,type,'DELETE_OVERRIDE',identity,row.revision); db.delete(row); commit(db)
    return result(None)


@router.post('/{type}/import')
def import_cases(type:EvalType,data:ImportInput,account=Depends(can_edit),db:Session=Depends(get_db)):
    values=[case_values(type,item) for item in data.cases]
    if len({value['case_id'] for value in values})!=len(values): raise HTTPException(400,'导入批次包含重复用例编号')
    lock(db,account,'eval:dataset-edit'); rows=[]
    for value in values:
        row=save_values(db,type,value,'IMPORT',find_case(db,type,value['case_id'])); rows.append(row)
    flush(db); effective(db,type)
    event(db,account,type,'IMPORT_CASES',str(len(rows))); commit(db)
    return result([case_json(row) for row in rows])


def snapshot_cases(kind,cases):
    return [{'id':item['caseId'],'input':item['input'],
        ('expectedIntent' if kind=='INTENT' else 'expected'):item['expected'],'category':item['category']} for item in cases]


def verify_snapshot(row):
    try:
        if row.eval_type not in ('INTENT','QUALITY'): raise ValueError()
        if row.content_hash!=fingerprint('eval-dataset-v1',row.eval_type,row.cases_json): raise ValueError()
        items=json.loads(row.cases_json)
        if not isinstance(items,list) or not items or len(items)!=row.case_count: raise ValueError()
        output={}
        for item in items:
            expected_key='expectedIntent' if row.eval_type=='INTENT' else 'expected'
            if set(item)!={'id','input',expected_key,'category'} or item['id'] in output: raise ValueError()
            case_values(row.eval_type,CaseInput(caseId=item['id'],input=item['input'],expected=item[expected_key],category=item['category']))
            output[item['id']]=item
        return output
    except (ValueError,TypeError,KeyError,HTTPException):
        raise HTTPException(409,'数据集不可变快照校验失败') from None


def release(db,identity,*,lock=False):
    query=select(EvalDatasetRelease).where(EvalDatasetRelease.id==str(identity)).execution_options(populate_existing=True)
    row=db.scalar(query.with_for_update() if lock else query)
    if not row or row.id!=str(identity): raise HTTPException(404,'数据集版本不存在')
    snapshot=db.get(EvalDatasetSnapshot,row.snapshot_id)
    if not snapshot or snapshot.eval_type!=row.eval_type: raise HTTPException(409,'版本快照关联不一致')
    verify_snapshot(snapshot)
    return row,snapshot


def release_json(row,snapshot):
    if row.status not in ('DRAFT','APPROVED','REJECTED'): raise HTTPException(409,'版本审核状态无效')
    return {'releaseId':row.id,'evalType':row.eval_type,'versionName':row.version_name,'snapshotVersionId':snapshot.id,
        'contentHash':snapshot.content_hash,'caseCount':snapshot.case_count,'status':row.status,'reviewComment':row.review_comment,
        'createdBy':row.created_by,'reviewedBy':row.reviewed_by,'createdAtMs':row.created_at_ms,'reviewedAtMs':row.reviewed_at_ms}


@router.post('/{type}/versions')
def create_version(type:EvalType,data:VersionInput,account=Depends(can_edit),db:Session=Depends(get_db)):
    name=text(data.versionName)
    if not name: raise HTTPException(400,'版本名称不能为空')
    lock(db,account,'eval:dataset-edit')
    if db.scalar(select(EvalDatasetRelease.id).where(EvalDatasetRelease.eval_type==type,EvalDatasetRelease.name_key==key(name.casefold()))):
        raise HTTPException(409,'该类型的命名版本已存在')
    cases=effective(db,type)
    if not cases: raise HTTPException(400,'空数据集不能创建版本')
    encoded=canonical(snapshot_cases(type,cases))
    if len(encoded.encode('utf-8'))>MAX_SNAPSHOT_BYTES: raise HTTPException(400,'数据集快照超过 20MB')
    content_hash=fingerprint('eval-dataset-v1',type,encoded)
    snapshot=db.scalar(select(EvalDatasetSnapshot).where(EvalDatasetSnapshot.eval_type==type,EvalDatasetSnapshot.content_hash==content_hash))
    if snapshot: verify_snapshot(snapshot)
    else:
        snapshot=EvalDatasetSnapshot(id=str(uuid4()),eval_type=type,content_hash=content_hash,case_count=len(cases),
            cases_json=encoded,created_at_ms=now_ms()); db.add(snapshot); flush(db)
    row=EvalDatasetRelease(id=str(uuid4()),eval_type=type,version_name=name,name_key=key(name.casefold()),snapshot_id=snapshot.id,
        status='DRAFT',created_by=account.id,created_at_ms=now_ms())
    db.add(row); event(db,account,type,'CREATE_VERSION',row.id); commit(db)
    return result(release_json(row,snapshot))


@router.get('/{type}/versions')
def list_versions(type:EvalType,_account=Depends(can_view),db:Session=Depends(get_db)):
    rows=db.scalars(select(EvalDatasetRelease).where(EvalDatasetRelease.eval_type==type)
        .order_by(EvalDatasetRelease.created_at_ms.desc(),EvalDatasetRelease.id)).all()
    output=[]
    for row in rows:
        snapshot=db.get(EvalDatasetSnapshot,row.snapshot_id)
        if not snapshot or snapshot.eval_type!=type: raise HTTPException(409,'版本快照关联不一致')
        verify_snapshot(snapshot); output.append(release_json(row,snapshot))
    return result(output)


@router.post('/versions/{releaseId}/review')
def review(release_id:Annotated[UUID,Path(alias='releaseId')],data:ReviewInput,account=Depends(can_review),db:Session=Depends(get_db)):
    lock(db,account,'eval:dataset-review'); row,snapshot=release(db,release_id,lock=True)
    if row.created_by==account.id: raise HTTPException(403,'创建人不能审核自己创建的数据集版本')
    if row.status!='DRAFT': raise HTTPException(409,'版本已审核，请刷新后重试')
    row.status=data.decision; row.review_comment=text(data.comment) or None if data.comment is not None else None
    row.reviewed_by=account.id; row.reviewed_at_ms=now_ms()
    event(db,account,row.eval_type,'REVIEW_'+data.decision,row.id); commit(db)
    return result(release_json(row,snapshot))


@router.get('/versions/diff')
def diff(fromReleaseId:UUID,toReleaseId:UUID,_account=Depends(can_view),db:Session=Depends(get_db)):
    before,old=release(db,fromReleaseId); after,new=release(db,toReleaseId)
    if before.eval_type!=after.eval_type: raise HTTPException(400,'不同评测类型的版本不能比较')
    left,right=verify_snapshot(old),verify_snapshot(new)
    return result({'fromReleaseId':before.id,'toReleaseId':after.id,
        'addedCaseIds':sorted(right.keys()-left.keys()),'removedCaseIds':sorted(left.keys()-right.keys()),
        'changedCases':[{'caseId':identity,'before':left[identity],'after':right[identity]}
            for identity in sorted(left.keys()&right.keys()) if left[identity]!=right[identity]]})
