"""Store semantically matched answers with hit counters; disabled unless configured.

Revision ID: c07f1a9d2b64
Revises: 9f2d610b84ac
"""
from alembic import op
import sqlalchemy as sa

revision = 'c07f1a9d2b64'
down_revision = '9f2d610b84ac'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('semantic_cache_entries',
        sa.Column('id', sa.Integer, primary_key=True, autoincrement=True),
        sa.Column('scope_id', sa.String(40), nullable=False),
        sa.Column('intent', sa.String(32), nullable=False),
        sa.Column('question', sa.String(500), nullable=False),
        sa.Column('answer', sa.Text, nullable=False),
        sa.Column('embedding', sa.Text, nullable=False),
        sa.Column('model_name', sa.String(128), nullable=False),
        sa.Column('hit_count', sa.Integer, nullable=False),
        sa.Column('created_at_ms', sa.BigInteger, nullable=False),
        sa.Column('last_hit_at_ms', sa.BigInteger, nullable=False),
        sa.Column('expires_at_ms', sa.BigInteger, nullable=False))
    op.create_index('ix_semantic_cache_entries_scope_id', 'semantic_cache_entries', ['scope_id'])
    op.create_index('ix_semantic_cache_entries_question', 'semantic_cache_entries', ['question'])
    op.create_index('ix_semantic_cache_entries_expires_at_ms', 'semantic_cache_entries', ['expires_at_ms'])


def downgrade():
    op.drop_table('semantic_cache_entries')
