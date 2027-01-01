"""Add owner-bound local demonstration membership records.

Revision ID: 3d73104f2cbe
Revises: 3318b19e73af
"""
from alembic import op
import sqlalchemy as sa

revision = '3d73104f2cbe'
down_revision = '3318b19e73af'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('demo_members',
        sa.Column('user_id', sa.String(40), sa.ForeignKey('users.id'), primary_key=True),
        sa.Column('level', sa.String(80), nullable=False),
        sa.Column('points', sa.Integer(), nullable=False),
        sa.Column('points_expiring', sa.Integer(), nullable=False),
        sa.Column('benefits', sa.Text(), nullable=False),
        sa.Column('next_level', sa.String(80), nullable=True),
        sa.Column('upgrade_gap', sa.Numeric(12, 2), nullable=True))


def downgrade():
    op.drop_table('demo_members')
