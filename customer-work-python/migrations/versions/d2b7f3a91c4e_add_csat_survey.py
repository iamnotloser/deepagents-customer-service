"""add csat survey

Revision ID: d2b7f3a91c4e
Revises: b1225e15a2d0
Create Date: 2026-12-30

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd2b7f3a91c4e'
down_revision: Union[str, Sequence[str], None] = 'b1225e15a2d0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('csat_survey',
    sa.Column('session_id', sa.String(length=40), nullable=False),
    sa.Column('scope_id', sa.String(length=40), nullable=False),
    sa.Column('score', sa.Integer(), nullable=True),
    sa.Column('comment', sa.Text(), nullable=True),
    sa.Column('invited_at_ms', sa.BigInteger(), nullable=False),
    sa.Column('submitted_at_ms', sa.BigInteger(), nullable=False),
    sa.PrimaryKeyConstraint('session_id')
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('csat_survey')
