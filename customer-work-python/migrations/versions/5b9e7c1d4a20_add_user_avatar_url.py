"""add user avatar url

Revision ID: 5b9e7c1d4a20
Revises: 7e14b8c2f6a1
Create Date: 2026-12-30

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '5b9e7c1d4a20'
down_revision: Union[str, Sequence[str], None] = '7e14b8c2f6a1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('users', sa.Column('avatar_url', sa.String(length=255), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('users', 'avatar_url')
