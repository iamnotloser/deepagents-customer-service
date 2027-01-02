"""Freeze FAQ versions and correlate actual turn, tool and reply evidence."""
import hashlib
import json
from alembic import op
import sqlalchemy as sa

revision='i7e1a5d9f264'
down_revision='h6d0f4c8e153'
branch_labels=None
depends_on=None


def upgrade():
    op.add_column('messages',sa.Column('reply_to_message_id',sa.String(40),nullable=True))
    op.create_index('ix_messages_reply_to_message_id','messages',['reply_to_message_id'],unique=True)
    op.create_table('faq_revisions',sa.Column('id',sa.Integer(),primary_key=True,autoincrement=True),
        sa.Column('faq_id',sa.Integer(),sa.ForeignKey('knowledge_faq.id'),nullable=False),sa.Column('revision',sa.Integer(),nullable=False),
        sa.Column('question',sa.String(300),nullable=False),sa.Column('answer',sa.Text(),nullable=False),
        sa.Column('source',sa.String(255),nullable=True),sa.Column('content_hash',sa.String(64),nullable=False),sa.UniqueConstraint('faq_id','revision'))
    op.create_index('ix_faq_revisions_faq_id','faq_revisions',['faq_id'])
    connection=op.get_bind()
    revision_table=sa.table('faq_revisions',*[sa.column(name) for name in ('faq_id','revision','question','answer','source','content_hash')])
    for row in connection.execute(sa.text('SELECT id,revision,question,answer,source FROM knowledge_faq')).mappings():
        content=json.dumps([row['question'],row['answer'],row['source']],ensure_ascii=True,separators=(',',':'))
        connection.execute(revision_table.insert().values(faq_id=row['id'],revision=row['revision'],question=row['question'],
            answer=row['answer'],source=row['source'],content_hash=hashlib.sha256(content.encode()).hexdigest()))
    with op.batch_alter_table('knowledge_retrieval_observations') as batch:
        batch.alter_column('agent_id',existing_type=sa.Integer(),nullable=True)
        batch.alter_column('agent_revision',existing_type=sa.Integer(),nullable=True)
        batch.add_column(sa.Column('retrieval_kind',sa.String(20),nullable=False,server_default='MANAGED'))
    op.create_table('agent_turn_observations',sa.Column('message_id',sa.String(40),primary_key=True),
        sa.Column('session_id',sa.String(40),nullable=False),sa.Column('user_id',sa.String(40),nullable=False),
        sa.Column('agent_id',sa.Integer(),nullable=True),sa.Column('agent_revision',sa.Integer(),nullable=True),
        sa.Column('model_name',sa.String(128),nullable=False),sa.Column('prompt_fingerprint',sa.String(16),nullable=True),
        sa.Column('status',sa.String(20),nullable=False),sa.Column('tool_capture_status',sa.String(20),nullable=False),
        sa.Column('knowledge_capture_status',sa.String(20),nullable=False),sa.Column('started_at_ms',sa.BigInteger(),nullable=False),
        sa.Column('finished_at_ms',sa.BigInteger(),nullable=True))
    op.create_index('ix_agent_turn_observations_session_id','agent_turn_observations',['session_id'])
    op.create_table('tool_execution_observations',sa.Column('id',sa.String(40),primary_key=True),
        sa.Column('message_id',sa.String(40),sa.ForeignKey('agent_turn_observations.message_id'),nullable=False),
        sa.Column('tool_name',sa.String(128),nullable=False),sa.Column('tool_kind',sa.String(20),nullable=False),
        sa.Column('status',sa.String(20),nullable=False),sa.Column('started_at_ms',sa.BigInteger(),nullable=False),
        sa.Column('finished_at_ms',sa.BigInteger(),nullable=True))
    op.create_index('ix_tool_execution_observations_message_id','tool_execution_observations',['message_id'])


def downgrade():
    # Earlier schema cannot represent environment-mode retrieval observations.
    if op.get_bind().execute(sa.text('SELECT COUNT(*) FROM knowledge_retrieval_observations WHERE agent_id IS NULL OR agent_revision IS NULL')).scalar():
        raise RuntimeError('Archive environment retrieval observations before downgrading')
    if op.get_bind().execute(sa.text("SELECT COUNT(*) FROM messages WHERE answer_evidence_json LIKE '%faqVersionId%'" )).scalar():
        raise RuntimeError('Archive FAQ answer evidence before downgrading')
    op.drop_table('tool_execution_observations')
    op.drop_table('agent_turn_observations')
    with op.batch_alter_table('knowledge_retrieval_observations') as batch:
        batch.drop_column('retrieval_kind')
        batch.alter_column('agent_id',existing_type=sa.Integer(),nullable=False)
        batch.alter_column('agent_revision',existing_type=sa.Integer(),nullable=False)
    op.drop_table('faq_revisions')
    op.drop_index('ix_messages_reply_to_message_id','messages')
    with op.batch_alter_table('messages') as batch:
        batch.drop_column('reply_to_message_id')
