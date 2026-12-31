"""Add separate operator accounts without seeding a default password.

Revision ID: a47c90e3b128
Revises: 9a3f4c7b2e11
"""
from alembic import op
import sqlalchemy as sa

revision = 'a47c90e3b128'
down_revision = '9a3f4c7b2e11'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'admin_accounts',
        sa.Column('id', sa.String(40), primary_key=True),
        sa.Column('username', sa.String(80), nullable=False),
        sa.Column('password_hash', sa.String(256), nullable=False),
        sa.Column('nickname', sa.String(80), nullable=False),
        sa.Column('role', sa.String(32), nullable=False),
        sa.Column('enabled', sa.Boolean(), nullable=False),
        sa.Column('session_epoch', sa.Integer(), nullable=False),
    )
    op.create_index('ix_admin_accounts_username', 'admin_accounts', ['username'], unique=True)


def downgrade():
    op.drop_index('ix_admin_accounts_username', table_name='admin_accounts')
    op.drop_table('admin_accounts')
