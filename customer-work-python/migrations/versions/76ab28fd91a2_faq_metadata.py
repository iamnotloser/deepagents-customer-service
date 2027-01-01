"""Add optional FAQ keywords and source without changing existing entries.

Revision ID: 76ab28fd91a2
Revises: 3d73104f2cbe
"""
from alembic import op
import sqlalchemy as sa

revision = '76ab28fd91a2'
down_revision = '3d73104f2cbe'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('knowledge_faq', sa.Column('keywords', sa.String(255), nullable=True))
    op.add_column('knowledge_faq', sa.Column('source', sa.String(255), nullable=True))


def downgrade():
    op.drop_column('knowledge_faq', 'source')
    op.drop_column('knowledge_faq', 'keywords')
