"""Create clearly labelled example FAQ entries; never modifies existing entries."""
from sqlalchemy import select

from app.db import SessionLocal
from app.models import Knowledge

samples = [
    ('演示：如何申请售后？', '【演示数据】请联系人工客服创建售后工单；实际规则以真实商家政策为准。'),
    ('演示：如何查询物流？', '【演示数据】可以在订单页面查看示例订单；真实物流需要对接实际业务系统。'),
]

with SessionLocal() as db:
    for question, answer in samples:
        if not db.scalar(select(Knowledge.id).where(Knowledge.question == question)):
            db.add(Knowledge(question=question, answer=answer))
    db.commit()
print('Example knowledge entries are available.')
