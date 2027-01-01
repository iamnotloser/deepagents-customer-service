from decimal import Decimal

from sqlalchemy import BigInteger, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


class User(Base):
    __tablename__ = 'users'
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(256))
    nickname: Mapped[str] = mapped_column(String(80))
    phone: Mapped[str] = mapped_column(String(32), default='')
    avatar_url: Mapped[str | None] = mapped_column(String(255), nullable=True)
    session_epoch: Mapped[int] = mapped_column(Integer, default=0)


class AdminAccount(Base):
    """后台身份与客户身份分表，权限在服务端决定。"""
    __tablename__ = 'admin_accounts'
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(256))
    nickname: Mapped[str] = mapped_column(String(80))
    role: Mapped[str] = mapped_column(String(32))
    enabled: Mapped[bool] = mapped_column(default=True)
    session_epoch: Mapped[int] = mapped_column(Integer, default=0)


class Ticket(Base):
    __tablename__ = 'tickets'
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey('users.id'), index=True)
    title: Mapped[str] = mapped_column(String(200), default='客服咨询')
    category: Mapped[str] = mapped_column(String(32), default='CONSULT')
    priority: Mapped[str] = mapped_column(String(32), default='NORMAL')
    status: Mapped[str] = mapped_column(String(32), default='AI_SERVING', index=True)
    assignee: Mapped[str | None] = mapped_column(String(80), nullable=True)
    handoff_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolve_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    reopen_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger)


class TicketEvent(Base):
    __tablename__ = 'ticket_events'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ticket_id: Mapped[str] = mapped_column(ForeignKey('tickets.id'), index=True)
    event_type: Mapped[str] = mapped_column(String(40))
    from_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_status: Mapped[str] = mapped_column(String(32))
    actor_type: Mapped[str] = mapped_column(String(20))
    actor_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)


class Message(Base):
    __tablename__ = 'messages'
    __table_args__ = (UniqueConstraint('session_id', 'client_msg_id', name='uq_session_client_message'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    message_id: Mapped[str] = mapped_column(String(40), unique=True)
    session_id: Mapped[str] = mapped_column(String(40), index=True)
    ticket_id: Mapped[str] = mapped_column(ForeignKey('tickets.id'))
    sender_type: Mapped[str] = mapped_column(String(16))
    sender_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    content: Mapped[str] = mapped_column(Text)
    client_msg_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)


class ModelCallObservation(Base):
    """One real model invocation; usage may be absent, and no cost is inferred."""
    __tablename__ = 'model_call_observations'
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    session_id: Mapped[str] = mapped_column(ForeignKey('tickets.session_id'), index=True)
    message_id: Mapped[str] = mapped_column(ForeignKey('messages.message_id'), index=True)
    model_name: Mapped[str] = mapped_column(String(128))
    started_at_ms: Mapped[int] = mapped_column(BigInteger, index=True)
    finished_at_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status: Mapped[str] = mapped_column(String(16))
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)

class Order(Base):
    __tablename__ = 'demo_orders'
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey('users.id'), index=True)
    product_name: Mapped[str] = mapped_column(String(200))
    amount: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(30))
    receiver_addr: Mapped[str | None] = mapped_column(String(500), nullable=True)
    logistics_trace: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)


class OrderActionAudit(Base):
    __tablename__ = 'order_action_audit'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(ForeignKey('demo_orders.id'), index=True)
    admin_id: Mapped[str] = mapped_column(ForeignKey('admin_accounts.id'))
    action: Mapped[str] = mapped_column(String(32))
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)


class Complaint(Base):
    """客户投诉和人工处理结果；登记与解决是两个独立状态。"""
    __tablename__ = 'complaints'
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey('users.id'), index=True)
    session_id: Mapped[str] = mapped_column(ForeignKey('tickets.session_id'), index=True)
    message_id: Mapped[str] = mapped_column(ForeignKey('messages.message_id'), unique=True)
    order_id: Mapped[str | None] = mapped_column(ForeignKey('demo_orders.id'), nullable=True)
    content: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), index=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)
    handled_at_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    handled_by: Mapped[str | None] = mapped_column(String(40), nullable=True)
    resolution: Mapped[str | None] = mapped_column(Text, nullable=True)


class DemoMember(Base):
    """Local example membership bound to one customer, never a real loyalty account."""
    __tablename__ = 'demo_members'
    user_id: Mapped[str] = mapped_column(ForeignKey('users.id'), primary_key=True)
    level: Mapped[str] = mapped_column(String(80))
    points: Mapped[int] = mapped_column(Integer)
    points_expiring: Mapped[int] = mapped_column(Integer)
    benefits: Mapped[str] = mapped_column(Text)
    next_level: Mapped[str | None] = mapped_column(String(80), nullable=True)
    upgrade_gap: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)


class Product(Base):
    """Local demonstration catalog; inventory and promotion are not live commerce data."""
    __tablename__ = 'demo_products'
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(100))
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    stock: Mapped[int] = mapped_column(Integer)
    description: Mapped[str] = mapped_column(Text)
    promotion: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), index=True)


class Knowledge(Base):
    __tablename__ = 'knowledge_faq'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    question: Mapped[str] = mapped_column(String(300))
    answer: Mapped[str] = mapped_column(Text)
    keywords: Mapped[str | None] = mapped_column(String(255), nullable=True)
    source: Mapped[str | None] = mapped_column(String(255), nullable=True)
    enabled: Mapped[bool] = mapped_column(default=True, server_default='1')
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default='1')
    updated_at_ms: Mapped[int] = mapped_column(BigInteger, default=0, server_default='0')
    deleted_at_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    creation_key: Mapped[str | None] = mapped_column(String(36), unique=True, index=True, nullable=True)
    creation_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)


class FaqChangeEvent(Base):
    __tablename__ = 'faq_change_events'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    faq_id: Mapped[int] = mapped_column(ForeignKey('knowledge_faq.id'), index=True)
    actor_id: Mapped[str] = mapped_column(String(40))
    action: Mapped[str] = mapped_column(String(20))
    revision: Mapped[int] = mapped_column(Integer)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)


class MemoryConsent(Base):
    __tablename__ = 'memory_consent'
    user_id: Mapped[str] = mapped_column(ForeignKey('users.id'), primary_key=True)
    granted: Mapped[bool] = mapped_column(default=False)
    version: Mapped[str | None] = mapped_column(String(40), nullable=True)
    granted_at_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    withdrawn_at_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger)


class UserMemory(Base):
    __tablename__ = 'user_memory'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(ForeignKey('users.id'), index=True)
    content: Mapped[str] = mapped_column(String(500))
    created_at_ms: Mapped[int] = mapped_column(BigInteger)


class MessageFeedback(Base):
    """消息级点赞/点踩；以 messageId 为自然主键，重复提交按最新一次覆盖（upsert）。"""
    __tablename__ = 'message_feedback'
    message_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(40), index=True)
    type: Mapped[str] = mapped_column(String(10))
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)


class CsatSurvey(Base):
    """会话级满意度调查；每个会话只有一条记录，重复邀请不重置已有评分。"""
    __tablename__ = 'csat_survey'
    session_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    scope_id: Mapped[str] = mapped_column(String(40), default='default')
    score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    invited_at_ms: Mapped[int] = mapped_column(BigInteger)
    submitted_at_ms: Mapped[int] = mapped_column(BigInteger, default=0)

class ChatAttachment(Base):
    """聊天附件元数据；原始字节仅按服务端生成的 UUID 路径落盘，原始文件名不参与路径。"""
    __tablename__ = 'chat_attachments'
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(40), default='', index=True)
    message_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    uploader_id: Mapped[str] = mapped_column(ForeignKey('users.id'), index=True)
    channel: Mapped[str] = mapped_column(String(20), default='user_chat')
    file_name: Mapped[str] = mapped_column(String(255))
    extension: Mapped[str] = mapped_column(String(20))
    mime_type: Mapped[str] = mapped_column(String(120))
    file_size: Mapped[int] = mapped_column(BigInteger)
    storage_path: Mapped[str] = mapped_column(String(255))
    parse_status: Mapped[str] = mapped_column(String(16))
    parsed_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)


class SlotFillingProgress(Base):
    """多轮槽位收集进度；progress_key = sessionId:formName，对应 Java cw_slot_filling_progress。"""
    __tablename__ = 'slot_filling_progress'
    progress_key: Mapped[str] = mapped_column(String(191), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(128), index=True)
    form_name: Mapped[str] = mapped_column(String(32))
    asking: Mapped[str | None] = mapped_column(String(64), nullable=True)
    collected_json: Mapped[str] = mapped_column(Text, default='{}')
    updated_at_ms: Mapped[int] = mapped_column(BigInteger)


class ApprovalRequest(Base):
    """人工审批单（Human-in-the-Loop）；退款信息收齐后生成 PENDING 待人工审批记录。"""
    __tablename__ = 'approval_requests'
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    type: Mapped[str] = mapped_column(String(20), index=True)
    session_id: Mapped[str] = mapped_column(String(128), index=True)
    order_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    amount: Mapped[str | None] = mapped_column(String(30), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(20), default='PENDING')
    operator: Mapped[str | None] = mapped_column(String(80), nullable=True)
    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at_ms: Mapped[int] = mapped_column(BigInteger, default=0)
    execution_status: Mapped[str] = mapped_column(String(20), default='NOT_APPLICABLE')
    execution_failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    execution_attempts: Mapped[int] = mapped_column(Integer, default=0)
    refund_no: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True, index=True)
    executed_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    executed_at_ms: Mapped[int] = mapped_column(BigInteger, default=0)
    write_back_status: Mapped[str] = mapped_column(String(16), default='NONE')


class AfterSalesRequest(Base):
    """订单的退款、退货或换货申请；有关联审批单时不能绕开审批处理。"""
    __tablename__ = 'after_sales_requests'
    refund_no: Mapped[str] = mapped_column(String(40), primary_key=True)
    order_id: Mapped[str] = mapped_column(ForeignKey('demo_orders.id'), index=True)
    type: Mapped[str] = mapped_column(String(20), index=True)
    status: Mapped[str] = mapped_column(String(20), index=True, default='PENDING')
    amount: Mapped[str | None] = mapped_column(String(30), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    new_spec: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)
    operator: Mapped[str | None] = mapped_column(String(80), nullable=True)
    handle_note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    handled_at_ms: Mapped[int] = mapped_column(BigInteger, default=0)


class InvoiceRequest(Base):
    """发票申请及人工登记的处理结果，不直接连接开票服务。"""
    __tablename__ = 'invoice_requests'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(ForeignKey('demo_orders.id'), index=True)
    customer_request_key: Mapped[str | None] = mapped_column(String(40), nullable=True, unique=True, index=True)
    invoice_title: Mapped[str | None] = mapped_column(String(200), nullable=True)
    status: Mapped[str] = mapped_column(String(20), index=True, default='PENDING')
    invoice_no: Mapped[str | None] = mapped_column(String(64), nullable=True)
    operator: Mapped[str | None] = mapped_column(String(80), nullable=True)
    handle_note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)
    handled_at_ms: Mapped[int] = mapped_column(BigInteger, default=0)


class SemanticCacheEntry(Base):
    """通用问答的语义缓存；向量以 JSON 文本保存，相似度在应用层计算。"""
    __tablename__ = 'semantic_cache_entries'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    scope_id: Mapped[str] = mapped_column(String(40), index=True, default='default')
    intent: Mapped[str] = mapped_column(String(32), default='consult')
    question: Mapped[str] = mapped_column(String(500), index=True)
    answer: Mapped[str] = mapped_column(Text)
    embedding: Mapped[str] = mapped_column(Text)
    model_name: Mapped[str] = mapped_column(String(128))
    hit_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)
    last_hit_at_ms: Mapped[int] = mapped_column(BigInteger, default=0)
    expires_at_ms: Mapped[int] = mapped_column(BigInteger, index=True)
