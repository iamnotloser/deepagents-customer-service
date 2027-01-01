"""Login carousel images.

Revision ID: a9c4e7b1d523
Revises: f3b8d2c6a941
"""
from alembic import op
import sqlalchemy as sa

revision = 'a9c4e7b1d523'
down_revision = 'f3b8d2c6a941'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('login_carousel_images',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('image_name', sa.String(255), nullable=True),
        sa.Column('image_url', sa.String(255), nullable=False),
        sa.Column('sort_order', sa.Integer(), nullable=False),
        sa.Column('enabled', sa.Boolean(), nullable=False),
        sa.Column('created_at_ms', sa.BigInteger(), nullable=False),
        sa.Column('updated_at_ms', sa.BigInteger(), nullable=False))
    op.create_index('ix_login_carousel_images_sort_order', 'login_carousel_images', ['sort_order'])


def downgrade():
    op.drop_table('login_carousel_images')
