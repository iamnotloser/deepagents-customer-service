"""Business dictionary types and items.

Revision ID: c8e4f1a7d932
Revises: a7d3e9b5c241
"""
from alembic import op
import sqlalchemy as sa

revision = 'c8e4f1a7d932'
down_revision = 'a7d3e9b5c241'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('dict_types',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('dict_type', sa.String(64), nullable=False, unique=True),
        sa.Column('type_name', sa.String(64), nullable=False),
        sa.Column('remark', sa.String(255), nullable=True),
        sa.Column('enabled', sa.Boolean(), nullable=False),
        sa.Column('created_at_ms', sa.BigInteger(), nullable=False),
        sa.Column('updated_at_ms', sa.BigInteger(), nullable=False))
    op.create_table('dict_items',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('dict_type', sa.String(64), nullable=False),
        sa.Column('item_key', sa.String(128), nullable=False),
        sa.Column('item_label', sa.String(128), nullable=False),
        sa.Column('sort', sa.Integer(), nullable=False),
        sa.Column('enabled', sa.Boolean(), nullable=False),
        sa.Column('remark', sa.String(255), nullable=True),
        sa.Column('created_at_ms', sa.BigInteger(), nullable=False),
        sa.Column('updated_at_ms', sa.BigInteger(), nullable=False),
        sa.UniqueConstraint('dict_type', 'item_key', name='uq_dict_item_key'))
    op.create_index('ix_dict_items_dict_type', 'dict_items', ['dict_type'])


def downgrade():
    op.drop_table('dict_items')
    op.drop_table('dict_types')
