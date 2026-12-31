"""One approval per linked after-sales request; nullable standalone approvals remain allowed.

Revision ID: df29c81a630b
Revises: c82d9a3b140e
"""
from alembic import op

revision = 'df29c81a630b'
down_revision = 'c82d9a3b140e'
branch_labels = None
depends_on = None


def upgrade():
    # Duplicate non-null refund numbers must be reconciled before upgrading.
    op.create_index('ix_approval_requests_refund_no', 'approval_requests', ['refund_no'], unique=True)


def downgrade():
    op.drop_index('ix_approval_requests_refund_no', table_name='approval_requests')
