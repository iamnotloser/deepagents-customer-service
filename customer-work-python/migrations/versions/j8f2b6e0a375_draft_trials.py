"""Owner-scoped durable draft trial receipts, independent of production messages."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.mysql import LONGTEXT

revision='j8f2b6e0a375'
down_revision='i7e1a5d9f264'
branch_labels=None
depends_on=None


def upgrade():
    op.create_table('agent_draft_trials',
        sa.Column('owner_id',sa.String(40),sa.ForeignKey('admin_accounts.id'),primary_key=True),
        sa.Column('draft_id',sa.String(36),sa.ForeignKey('agent_drafts.id'),primary_key=True),
        sa.Column('id',sa.String(36),primary_key=True),sa.Column('draft_version',sa.Integer(),nullable=False),
        sa.Column('input',sa.String(4000),nullable=False),sa.Column('request_fingerprint',sa.String(64),nullable=False),
        sa.Column('configuration_fingerprint',sa.String(64),nullable=False),
        sa.Column('snapshot_json',sa.Text().with_variant(LONGTEXT(),'mysql'),nullable=False),
        sa.Column('phase',sa.String(20),nullable=False),sa.Column('error_code',sa.String(40),nullable=True),
        sa.Column('accepted_at_ms',sa.BigInteger(),nullable=False),sa.Column('deadline_at_ms',sa.BigInteger(),nullable=False),
        sa.Column('finished_at_ms',sa.BigInteger(),nullable=True),
        sa.Column('result_json',sa.Text().with_variant(LONGTEXT(),'mysql'),nullable=True))


def downgrade():
    if op.get_bind().execute(sa.text('SELECT COUNT(*) FROM agent_draft_trials')).scalar():
        raise RuntimeError('Archive draft trial receipts before downgrading')
    op.drop_table('agent_draft_trials')
