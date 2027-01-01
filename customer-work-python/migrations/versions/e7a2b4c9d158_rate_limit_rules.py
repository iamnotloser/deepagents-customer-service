"""Local rate limit rules.

Revision ID: e7a2b4c9d158
Revises: d6f1a3b8c947
"""
from alembic import op
import sqlalchemy as sa

revision = 'e7a2b4c9d158'
down_revision = 'd6f1a3b8c947'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('rate_limit_rules',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('rule_name', sa.String(128), nullable=False),
        sa.Column('path_prefix', sa.String(256), nullable=False),
        sa.Column('dimension', sa.String(16), nullable=False),
        sa.Column('limit_count', sa.Integer(), nullable=False),
        sa.Column('algorithm', sa.String(24), nullable=False),
        sa.Column('window_seconds', sa.Integer(), nullable=False),
        sa.Column('priority', sa.Integer(), nullable=False),
        sa.Column('enabled', sa.Boolean(), nullable=False),
        sa.Column('created_at_ms', sa.BigInteger(), nullable=False),
        sa.Column('updated_at_ms', sa.BigInteger(), nullable=False))
    op.create_index('ix_rate_limit_rules_rule_name', 'rate_limit_rules', ['rule_name'], unique=True)


def downgrade():
    op.drop_table('rate_limit_rules')
