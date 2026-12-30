"""add refund form progress and approval requests

Revision ID: 9a3f4c7b2e11
Revises: 5b9e7c1d4a20
Create Date: 2026-12-30

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '9a3f4c7b2e11'
down_revision: Union[str, Sequence[str], None] = '5b9e7c1d4a20'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'slot_filling_progress',
        sa.Column('progress_key', sa.String(length=191), nullable=False),
        sa.Column('session_id', sa.String(length=128), nullable=False),
        sa.Column('form_name', sa.String(length=32), nullable=False),
        sa.Column('asking', sa.String(length=64), nullable=True),
        sa.Column('collected_json', sa.Text(), nullable=False),
        sa.Column('updated_at_ms', sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint('progress_key'),
    )
    op.create_index(op.f('ix_slot_filling_progress_session_id'), 'slot_filling_progress', ['session_id'], unique=False)

    op.create_table(
        'approval_requests',
        sa.Column('id', sa.String(length=40), nullable=False),
        sa.Column('type', sa.String(length=20), nullable=False),
        sa.Column('session_id', sa.String(length=128), nullable=False),
        sa.Column('order_id', sa.String(length=64), nullable=True),
        sa.Column('amount', sa.String(length=30), nullable=True),
        sa.Column('reason', sa.Text(), nullable=True),
        sa.Column('created_at_ms', sa.BigInteger(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('operator', sa.String(length=80), nullable=True),
        sa.Column('decision_note', sa.Text(), nullable=True),
        sa.Column('decided_at_ms', sa.BigInteger(), nullable=False),
        sa.Column('execution_status', sa.String(length=20), nullable=False),
        sa.Column('execution_failure_reason', sa.Text(), nullable=True),
        sa.Column('execution_attempts', sa.Integer(), nullable=False),
        sa.Column('refund_no', sa.String(length=64), nullable=True),
        sa.Column('executed_by', sa.String(length=80), nullable=True),
        sa.Column('executed_at_ms', sa.BigInteger(), nullable=False),
        sa.Column('write_back_status', sa.String(length=16), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_approval_requests_type'), 'approval_requests', ['type'], unique=False)
    op.create_index(op.f('ix_approval_requests_session_id'), 'approval_requests', ['session_id'], unique=False)
    op.create_index(op.f('ix_approval_requests_order_id'), 'approval_requests', ['order_id'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f('ix_approval_requests_order_id'), table_name='approval_requests')
    op.drop_index(op.f('ix_approval_requests_session_id'), table_name='approval_requests')
    op.drop_index(op.f('ix_approval_requests_type'), table_name='approval_requests')
    op.drop_table('approval_requests')
    op.drop_index(op.f('ix_slot_filling_progress_session_id'), table_name='slot_filling_progress')
    op.drop_table('slot_filling_progress')
