from decimal import Decimal

from sqlalchemy import (BigInteger, Boolean, Float, ForeignKey, Integer, LargeBinary, Numeric, String, Text,
                        UniqueConstraint)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.mysql import LONGTEXT, LONGBLOB

from .db import Base


class ModelDeployment(Base):
    __tablename__ = 'model_deployments'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    deployment_code: Mapped[str] = mapped_column(String(80), unique=True)
    model_name: Mapped[str] = mapped_column(String(120))
    model_key: Mapped[str] = mapped_column(String(128))
    base_url: Mapped[str] = mapped_column(String(512))
    credential_source: Mapped[str] = mapped_column(String(16))
    credential_ciphertext: Mapped[str | None] = mapped_column(Text, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    test_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    test_time_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger)


class AgentDefinition(Base):
    __tablename__ = 'agent_definitions'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    agent_code: Mapped[str] = mapped_column(String(80), unique=True)
    agent_name: Mapped[str] = mapped_column(String(120))
    model_id: Mapped[int] = mapped_column(ForeignKey('model_deployments.id'))
    system_prompt: Mapped[str] = mapped_column(Text)
    temperature: Mapped[float | None] = mapped_column(Float(53), nullable=True)
    top_p: Mapped[float | None] = mapped_column(Float(53), nullable=True)
    max_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    recursion_limit: Mapped[int] = mapped_column(Integer, default=20)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    mcp_bindings_json: Mapped[str] = mapped_column(Text, default='[]')
    skill_bindings_json: Mapped[str] = mapped_column(Text, default='[]')
    system_tool_bindings_json: Mapped[str] = mapped_column(Text, default='[]')
    knowledge_bindings_json: Mapped[str] = mapped_column(Text, default='[]')
    created_at_ms: Mapped[int] = mapped_column(BigInteger)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger)


class RuntimeSelection(Base):
    """Singleton also serializes model/agent mutations across operators and processes."""
    __tablename__ = 'runtime_selection'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    default_model_id: Mapped[int | None] = mapped_column(ForeignKey('model_deployments.id'), nullable=True)
    default_agent_id: Mapped[int | None] = mapped_column(ForeignKey('agent_definitions.id'), nullable=True)
    revision: Mapped[int] = mapped_column(Integer, default=1)


class RuntimeConfigEvent(Base):
    __tablename__ = 'runtime_config_events'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    actor_id: Mapped[str] = mapped_column(String(40))
    resource_type: Mapped[str] = mapped_column(String(16))
    resource_id: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(24))
    revision: Mapped[int] = mapped_column(Integer)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)


class McpEndpoint(Base):
    __tablename__ = 'mcp_endpoints'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    mcp_name: Mapped[str] = mapped_column(String(120), unique=True)
    url: Mapped[str] = mapped_column(String(512))
    description: Mapped[str] = mapped_column(String(1000), default='')
    secret_ciphertext: Mapped[str | None] = mapped_column(Text, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    catalog_json: Mapped[str] = mapped_column(Text, default='[]')
    approved_tools_json: Mapped[str] = mapped_column(Text, default='[]')
    contract_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    tested_at_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger)


class AgentDraft(Base):
    __tablename__ = 'agent_drafts'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    owner_id: Mapped[str] = mapped_column(ForeignKey('admin_accounts.id'), index=True)
    agent_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    base_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    title: Mapped[str] = mapped_column(String(120))
    version: Mapped[int] = mapped_column(Integer)
    configuration_json: Mapped[str] = mapped_column(Text)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger)
    published_at_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    deleted_at_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)




class EvalCaseOverride(Base):
    __tablename__ = 'eval_case_overrides'
    __table_args__ = (UniqueConstraint('eval_type','case_key'),)
    sequence: Mapped[int] = mapped_column(Integer,primary_key=True,autoincrement=True)
    eval_type: Mapped[str] = mapped_column(String(10),index=True)
    case_key: Mapped[str] = mapped_column(String(64))
    case_id: Mapped[str] = mapped_column(String(64))
    input: Mapped[str] = mapped_column(String(1024))
    expected: Mapped[str | None] = mapped_column(String(1024),nullable=True)
    category: Mapped[str | None] = mapped_column(String(64),nullable=True)
    source: Mapped[str] = mapped_column(String(10))
    enabled: Mapped[bool] = mapped_column(Boolean)
    origin_ref: Mapped[str | None] = mapped_column(String(64),nullable=True)
    revision: Mapped[int] = mapped_column(Integer)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)


class EvalDatasetSnapshot(Base):
    __tablename__ = 'eval_dataset_snapshots'
    __table_args__ = (UniqueConstraint('eval_type','content_hash'),)
    id: Mapped[str] = mapped_column(String(36),primary_key=True)
    eval_type: Mapped[str] = mapped_column(String(10))
    content_hash: Mapped[str] = mapped_column(String(64))
    case_count: Mapped[int] = mapped_column(Integer)
    cases_json: Mapped[str] = mapped_column(Text().with_variant(LONGTEXT(),'mysql'))
    created_at_ms: Mapped[int] = mapped_column(BigInteger)


class EvalDatasetRelease(Base):
    __tablename__ = 'eval_dataset_releases'
    __table_args__ = (UniqueConstraint('eval_type','name_key'),)
    id: Mapped[str] = mapped_column(String(36),primary_key=True)
    eval_type: Mapped[str] = mapped_column(String(10),index=True)
    version_name: Mapped[str] = mapped_column(String(128))
    name_key: Mapped[str] = mapped_column(String(64))
    snapshot_id: Mapped[str] = mapped_column(ForeignKey('eval_dataset_snapshots.id'))
    status: Mapped[str] = mapped_column(String(10))
    created_by: Mapped[str] = mapped_column(ForeignKey('admin_accounts.id'))
    reviewed_by: Mapped[str | None] = mapped_column(ForeignKey('admin_accounts.id'),nullable=True)
    review_comment: Mapped[str | None] = mapped_column(String(500),nullable=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)
    reviewed_at_ms: Mapped[int | None] = mapped_column(BigInteger,nullable=True)


class EvalDatasetEvent(Base):
    __tablename__ = 'eval_dataset_events'
    id: Mapped[int] = mapped_column(Integer,primary_key=True,autoincrement=True)
    actor_id: Mapped[str] = mapped_column(ForeignKey('admin_accounts.id'))
    eval_type: Mapped[str] = mapped_column(String(10))
    action: Mapped[str] = mapped_column(String(30))
    resource_id: Mapped[str] = mapped_column(String(64))
    revision: Mapped[int | None] = mapped_column(Integer,nullable=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)


class AgentDraftTrial(Base):
    __tablename__ = 'agent_draft_trials'
    owner_id: Mapped[str] = mapped_column(ForeignKey('admin_accounts.id'),primary_key=True)
    draft_id: Mapped[str] = mapped_column(ForeignKey('agent_drafts.id'),primary_key=True)
    id: Mapped[str] = mapped_column(String(36),primary_key=True)
    draft_version: Mapped[int] = mapped_column(Integer)
    input: Mapped[str] = mapped_column(String(4000))
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    configuration_fingerprint: Mapped[str] = mapped_column(String(64))
    snapshot_json: Mapped[str] = mapped_column(Text().with_variant(LONGTEXT(),'mysql'))
    phase: Mapped[str] = mapped_column(String(20))
    error_code: Mapped[str | None] = mapped_column(String(40),nullable=True)
    accepted_at_ms: Mapped[int] = mapped_column(BigInteger)
    deadline_at_ms: Mapped[int] = mapped_column(BigInteger)
    finished_at_ms: Mapped[int | None] = mapped_column(BigInteger,nullable=True)
    result_json: Mapped[str | None] = mapped_column(Text().with_variant(LONGTEXT(),'mysql'),nullable=True)


class AgentPublication(Base):
    __tablename__ = 'agent_publications'
    __table_args__ = (UniqueConstraint('draft_id', 'draft_version', name='uq_agent_draft_publication'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    draft_id: Mapped[str] = mapped_column(String(36))
    draft_version: Mapped[int] = mapped_column(Integer)
    actor_id: Mapped[str] = mapped_column(String(40))
    agent_id: Mapped[int] = mapped_column(Integer, index=True)
    agent_revision: Mapped[int] = mapped_column(Integer)
    snapshot_json: Mapped[str] = mapped_column(Text)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)


class McpToolCall(Base):
    __tablename__ = 'mcp_tool_calls'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    mcp_id: Mapped[int] = mapped_column(Integer, index=True)
    mcp_revision: Mapped[int] = mapped_column(Integer)
    user_id: Mapped[str] = mapped_column(String(40))
    session_id: Mapped[str] = mapped_column(String(40))
    tool_name: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))
    error_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    started_at_ms: Mapped[int] = mapped_column(BigInteger)
    finished_at_ms: Mapped[int] = mapped_column(BigInteger)


class User(Base):
    __tablename__ = 'users'
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(256))
    nickname: Mapped[str] = mapped_column(String(80))
    phone: Mapped[str] = mapped_column(String(32), default='')
    avatar_url: Mapped[str | None] = mapped_column(String(255), nullable=True)
    level_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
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
    level_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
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
    answer_evidence_json: Mapped[str | None] = mapped_column(Text().with_variant(LONGTEXT,'mysql'),nullable=True)
    reply_to_message_id: Mapped[str | None] = mapped_column(String(40),nullable=True,index=True,unique=True)
    client_msg_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)


class AgentTurnObservation(Base):
    __tablename__ = 'agent_turn_observations'
    message_id: Mapped[str] = mapped_column(String(40),primary_key=True)
    session_id: Mapped[str] = mapped_column(String(40),index=True)
    user_id: Mapped[str] = mapped_column(String(40))
    agent_id: Mapped[int | None] = mapped_column(Integer,nullable=True)
    agent_revision: Mapped[int | None] = mapped_column(Integer,nullable=True)
    model_name: Mapped[str] = mapped_column(String(128))
    prompt_fingerprint: Mapped[str | None] = mapped_column(String(16),nullable=True)
    status: Mapped[str] = mapped_column(String(20))
    tool_capture_status: Mapped[str] = mapped_column(String(20))
    knowledge_capture_status: Mapped[str] = mapped_column(String(20))
    started_at_ms: Mapped[int] = mapped_column(BigInteger)
    finished_at_ms: Mapped[int | None] = mapped_column(BigInteger,nullable=True)


class ToolExecutionObservation(Base):
    __tablename__ = 'tool_execution_observations'
    id: Mapped[str] = mapped_column(String(40),primary_key=True)
    message_id: Mapped[str] = mapped_column(ForeignKey('agent_turn_observations.message_id'),index=True)
    tool_name: Mapped[str] = mapped_column(String(128))
    tool_kind: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20))
    started_at_ms: Mapped[int] = mapped_column(BigInteger)
    finished_at_ms: Mapped[int | None] = mapped_column(BigInteger,nullable=True)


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


class FaqRevision(Base):
    __tablename__ = 'faq_revisions'
    __table_args__ = (UniqueConstraint('faq_id','revision'),)
    id: Mapped[int] = mapped_column(Integer,primary_key=True,autoincrement=True)
    faq_id: Mapped[int] = mapped_column(ForeignKey('knowledge_faq.id'),index=True)
    revision: Mapped[int] = mapped_column(Integer)
    question: Mapped[str] = mapped_column(String(300))
    answer: Mapped[str] = mapped_column(Text)
    source: Mapped[str | None] = mapped_column(String(255),nullable=True)
    content_hash: Mapped[str] = mapped_column(String(64))


class FaqChangeEvent(Base):
    __tablename__ = 'faq_change_events'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    faq_id: Mapped[int] = mapped_column(ForeignKey('knowledge_faq.id'), index=True)
    actor_id: Mapped[str] = mapped_column(String(40))
    action: Mapped[str] = mapped_column(String(20))
    revision: Mapped[int] = mapped_column(Integer)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)


class ManagedKnowledgeBase(Base):
    __tablename__ = 'managed_knowledge_bases'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128))
    status: Mapped[int] = mapped_column(Integer, default=1)
    creation_key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    creation_hash: Mapped[str] = mapped_column(String(64))
    created_at_ms: Mapped[int] = mapped_column(BigInteger)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger)
    revision: Mapped[int] = mapped_column(Integer, default=1)


class ManagedKnowledgeSource(Base):
    __tablename__ = 'managed_knowledge_sources'
    __table_args__ = (UniqueConstraint('base_id', 'code', name='uq_knowledge_source_code'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    base_id: Mapped[int] = mapped_column(ForeignKey('managed_knowledge_bases.id'), index=True)
    code: Mapped[str] = mapped_column(String(128))
    name: Mapped[str] = mapped_column(String(128))
    status: Mapped[int] = mapped_column(Integer, default=1)
    creation_key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    creation_hash: Mapped[str] = mapped_column(String(64))
    acl_json: Mapped[str] = mapped_column(Text)
    freshness_sla_minutes: Mapped[int] = mapped_column(Integer, default=1440)
    quality_threshold: Mapped[Decimal] = mapped_column(Numeric(5, 4), default=Decimal('0.8'))
    checkpoint: Mapped[str | None] = mapped_column(String(512), nullable=True)
    last_success_at_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger)


class ManagedKnowledgeDocument(Base):
    __tablename__ = 'managed_knowledge_documents'
    __table_args__ = (UniqueConstraint('source_id', 'external_key', name='uq_knowledge_document_external'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[int] = mapped_column(ForeignKey('managed_knowledge_sources.id'), index=True)
    external_id: Mapped[str] = mapped_column(String(512))
    external_key: Mapped[str] = mapped_column(String(64))
    current_revision_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    deleted: Mapped[bool] = mapped_column(default=False)


class ManagedKnowledgeRevision(Base):
    __tablename__ = 'managed_knowledge_revisions'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(ForeignKey('managed_knowledge_documents.id'), index=True)
    parent_revision_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    operation: Mapped[str] = mapped_column(String(10))
    title: Mapped[str | None] = mapped_column(String(512), nullable=True)
    content: Mapped[str | None] = mapped_column(Text().with_variant(LONGTEXT(), 'mysql'), nullable=True)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_uri: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    source_version: Mapped[str | None] = mapped_column(String(255), nullable=True)
    source_updated_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    acl_json: Mapped[str] = mapped_column(Text)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)


class ManagedKnowledgeVersion(Base):
    __tablename__ = 'managed_knowledge_versions'
    __table_args__ = (UniqueConstraint('base_id', 'version_no', name='uq_knowledge_base_version'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    base_id: Mapped[int] = mapped_column(ForeignKey('managed_knowledge_bases.id'), index=True)
    version_no: Mapped[int] = mapped_column(Integer)
    snapshot_hash: Mapped[str] = mapped_column(String(64))
    document_count: Mapped[int] = mapped_column(Integer)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)


class ManagedKnowledgeVersionDocument(Base):
    __tablename__ = 'managed_knowledge_version_documents'
    __table_args__ = (UniqueConstraint('version_id', 'document_id', name='uq_knowledge_version_document'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    version_id: Mapped[int] = mapped_column(ForeignKey('managed_knowledge_versions.id'), index=True)
    document_id: Mapped[int] = mapped_column(ForeignKey('managed_knowledge_documents.id'))
    revision_id: Mapped[int] = mapped_column(ForeignKey('managed_knowledge_revisions.id'))


class ManagedKnowledgeSyncRun(Base):
    __tablename__ = 'managed_knowledge_sync_runs'
    __table_args__ = (UniqueConstraint('source_id', 'request_key', name='uq_knowledge_sync_request'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[int] = mapped_column(ForeignKey('managed_knowledge_sources.id'), index=True)
    request_id: Mapped[str] = mapped_column(String(128))
    request_key: Mapped[str] = mapped_column(String(64))
    payload_hash: Mapped[str] = mapped_column(String(64))
    checkpoint_before: Mapped[str | None] = mapped_column(String(512), nullable=True)
    checkpoint_after: Mapped[str] = mapped_column(String(512))
    full_snapshot: Mapped[bool] = mapped_column(default=False)
    received_count: Mapped[int] = mapped_column(Integer)
    upserted_count: Mapped[int] = mapped_column(Integer)
    deleted_count: Mapped[int] = mapped_column(Integer)
    unchanged_count: Mapped[int] = mapped_column(Integer)
    active_document_count: Mapped[int] = mapped_column(Integer)
    duplicate_content_count: Mapped[int] = mapped_column(Integer)
    quality_score: Mapped[Decimal] = mapped_column(Numeric(5, 4))
    version_id: Mapped[int] = mapped_column(ForeignKey('managed_knowledge_versions.id'))
    created_at_ms: Mapped[int] = mapped_column(BigInteger)


class AgentKnowledgeBinding(Base):
    __tablename__ = 'agent_knowledge_bindings'
    agent_id: Mapped[int] = mapped_column(ForeignKey('agent_definitions.id'), primary_key=True)
    base_id: Mapped[int] = mapped_column(ForeignKey('managed_knowledge_bases.id'), primary_key=True, index=True)
    version_id: Mapped[int] = mapped_column(ForeignKey('managed_knowledge_versions.id'), index=True)
    index_id: Mapped[int | None] = mapped_column(ForeignKey('knowledge_vector_indexes.id'), nullable=True, index=True)


class KnowledgeVectorIndex(Base):
    __tablename__ = 'knowledge_vector_indexes'
    __table_args__ = (UniqueConstraint('version_id', 'profile_hash'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    version_id: Mapped[int] = mapped_column(ForeignKey('managed_knowledge_versions.id'), index=True)
    profile_hash: Mapped[str] = mapped_column(String(64))
    profile_json: Mapped[str] = mapped_column(Text)
    snapshot_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))
    run_id: Mapped[str] = mapped_column(String(36))
    actor_id: Mapped[str] = mapped_column(String(64))
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    manifest_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    started_at_ms: Mapped[int] = mapped_column(BigInteger)
    finished_at_ms: Mapped[int] = mapped_column(BigInteger, default=0)


class KnowledgeVectorChunk(Base):
    __tablename__ = 'knowledge_vector_chunks'
    __table_args__ = (UniqueConstraint('index_id', 'revision_id', 'ordinal'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    index_id: Mapped[int] = mapped_column(ForeignKey('knowledge_vector_indexes.id'), index=True)
    revision_id: Mapped[int] = mapped_column(ForeignKey('managed_knowledge_revisions.id'), index=True)
    ordinal: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64))
    embedding_json: Mapped[str] = mapped_column(Text().with_variant(LONGTEXT, 'mysql'))
    embedding_hash: Mapped[str] = mapped_column(String(64))


class KnowledgeRetrievalObservation(Base):
    __tablename__ = 'knowledge_retrieval_observations'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    agent_id: Mapped[int | None] = mapped_column(Integer, index=True,nullable=True)
    agent_revision: Mapped[int | None] = mapped_column(Integer,nullable=True)
    retrieval_kind: Mapped[str] = mapped_column(String(20),default='MANAGED',server_default='MANAGED')
    user_id: Mapped[str] = mapped_column(String(40))
    session_id: Mapped[str] = mapped_column(String(40))
    message_id: Mapped[str] = mapped_column(String(40), index=True)
    status: Mapped[str] = mapped_column(String(20))
    hit_count: Mapped[int] = mapped_column(Integer)
    target_count: Mapped[int] = mapped_column(Integer)
    versions_json: Mapped[str] = mapped_column(Text)
    references_json: Mapped[str] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    started_at_ms: Mapped[int] = mapped_column(BigInteger, index=True)
    finished_at_ms: Mapped[int] = mapped_column(BigInteger)


class ManagedKnowledgeProjection(Base):
    __tablename__ = 'managed_knowledge_projections'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    base_id: Mapped[int] = mapped_column(ForeignKey('managed_knowledge_bases.id'), unique=True, index=True)
    version_id: Mapped[int] = mapped_column(ForeignKey('managed_knowledge_versions.id'))
    projected_document_count: Mapped[int] = mapped_column(Integer)
    skipped_document_count: Mapped[int] = mapped_column(Integer)
    projected_by: Mapped[str] = mapped_column(String(64))
    projected_at_ms: Mapped[int] = mapped_column(BigInteger)
    revision: Mapped[int] = mapped_column(Integer, default=1)


class ManagedKnowledgeProjectionDocument(Base):
    __tablename__ = 'managed_knowledge_projection_documents'
    __table_args__ = (UniqueConstraint('projection_id', 'revision_id', name='uq_knowledge_projection_revision'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    projection_id: Mapped[int] = mapped_column(ForeignKey('managed_knowledge_projections.id'), index=True)
    source_id: Mapped[int] = mapped_column(ForeignKey('managed_knowledge_sources.id'))
    external_id: Mapped[str] = mapped_column(String(512))
    revision_id: Mapped[int] = mapped_column(ForeignKey('managed_knowledge_revisions.id'))
    title: Mapped[str] = mapped_column(String(512))
    content: Mapped[str] = mapped_column(Text().with_variant(LONGTEXT(), 'mysql'))
    content_hash: Mapped[str] = mapped_column(String(64))
    source_name: Mapped[str] = mapped_column(String(128))


class SensitiveWord(Base):
    __tablename__ = 'sensitive_words'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    word: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    category: Mapped[str] = mapped_column(String(32))
    action: Mapped[str] = mapped_column(String(16))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger)


class SensitiveWordHitLog(Base):
    __tablename__ = 'sensitive_word_hit_logs'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    direction: Mapped[str] = mapped_column(String(16))
    action: Mapped[str] = mapped_column(String(16))
    words_json: Mapped[str] = mapped_column(Text)
    words_text: Mapped[str] = mapped_column(String(1024))
    categories_json: Mapped[str] = mapped_column(Text)
    hit_count: Mapped[int] = mapped_column(Integer)
    agent_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    session_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    user_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    snippet: Mapped[str | None] = mapped_column(String(512), nullable=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger, index=True)


class RateLimitRule(Base):
    __tablename__ = 'rate_limit_rules'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    rule_name: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    path_prefix: Mapped[str] = mapped_column(String(256))
    dimension: Mapped[str] = mapped_column(String(16))
    limit_count: Mapped[int] = mapped_column(Integer)
    algorithm: Mapped[str] = mapped_column(String(24))
    window_seconds: Mapped[int] = mapped_column(Integer)
    priority: Mapped[int] = mapped_column(Integer)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger)


class SubjectQuotaLevel(Base):
    """主体配额等级：滚动窗口内的 token 与请求次数上限。"""
    __tablename__ = 'subject_quota_levels'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    level_code: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    level_name: Mapped[str] = mapped_column(String(128))
    subject_type: Mapped[str] = mapped_column(String(32), default='USER')
    window_seconds: Mapped[int] = mapped_column(Integer, default=1800)
    token_limit: Mapped[int] = mapped_column(BigInteger, default=0)
    request_limit: Mapped[int] = mapped_column(Integer, default=0)
    exceed_action: Mapped[str] = mapped_column(String(16), default='BLOCK')
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    remark: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger)


class SubjectQuotaHit(Base):
    """超限命中流水：只在触顶时写入，正常流量不产生数据。"""
    __tablename__ = 'subject_quota_hits'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    subject_type: Mapped[str] = mapped_column(String(32))
    subject_id: Mapped[str] = mapped_column(String(128))
    level_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    limit_kind: Mapped[str] = mapped_column(String(16))
    used: Mapped[int] = mapped_column(BigInteger, default=0)
    limit_value: Mapped[int] = mapped_column(BigInteger, default=0)
    window_seconds: Mapped[int] = mapped_column(Integer, default=0)
    action: Mapped[str] = mapped_column(String(16), default='BLOCK')
    resource: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger, index=True)


class DictType(Base):
    """业务字典类型：统一维护后台下拉与标签选项。"""
    __tablename__ = 'dict_types'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    dict_type: Mapped[str] = mapped_column(String(64), unique=True)
    type_name: Mapped[str] = mapped_column(String(64))
    remark: Mapped[str | None] = mapped_column(String(255), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger)


class DictItem(Base):
    __tablename__ = 'dict_items'
    __table_args__ = (UniqueConstraint('dict_type', 'item_key', name='uq_dict_item_key'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    dict_type: Mapped[str] = mapped_column(String(64), index=True)
    item_key: Mapped[str] = mapped_column(String(128))
    item_label: Mapped[str] = mapped_column(String(128))
    sort: Mapped[int] = mapped_column(Integer, default=0)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    remark: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger)


class SiteMessage(Base):
    """后台站内消息：一条消息一个接收人，供顶栏铃铛查询未读数与标记已读。"""
    __tablename__ = 'site_messages'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(200))
    content: Mapped[str | None] = mapped_column(Text, nullable=True)
    biz_type: Mapped[str] = mapped_column(String(64), default='')
    biz_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    link: Mapped[str | None] = mapped_column(String(512), nullable=True)
    read_flag: Mapped[bool] = mapped_column(Boolean, default=False)
    read_time_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger)


class Skill(Base):
    """Skill 配置：SKILL.md 正文与附属文件，变更时生成不可变版本。"""
    __tablename__ = 'skills'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    skill_name: Mapped[str] = mapped_column(String(64))
    skill_code: Mapped[str] = mapped_column(String(64), unique=True)
    content: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[bool] = mapped_column(Boolean, default=True)
    current_version_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    latest_version_no: Mapped[int] = mapped_column(Integer, default=0)
    storage_targets: Mapped[str] = mapped_column(String(64), default='local')
    created_at_ms: Mapped[int] = mapped_column(BigInteger)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger)


class SkillFile(Base):
    __tablename__ = 'skill_files'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    skill_id: Mapped[int] = mapped_column(ForeignKey('skills.id'), index=True)
    file_path: Mapped[str] = mapped_column(String(512))
    file_size: Mapped[int] = mapped_column(BigInteger, default=0)
    content: Mapped[bytes | None] = mapped_column(LargeBinary().with_variant(LONGBLOB(), 'mysql'), nullable=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)


class SkillVersion(Base):
    __tablename__ = 'skill_versions'
    __table_args__ = (UniqueConstraint('skill_id', 'version_no', name='uq_skill_version_no'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    skill_id: Mapped[int] = mapped_column(ForeignKey('skills.id'), index=True)
    version_no: Mapped[int] = mapped_column(Integer)
    skill_name: Mapped[str] = mapped_column(String(64))
    skill_code: Mapped[str] = mapped_column(String(64))
    content: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(String(255), nullable=True)
    content_hash: Mapped[str] = mapped_column(String(64))
    change_note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)


class SkillVersionFile(Base):
    __tablename__ = 'skill_version_files'
    __table_args__ = (UniqueConstraint('skill_version_id', 'file_path', name='uq_skill_version_file_path'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    skill_version_id: Mapped[int] = mapped_column(ForeignKey('skill_versions.id'), index=True)
    file_path: Mapped[str] = mapped_column(String(512))
    file_size: Mapped[int] = mapped_column(BigInteger, default=0)
    content: Mapped[bytes | None] = mapped_column(LargeBinary().with_variant(LONGBLOB(), 'mysql'), nullable=True)
    content_hash: Mapped[str] = mapped_column(String(64))
    created_at_ms: Mapped[int] = mapped_column(BigInteger)


class AgentSkillBinding(Base):
    __tablename__ = 'agent_skill_bindings'
    agent_id: Mapped[int] = mapped_column(ForeignKey('agent_definitions.id'), primary_key=True)
    skill_id: Mapped[int] = mapped_column(ForeignKey('skills.id'), primary_key=True, index=True)
    skill_version_id: Mapped[int] = mapped_column(ForeignKey('skill_versions.id'), index=True)


class SystemToolCall(Base):
    __tablename__ = 'system_tool_calls'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    system_tool_id: Mapped[int] = mapped_column(Integer, index=True)
    agent_id: Mapped[int] = mapped_column(Integer)
    agent_revision: Mapped[int] = mapped_column(Integer)
    user_id: Mapped[str] = mapped_column(String(40))
    session_id: Mapped[str] = mapped_column(String(40))
    message_id: Mapped[str] = mapped_column(String(40), index=True)
    tool_name: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(20))
    error_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    started_at_ms: Mapped[int] = mapped_column(BigInteger, index=True)
    finished_at_ms: Mapped[int] = mapped_column(BigInteger)


class SystemTool(Base):
    """系统工具目录：工具编码由代码定义，本表维护展示信息与启停状态。"""
    __tablename__ = 'system_tools'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tool_code: Mapped[str] = mapped_column(String(64), unique=True)
    tool_name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    remark: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger)


class LoginCarouselImage(Base):
    """登录页轮播背景图：本地上传，按 sort_order 排序展示启用项。"""
    __tablename__ = 'login_carousel_images'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    image_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    image_url: Mapped[str] = mapped_column(String(255))
    sort_order: Mapped[int] = mapped_column(Integer, default=0, index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)
    updated_at_ms: Mapped[int] = mapped_column(BigInteger)


class PromptVersionRecord(Base):
    __tablename__ = 'prompt_version_records'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    fingerprint: Mapped[str] = mapped_column(String(16), unique=True, index=True)
    content: Mapped[str] = mapped_column(Text().with_variant(LONGTEXT(), 'mysql'))
    length: Mapped[int] = mapped_column(Integer)
    captured_at_ms: Mapped[int] = mapped_column(BigInteger)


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
