"""Admin site messages for unread badge and message center.

Revision ID: a7d3e9b5c241
Revises: f4c8a2d6e731
"""
from alembic import op
import sqlalchemy as sa

revision = 'a7d3e9b5c241'
down_revision = 'f4c8a2d6e731'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('site_messages',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('user_id', sa.String(64), nullable=False),
        sa.Column('title', sa.String(200), nullable=False),
        sa.Column('content', sa.Text(), nullable=True),
        sa.Column('biz_type', sa.String(64), nullable=False),
        sa.Column('biz_id', sa.String(64), nullable=True),
        sa.Column('link', sa.String(512), nullable=True),
        sa.Column('read_flag', sa.Boolean(), nullable=False),
        sa.Column('read_time_ms', sa.BigInteger(), nullable=True),
        sa.Column('created_at_ms', sa.BigInteger(), nullable=False),
        sa.Column('updated_at_ms', sa.BigInteger(), nullable=False))
    op.create_index('ix_site_messages_user_id', 'site_messages', ['user_id'])


def downgrade():
    op.drop_table('site_messages')
