import copy
import hashlib
import json
from pathlib import Path

import pytest
from sqlalchemy import select

from test_customer_flow import client,signup
from test_runtime_config import management
from test_mcp_drafts import other_admin
from app import eval_datasets as datasets,admin_security
from app.db import SessionLocal
from app.models import EvalCaseOverride,EvalDatasetSnapshot,EvalDatasetRelease,EvalDatasetEvent,AdminAccount,RuntimeSelection

ROOT='/api/eval/datasets'
def ok(response):
    assert response.status_code==200,response.text
    return response.json()['data']
def body(identity='manual',**changes):
    return {'caseId':identity,'input':'  客户问题  ','expected':'  期望内容  ','category':' 售后 ',**changes}
def create(client,auth,identity='manual',kind='QUALITY',**changes):
    return ok(client.post(f'{ROOT}/{kind}/cases',headers=auth,json=body(identity,**changes)))
def version(client,auth,name='v1',kind='QUALITY'):
    return ok(client.post(f'{ROOT}/{kind}/versions',headers=auth,json={'versionName':name}))
def headers(auth,revision): return {**auth,'X-Eval-Revision':str(revision)}


def test_pinned_java_seeds_are_effective_without_database_mutation(management):
    client,auth,_,_=management
    for kind,count in [('INTENT',100),('QUALITY',52)]:
        rows=ok(client.get(f'{ROOT}/{kind}/cases',headers=auth))
        assert len(rows)==count and all(row['source']=='SEED' and row['revision']==0 for row in rows)
        assert ok(client.get(f'{ROOT}/{kind}/export',headers=auth))==rows
    with SessionLocal() as db:
        assert db.query(EvalCaseOverride).count()==db.query(EvalDatasetEvent).count()==0
        assert db.get(RuntimeSelection,1) is None
    menus=ok(client.get('/api/menu/routes',headers=auth))
    assert '/ops/eval' in str(menus)
    permissions=ok(client.get('/api/auth/permissions',headers=auth))
    assert 'eval:view' in permissions and 'eval:run' not in permissions


def test_permissions_and_cache_control_apply_to_reads_and_errors(management):
    client,auth,operator,_=management
    user=signup(client,'eval-client')
    for credentials,status in [({},401),(operator,403),({'Authorization':'Bearer '+user['token']},401)]:
        response=client.get(ROOT+'/QUALITY/cases',headers=credentials)
        assert response.status_code==status and response.headers['cache-control']=='no-store'
        assert client.post(ROOT+'/QUALITY/cases',headers=credentials,json=body()).status_code==status
    response=client.get(ROOT+'/WRONG/cases',headers=auth)
    assert response.status_code==422 and response.headers['cache-control']=='no-store'
    assert client.post(ROOT+'/QUALITY/cases',headers=auth,json=body(expected=' ')).status_code==400


def test_case_crud_uses_exact_identity_and_frontend_revision_header(management):
    client,auth,*_=management
    first=create(client,auth,'路径/Case-A'); create(client,auth,'路径/case-a')
    assert first['input']=='客户问题' and first['source']=='MANUAL' and first['revision']==1
    path=ROOT+'/QUALITY/cases/路径%2FCase-A'
    changed=ok(client.put(path,headers=headers(auth,1),json=body('路径/Case-A',input='新版问题')))
    assert changed['revision']==2 and changed['createdAtMs']==first['createdAtMs']
    assert client.put(path,headers=headers(auth,1),json=body('路径/Case-A')).status_code==409
    assert client.delete(path,headers=headers(auth,1)).status_code==409
    assert client.put(path,headers=auth,json=body('different')).status_code==400
    ok(client.delete(path,headers=headers(auth,2)))
    rows=ok(client.get(ROOT+'/QUALITY/cases',headers=auth))
    assert any(row['caseId']=='路径/case-a' for row in rows) and not any(row['caseId']=='路径/Case-A' for row in rows)


def test_seed_override_disable_and_delete_restore_the_original(management):
    client,auth,*_=management
    seed=ok(client.get(ROOT+'/INTENT/cases',headers=auth))[0]
    path=ROOT+'/INTENT/cases/'+seed['caseId']
    assert client.delete(path,headers=auth).status_code==400
    assert client.post(ROOT+'/INTENT/cases',headers=auth,json=body(seed['caseId'])).status_code==409
    value={**body(seed['caseId']),'expected':None,'enabled':False}
    disabled=ok(client.put(path,headers=headers(auth,0),json=value))
    assert disabled['revision']==1 and disabled['expected'] is None
    assert not any(row['caseId']==seed['caseId'] for row in ok(client.get(ROOT+'/INTENT/export',headers=auth)))
    assert client.post(ROOT+'/INTENT/cases',headers=auth,json=value).status_code==409
    ok(client.delete(path,headers=headers(auth,1)))
    assert ok(client.get(ROOT+'/INTENT/cases',headers=auth))[0]==seed


def test_import_is_validated_atomically_and_ignores_untrusted_export_metadata(management):
    client,auth,*_=management
    for items in [[body('same'),body(' same ')],[body('valid'),body('bad',expected=None)]]:
        assert client.post(ROOT+'/QUALITY/import',headers=auth,json={'cases':items}).status_code==400
    with SessionLocal() as db: assert db.query(EvalCaseOverride).count()==db.query(EvalDatasetEvent).count()==0
    value={**body(),'source':'SEED','evalType':'INTENT','createdAtMs':0,'revision':999}
    rows=ok(client.post(ROOT+'/QUALITY/import',headers=auth,json={'cases':[value]}))
    assert rows[0]['source']=='IMPORT' and rows[0]['evalType']=='QUALITY' and rows[0]['revision']==1 and rows[0]['createdAtMs']>0
    exported=ok(client.get(ROOT+'/QUALITY/export',headers=auth))
    imported=ok(client.post(ROOT+'/QUALITY/import',headers=auth,json={'cases':exported}))
    assert len(imported)==len(exported) and all(row['source']=='IMPORT' for row in imported)


def test_snapshot_reuse_and_case_insensitive_release_name_conflict(management):
    client,auth,*_=management
    first=version(client,auth,' Release-A '); second=version(client,auth,'Release-B')
    assert first['snapshotVersionId']==second['snapshotVersionId'] and first['contentHash']==second['contentHash']
    assert first['versionName']=='Release-A' and first['status']=='DRAFT' and first['createdBy']=='manager'
    assert client.post(ROOT+'/QUALITY/versions',headers=auth,json={'versionName':'release-a'}).status_code==409
    with SessionLocal() as db:
        assert db.query(EvalDatasetSnapshot).count()==1 and db.query(EvalDatasetRelease).count()==2
        row=db.scalar(select(EvalDatasetSnapshot)); assert len(datasets.verify_snapshot(row))==52


def test_frozen_version_diff_survives_working_set_edit_and_delete(management):
    client,auth,*_=management
    create(client,auth,'changed'); create(client,auth,'removed')
    before=version(client,auth)
    ok(client.put(ROOT+'/QUALITY/cases/changed',headers=headers(auth,1),json=body('changed',expected='新版要点')))
    ok(client.delete(ROOT+'/QUALITY/cases/removed',headers=headers(auth,1))); create(client,auth,'added')
    after=version(client,auth,'v2')
    diff=ok(client.get(ROOT+'/versions/diff',headers=auth,params={'fromReleaseId':before['releaseId'],'toReleaseId':after['releaseId']}))
    assert diff['addedCaseIds']==['added'] and diff['removedCaseIds']==['removed']
    assert diff['changedCases']==[{'caseId':'changed','before':{'category':'售后','expected':'期望内容','id':'changed','input':'客户问题'},
        'after':{'category':'售后','expected':'新版要点','id':'changed','input':'客户问题'}}]
    intent=version(client,auth,'intent-v1','INTENT')
    assert client.get(ROOT+'/versions/diff',headers=auth,params={'fromReleaseId':before['releaseId'],'toReleaseId':intent['releaseId']}).status_code==400


def test_independent_review_is_one_way_and_does_not_modify_the_snapshot(management):
    client,auth,*_=management
    released=version(client,auth); path=ROOT+'/versions/'+released['releaseId']+'/review'
    assert client.post(path,headers=auth,json={'decision':'APPROVED'}).status_code==403
    reviewer=other_admin(auth)
    approved=ok(client.post(path,headers=reviewer,json={'decision':'APPROVED','comment':'  核验通过  '}))
    assert approved['status']=='APPROVED' and approved['reviewedBy']=='second-admin' and approved['reviewComment']=='核验通过'
    assert approved['contentHash']==released['contentHash'] and approved['snapshotVersionId']==released['snapshotVersionId']
    assert client.post(path,headers=reviewer,json={'decision':'REJECTED'}).status_code==409
    assert client.post(path,headers=reviewer,json={'decision':'DRAFT'}).status_code==422
    with SessionLocal() as db:
        assert db.query(EvalDatasetEvent).filter_by(action='REVIEW_APPROVED').count()==1
        assert set(EvalDatasetEvent.__table__.columns.keys())=={'id','actor_id','eval_type','action','resource_id','revision','created_at_ms'}


def test_reviewer_permission_does_not_grant_working_set_edits(management,monkeypatch):
    client,auth,*_=management
    released=version(client,auth); reviewer=other_admin(auth)
    monkeypatch.setitem(admin_security.ROLE_PERMISSIONS,'REVIEWER',frozenset({'eval:view','eval:dataset-review'}))
    with SessionLocal() as db: db.get(AdminAccount,'second-admin').role='REVIEWER'; db.commit()
    assert client.post(ROOT+'/QUALITY/cases',headers=reviewer,json=body()).status_code==403
    assert ok(client.post(ROOT+'/versions/'+released['releaseId']+'/review',headers=reviewer,json={'decision':'REJECTED'}))['status']=='REJECTED'


@pytest.mark.parametrize('corruption',['hash','count','duplicate'])
def test_corrupt_snapshot_is_never_presented_or_approved(management,corruption):
    client,auth,*_=management
    released=version(client,auth); reviewer=other_admin(auth)
    with SessionLocal() as db:
        row=db.get(EvalDatasetSnapshot,released['snapshotVersionId'])
        if corruption=='hash': row.cases_json='[]'
        elif corruption=='count': row.case_count+=1
        else:
            items=json.loads(row.cases_json); items[1]=items[0]
            row.cases_json=datasets.canonical(items); row.content_hash=datasets.fingerprint('eval-dataset-v1','QUALITY',row.cases_json)
        db.commit()
    assert client.get(ROOT+'/QUALITY/versions',headers=auth).status_code==409
    assert client.post(ROOT+'/versions/'+released['releaseId']+'/review',headers=reviewer,json={'decision':'APPROVED'}).status_code==409


def test_broken_seed_assets_fail_explicitly_but_do_not_destroy_historical_versions(management,monkeypatch,tmp_path):
    client,auth,*_=management
    released=version(client,auth)
    monkeypatch.setattr(datasets,'DIRECTORY',tmp_path)
    response=client.get(ROOT+'/QUALITY/cases',headers=auth)
    assert response.status_code==503 and response.headers['cache-control']=='no-store'
    assert ok(client.get(ROOT+'/QUALITY/versions',headers=auth))[0]['releaseId']==released['releaseId']


def test_empty_effective_dataset_cannot_be_named_or_claimed_as_a_pass(management):
    client,auth,*_=management
    cases=ok(client.get(ROOT+'/QUALITY/cases',headers=auth))
    ok(client.post(ROOT+'/QUALITY/import',headers=auth,json={'cases':[{**row,'enabled':False} for row in cases]}))
    assert ok(client.get(ROOT+'/QUALITY/cases',headers=auth))==[]
    assert client.post(ROOT+'/QUALITY/versions',headers=auth,json={'versionName':'empty'}).status_code==400
    with SessionLocal() as db: assert db.query(EvalDatasetRelease).count()==0


def test_import_capacity_failure_rolls_back_the_entire_transaction(management,monkeypatch):
    client,auth,*_=management
    monkeypatch.setattr(datasets,'MAX_CASES',52)
    assert client.post(ROOT+'/QUALITY/import',headers=auth,json={'cases':[body()]}).status_code==400
    with SessionLocal() as db: assert db.query(EvalCaseOverride).count()==db.query(EvalDatasetEvent).count()==0


def test_dataset_edits_do_not_change_formal_runtime_revision(management):
    client,auth,*_=management
    with SessionLocal() as db: db.add(RuntimeSelection(id=1,revision=123)); db.commit()
    create(client,auth); version(client,auth)
    with SessionLocal() as db: assert db.get(RuntimeSelection,1).revision==123
