"""Add demonstration order address and audited operator actions.

Revision ID: e1a047c2f56b
Revises: 7b64d2e901ab
"""
from alembic import op
import sqlalchemy as sa

revision = 'e1a047c2f56b'
down_revision = '7b64d2e901ab'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('demo_orders', sa.Column('receiver_addr', sa.String(500), nullable=True))
    op.create_table('order_action_audit',
        sa.Column('id', sa.Integer, primary_key=True, autoincrement=True),
        sa.Column('order_id', sa.String(40), sa.ForeignKey('demo_orders.id'), nullable=False),
        sa.Column('admin_id', sa.String(40), sa.ForeignKey('admin_accounts.id'), nullable=False),
        sa.Column('action', sa.String(32), nullable=False),
        sa.Column('note', sa.String(500), nullable=True),
        sa.Column('created_at_ms', sa.BigInteger, nullable=False))
    op.create_index('ix_order_action_audit_order_id', 'order_action_audit', ['order_id'])


def downgrade():
    op.drop_table('order_action_audit')
    op.drop_column('demo_orders', 'receiver_addr')
