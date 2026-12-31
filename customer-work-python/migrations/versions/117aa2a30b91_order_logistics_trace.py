"""Add optional recorded order logistics trace.

Revision ID: 117aa2a30b91
Revises: c07f1a9d2b64
"""
from alembic import op
import sqlalchemy as sa

revision = '117aa2a30b91'
down_revision = 'c07f1a9d2b64'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('demo_orders', sa.Column('logistics_trace', sa.Text(), nullable=True))


def downgrade():
    op.drop_column('demo_orders', 'logistics_trace')
