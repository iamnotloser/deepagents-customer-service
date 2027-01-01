"""Read-only demonstration catalog tools; no external commerce data is implied."""
import json

from langchain_core.tools import tool
from sqlalchemy import or_, select
from sqlalchemy.exc import SQLAlchemyError

from .db import SessionLocal
from .models import Product

NOTE = '以上是本地演示商品数据，不代表真实价格、库存、优惠或发货承诺。'


def valid_text(value: str, limit: int) -> str | None:
    value = value.strip()
    try:
        if not value or len(value) > limit:
            return None
        value.encode('utf-8')
    except UnicodeEncodeError:
        return None
    return value


def lookup(product_id: str, fields: tuple[str, ...]) -> str:
    value = valid_text(product_id, 200)
    if value is None:
        return json.dumps({'error': '请提供有效的商品编号或名称'}, ensure_ascii=False)
    try:
        with SessionLocal() as db:
            # Prefer the exact ID. A duplicated name must not silently select the wrong product.
            item = db.get(Product, value) if len(value) <= 40 else None
            if not item:
                matches = db.scalars(select(Product).where(Product.name == value).order_by(Product.id).limit(2)).all()
                if len(matches) > 1:
                    return json.dumps({'error': '商品名称不唯一，请提供商品编号'}, ensure_ascii=False)
                item = matches[0] if matches else None
            if not item:
                return json.dumps({'error': '未查询到商品'}, ensure_ascii=False)
            values = {'productId': item.id, 'name': item.name, 'category': item.category,
                      'price': str(item.price), 'stock': item.stock, 'description': item.description,
                      'promotion': item.promotion, 'status': item.status}
            return json.dumps({**{key: values[key] for key in fields}, 'note': NOTE}, ensure_ascii=False)
    except SQLAlchemyError:
        return json.dumps({'error': '商品查询暂时不可用，请稍后重试'}, ensure_ascii=False)


@tool
def query_product(product_id: str) -> str:
    """按编号或唯一名称查询演示商品的名称、品类、价格、描述和上下架状态。"""
    return lookup(product_id, ('productId', 'name', 'category', 'price', 'description', 'status'))


@tool
def check_product_stock(product_id: str) -> str:
    """查询演示商品记录的库存和状态；不承诺实际库存、发货或补货时间。"""
    return lookup(product_id, ('productId', 'name', 'stock', 'status'))


@tool
def query_product_promotions(product_id: str) -> str:
    """查询演示商品记录的优惠信息；空值仅表示未登记，不代表真实商家无活动。"""
    return lookup(product_id, ('productId', 'name', 'promotion', 'status'))


@tool
def recommend_products(keyword: str) -> str:
    """按名称或品类关键词查找本地演示在售商品，最多返回五条，不推测商品适用性。"""
    value = valid_text(keyword, 100)
    if value is None:
        return json.dumps({'error': '请提供有效的商品关键词'}, ensure_ascii=False)
    try:
        with SessionLocal() as db:
            rows = db.scalars(select(Product).where(Product.status == 'ON_SALE',
                or_(Product.name.contains(value, autoescape=True), Product.category.contains(value, autoescape=True)))
                .order_by(Product.id).limit(5)).all()
            return json.dumps({'items': [{'productId': item.id, 'name': item.name,
                                         'category': item.category, 'price': str(item.price)} for item in rows],
                               'note': NOTE}, ensure_ascii=False)
    except SQLAlchemyError:
        return json.dumps({'error': '商品推荐暂时不可用，请稍后重试'}, ensure_ascii=False)


CATALOG_TOOLS = [query_product, recommend_products, check_product_stock, query_product_promotions]
