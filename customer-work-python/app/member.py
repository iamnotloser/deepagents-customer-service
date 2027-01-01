"""Read local demonstration membership for the authenticated customer."""
import json

from fastapi import APIRouter, Depends
from langchain_core.tools import tool
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from .db import SessionLocal, get_db
from .models import DemoMember, User
from .security import current_user

router = APIRouter(prefix='/api/customer/user')
NOTE = '这是本地演示会员数据，不代表真实积分、兑换规则或会员权益。'


def view(member: DemoMember | None) -> dict:
    if member is None:
        return {'member': None, 'note': '尚无演示会员记录；未接入真实会员系统。'}
    return {'member': {'level': member.level, 'points': member.points, 'pointsExpiring': member.points_expiring,
                       'benefits': member.benefits, 'nextLevel': member.next_level,
                       'upgradeGap': str(member.upgrade_gap) if member.upgrade_gap is not None else None},
            'note': NOTE}


@router.get('/membership')
def my_membership(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return view(db.get(DemoMember, user.id))


def membership_tools(user_id: str):
    def read(fields: tuple[str, ...]) -> str:
        try:
            with SessionLocal() as db:
                result = view(db.get(DemoMember, user_id))
                if result['member'] is not None:
                    result['member'] = {key: result['member'][key] for key in fields}
                return json.dumps(result, ensure_ascii=False)
        except SQLAlchemyError:
            return json.dumps({'error': '会员查询暂时不可用，请稍后重试'}, ensure_ascii=False)

    @tool
    def query_my_points() -> str:
        """查询当前登录客户的演示会员积分及记录中的到期积分；不查询其他客户。"""
        return read(('points', 'pointsExpiring'))

    @tool
    def query_my_member_level() -> str:
        """查询当前登录客户的演示会员等级、权益及记录中的升级信息；不查询其他客户。"""
        return read(('level', 'benefits', 'nextLevel', 'upgradeGap'))

    return [query_my_points, query_my_member_level]
