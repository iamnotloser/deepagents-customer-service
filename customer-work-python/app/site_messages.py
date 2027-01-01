"""后台站内消息中心：当前管理员的分页、未读数与标记已读。"""
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from .admin import current_admin, result
from .customer import now_ms
from .db import get_db
from .models import AdminAccount, SiteMessage

router = APIRouter(prefix='/api/message')


def format_time(milliseconds: int) -> str:
    return datetime.fromtimestamp(milliseconds / 1000).strftime('%Y-%m-%d %H:%M:%S')


def message_view(item: SiteMessage) -> dict:
    return {
        'id': item.id, 'title': item.title, 'content': item.content or '',
        'bizType': item.biz_type, 'bizId': item.biz_id, 'link': item.link,
        'readFlag': 1 if item.read_flag else 0, 'createTime': format_time(item.created_at_ms),
    }


@router.get('/page')
def page_messages(page: int = Query(default=1, ge=1), size: int = Query(default=10, ge=1, le=100),
                  readFlag: int | None = Query(default=None, ge=0, le=1),
                  account: AdminAccount = Depends(current_admin), db: Session = Depends(get_db)):
    conditions = [SiteMessage.user_id == account.id]
    if readFlag is not None:
        conditions.append(SiteMessage.read_flag.is_(readFlag == 1))
    total = db.scalar(select(func.count()).select_from(SiteMessage).where(*conditions))
    rows = db.scalars(select(SiteMessage).where(*conditions)
                      .order_by(SiteMessage.read_flag.asc(), SiteMessage.created_at_ms.desc(),
                                SiteMessage.id.desc())
                      .offset((page - 1) * size).limit(size)).all()
    return result({'pageNum': page, 'pageSize': size, 'total': total,
                   'list': [message_view(item) for item in rows]})


@router.get('/unread-count')
def unread_count(account: AdminAccount = Depends(current_admin), db: Session = Depends(get_db)):
    count = db.scalar(select(func.count()).select_from(SiteMessage)
                      .where(SiteMessage.user_id == account.id, SiteMessage.read_flag.is_(False)))
    return result(count or 0)


@router.post('/{message_id}/read')
def mark_read(message_id: int, account: AdminAccount = Depends(current_admin), db: Session = Depends(get_db)):
    item = db.get(SiteMessage, message_id)
    if item is None:
        raise HTTPException(404, f'消息不存在: {message_id}')
    if item.user_id != account.id:
        raise HTTPException(403, '无权操作他人消息')
    if item.read_flag:
        return result(None)
    timestamp = now_ms()
    item.read_flag = True
    item.read_time_ms = timestamp
    item.updated_at_ms = timestamp
    db.commit()
    return result(None)


@router.post('/read-all')
def mark_all_read(account: AdminAccount = Depends(current_admin), db: Session = Depends(get_db)):
    timestamp = now_ms()
    db.execute(update(SiteMessage)
               .where(SiteMessage.user_id == account.id, SiteMessage.read_flag.is_(False))
               .values(read_flag=True, read_time_ms=timestamp, updated_at_ms=timestamp))
    db.commit()
    return result(None)
