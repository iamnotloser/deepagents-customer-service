"""Add a local demonstration product catalog.

Revision ID: 3318b19e73af
Revises: ced72e910f31
"""
from alembic import op
import sqlalchemy as sa

revision = '3318b19e73af'
down_revision = 'ced72e910f31'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('demo_products',
        sa.Column('id', sa.String(40), primary_key=True),
        sa.Column('name', sa.String(200), nullable=False),
        sa.Column('category', sa.String(100), nullable=False),
        sa.Column('price', sa.Numeric(12, 2), nullable=False),
        sa.Column('stock', sa.Integer(), nullable=False),
        sa.Column('description', sa.Text(), nullable=False),
        sa.Column('promotion', sa.Text(), nullable=True),
        sa.Column('status', sa.String(20), nullable=False))
    op.create_index('ix_demo_products_status', 'demo_products', ['status'])


def downgrade():
    op.drop_table('demo_products')
