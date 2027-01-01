"""Deep Agent integration. Tools derive identity from the authenticated request."""
import json

from deepagents import create_deep_agent
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI
from sqlalchemy import select

from .agent_tools import (customer_application_tools, customer_complaint_query_tool, customer_complaint_submit_tool,
                          customer_logistics_tool, customer_order_tool,
                          customer_price_protection_tool, customer_progress_tool)
from .config import settings
from .db import SessionLocal
from .memory import memory_store
from .member import membership_tools
from .model_call_recorder import ModelCallRecorder
from .models import Knowledge, MemoryConsent, Order
from .presentation import order_view
from .product_tools import CATALOG_TOOLS


async def answer(user_id: str, history: list[dict], session_id: str = '', message_id: str = '',
                 user_token: str = '') -> str:
    if not settings.model_base_url or not settings.model or not settings.model_api_key:
        raise RuntimeError('尚未配置模型接口地址、模型名称或 API Key')

    @tool
    def get_my_orders() -> str:
        """查询当前已登录用户的演示订单。不会查询其他用户的订单。"""
        with SessionLocal() as db:
            rows = db.scalars(select(Order).where(Order.user_id == user_id).limit(20)).all()
            return json.dumps([order_view(o) for o in rows], ensure_ascii=False)

    @tool
    def search_faq(query: str) -> str:
        """按用户的问题搜索当前演示知识库，返回匹配的问题与答案。"""
        with SessionLocal() as db:
            rows = db.scalars(select(Knowledge).limit(100)).all()
            # Small deterministic demo search; not a vector retrieval implementation.
            terms = set(query.strip())
            ranked = sorted(rows, key=lambda x: len(terms.intersection(x.question)), reverse=True)
            hits = [x for x in ranked if terms.intersection(x.question)][:3]
            return json.dumps([{'question': x.question, 'answer': x.answer} for x in hits], ensure_ascii=False)

    @tool
    def recall_my_preferences() -> str:
        """仅在用户的问题与个人偏好相关时，查询当前用户授权保存的个人记忆。"""
        with SessionLocal() as db:
            consent = db.get(MemoryConsent, user_id)
            if not consent or not consent.granted:
                return '用户没有开启长期记忆。'
            entries = memory_store.list(db, user_id, 20)
            return json.dumps([e.content for e in entries], ensure_ascii=False)

    model = ChatOpenAI(model=settings.model, base_url=settings.model_base_url,
                       api_key=settings.model_api_key, timeout=45, max_retries=1)
    tools = [get_my_orders, search_faq, recall_my_preferences, customer_progress_tool(user_id),
             customer_price_protection_tool(user_id), customer_logistics_tool(user_id), customer_order_tool(user_id),
             customer_complaint_query_tool(user_id)]
    tools.extend(CATALOG_TOOLS)
    tools.extend(membership_tools(user_id))
    if session_id and message_id and user_token:
        tools.extend(customer_application_tools(user_id, session_id, message_id, user_token))
        tools.append(customer_complaint_submit_tool(user_id, session_id, message_id, user_token))
    agent = create_deep_agent(
        model=model,
        tools=tools,
        system_prompt=('你是中文客服助手。请根据工具返回的事实回答，资料不足时明确说明。'
                       '不要编造订单、退款、物流或商品结果。当前订单、商品和知识库均为演示数据，会员数据也仅供演示。'
                       '仅在用户明确要求时登记退换货、发票或投诉申请，申请不等于已批准、开票或发送。'
                       '不要声称能执行退款。用户需要人工时提示使用页面中的转人工按钮。'),
    )
    config = {'recursion_limit': 20}
    if session_id and message_id and user_token:
        config['callbacks'] = [ModelCallRecorder(session_id, message_id, settings.model)]
    result = await agent.ainvoke({'messages': history}, config=config)
    final = result['messages'][-1]
    if getattr(final, 'type', '') != 'ai' or getattr(final, 'tool_calls', None):
        raise RuntimeError('模型未产生可展示的最终回复')
    text = final.text
    if not isinstance(text, str) or not text.strip():
        raise RuntimeError('模型返回空回复')
    return text
