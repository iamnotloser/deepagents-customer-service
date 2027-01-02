"""Persist internal source references atomically with each assistant message."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision='h6d0f4c8e153'
down_revision='g5c9e3b7d042'
branch_labels=None
depends_on=None


def upgrade():
    op.add_column('messages',sa.Column('answer_evidence_json',sa.Text().with_variant(mysql.LONGTEXT(),'mysql'),nullable=True))


def downgrade():
    with op.batch_alter_table('messages') as batch:
        batch.drop_column('answer_evidence_json')
