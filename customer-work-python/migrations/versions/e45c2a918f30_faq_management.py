"""Add audited FAQ lifecycle and safe concurrent edits.

Revision ID: e45c2a918f30
Revises: 76ab28fd91a2
"""
from alembic import op
import sqlalchemy as sa

revision = 'e45c2a918f30'
down_revision = '76ab28fd91a2'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('knowledge_faq', sa.Column('enabled', sa.Boolean(), nullable=False, server_default='1'))
    op.add_column('knowledge_faq', sa.Column('revision', sa.Integer(), nullable=False, server_default='1'))
    op.add_column('knowledge_faq', sa.Column('updated_at_ms', sa.BigInteger(), nullable=False, server_default='0'))
    op.add_column('knowledge_faq', sa.Column('deleted_at_ms', sa.BigInteger(), nullable=True))
    op.add_column('knowledge_faq', sa.Column('creation_key', sa.String(36), nullable=True))
    op.add_column('knowledge_faq', sa.Column('creation_hash', sa.String(64), nullable=True))
    op.create_index('ix_knowledge_faq_creation_key', 'knowledge_faq', ['creation_key'], unique=True)
    op.create_table('faq_change_events',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('faq_id', sa.Integer(), sa.ForeignKey('knowledge_faq.id'), nullable=False),
        sa.Column('actor_id', sa.String(40), nullable=False),
        sa.Column('action', sa.String(20), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('created_at_ms', sa.BigInteger(), nullable=False))
    op.create_index('ix_faq_change_events_faq_id', 'faq_change_events', ['faq_id'])


def downgrade():
    op.drop_table('faq_change_events')
    op.drop_index('ix_knowledge_faq_creation_key', table_name='knowledge_faq')
    for name in ('creation_hash', 'creation_key', 'deleted_at_ms', 'updated_at_ms', 'revision', 'enabled'):
        op.drop_column('knowledge_faq', name)
