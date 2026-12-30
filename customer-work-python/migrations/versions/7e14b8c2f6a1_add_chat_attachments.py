"""add chat attachments

Revision ID: 7e14b8c2f6a1
Revises: d2b7f3a91c4e
Create Date: 2026-12-30

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '7e14b8c2f6a1'
down_revision: Union[str, Sequence[str], None] = 'd2b7f3a91c4e'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'chat_attachments',
        sa.Column('id', sa.String(length=40), nullable=False),
        sa.Column('session_id', sa.String(length=40), nullable=False),
        sa.Column('message_id', sa.String(length=40), nullable=True),
        sa.Column('uploader_id', sa.String(length=40), nullable=False),
        sa.Column('channel', sa.String(length=20), nullable=False),
        sa.Column('file_name', sa.String(length=255), nullable=False),
        sa.Column('extension', sa.String(length=20), nullable=False),
        sa.Column('mime_type', sa.String(length=120), nullable=False),
        sa.Column('file_size', sa.BigInteger(), nullable=False),
        sa.Column('storage_path', sa.String(length=255), nullable=False),
        sa.Column('parse_status', sa.String(length=16), nullable=False),
        sa.Column('parsed_text', sa.Text(), nullable=True),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('created_at_ms', sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(['uploader_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_chat_attachments_session_id'), 'chat_attachments', ['session_id'], unique=False)
    op.create_index(op.f('ix_chat_attachments_uploader_id'), 'chat_attachments', ['uploader_id'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f('ix_chat_attachments_uploader_id'), table_name='chat_attachments')
    op.drop_index(op.f('ix_chat_attachments_session_id'), table_name='chat_attachments')
    op.drop_table('chat_attachments')