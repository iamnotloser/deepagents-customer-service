"""Create clearly labelled example FAQ entries; never modifies existing entries."""
from decimal import Decimal
from sqlalchemy import select

from app.db import SessionLocal
from app.models import Knowledge, Product

samples = [
    ('演示：如何申请售后？', '【演示数据】请联系人工客服创建售后工单；实际规则以真实商家政策为准。', '售后,退货,换货'),
    ('演示：如何查询物流？', '【演示数据】可以在订单页面查看示例订单；真实物流需要对接实际业务系统。', '物流,快递'),
]

with SessionLocal() as db:
    for question, answer, keywords in samples:
        if not db.scalar(select(Knowledge.id).where(Knowledge.question == question)):
            db.add(Knowledge(question=question, answer=answer, keywords=keywords, source='本地演示 FAQ'))
    for product in [
        Product(id='DEMO-P01', name='演示无线耳机', category='耳机', price=Decimal('99.00'), stock=12,
                description='演示商品，实际参数请以商家信息为准。', promotion=None, status='ON_SALE'),
        Product(id='DEMO-P02', name='演示运动水杯', category='运动', price=Decimal('29.90'), stock=0,
                description='演示商品，实际参数请以商家信息为准。', promotion='演示活动，非真实优惠。', status='ON_SALE'),
    ]:
        if db.get(Product, product.id) is None:
            db.add(product)
    db.commit()
print('Example knowledge and product entries are available.')
