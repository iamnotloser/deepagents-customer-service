"""Versioned evaluation dataset governance; existing business data unchanged."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.mysql import LONGTEXT

revision='k9a3c7f1b486'
down_revision='j8f2b6e0a375'
branch_labels=None
depends_on=None


def upgrade():
    op.create_table('eval_case_overrides',sa.Column('sequence',sa.Integer(),primary_key=True,autoincrement=True),
        sa.Column('eval_type',sa.String(10),nullable=False),sa.Column('case_key',sa.String(64),nullable=False),
        sa.Column('case_id',sa.String(64),nullable=False),sa.Column('input',sa.String(1024),nullable=False),
        sa.Column('expected',sa.String(1024),nullable=True),sa.Column('category',sa.String(64),nullable=True),
        sa.Column('source',sa.String(10),nullable=False),sa.Column('enabled',sa.Boolean(),nullable=False),
        sa.Column('origin_ref',sa.String(64),nullable=True),sa.Column('revision',sa.Integer(),nullable=False),
        sa.Column('created_at_ms',sa.BigInteger(),nullable=False),sa.UniqueConstraint('eval_type','case_key'))
    op.create_index('ix_eval_case_overrides_eval_type','eval_case_overrides',['eval_type'])
    op.create_table('eval_dataset_snapshots',sa.Column('id',sa.String(36),primary_key=True),
        sa.Column('eval_type',sa.String(10),nullable=False),sa.Column('content_hash',sa.String(64),nullable=False),
        sa.Column('case_count',sa.Integer(),nullable=False),sa.Column('cases_json',sa.Text().with_variant(LONGTEXT(),'mysql'),nullable=False),
        sa.Column('created_at_ms',sa.BigInteger(),nullable=False),sa.UniqueConstraint('eval_type','content_hash'))
    op.create_table('eval_dataset_releases',sa.Column('id',sa.String(36),primary_key=True),
        sa.Column('eval_type',sa.String(10),nullable=False),sa.Column('version_name',sa.String(128),nullable=False),
        sa.Column('name_key',sa.String(64),nullable=False),sa.Column('snapshot_id',sa.String(36),sa.ForeignKey('eval_dataset_snapshots.id'),nullable=False),
        sa.Column('status',sa.String(10),nullable=False),sa.Column('created_by',sa.String(40),sa.ForeignKey('admin_accounts.id'),nullable=False),
        sa.Column('reviewed_by',sa.String(40),sa.ForeignKey('admin_accounts.id'),nullable=True),sa.Column('review_comment',sa.String(500),nullable=True),
        sa.Column('created_at_ms',sa.BigInteger(),nullable=False),sa.Column('reviewed_at_ms',sa.BigInteger(),nullable=True),
        sa.UniqueConstraint('eval_type','name_key'))
    op.create_index('ix_eval_dataset_releases_eval_type','eval_dataset_releases',['eval_type'])
    op.create_table('eval_dataset_events',sa.Column('id',sa.Integer(),primary_key=True,autoincrement=True),
        sa.Column('actor_id',sa.String(40),sa.ForeignKey('admin_accounts.id'),nullable=False),sa.Column('eval_type',sa.String(10),nullable=False),
        sa.Column('action',sa.String(30),nullable=False),sa.Column('resource_id',sa.String(64),nullable=False),
        sa.Column('revision',sa.Integer(),nullable=True),sa.Column('created_at_ms',sa.BigInteger(),nullable=False))


def downgrade():
    connection=op.get_bind()
    for table in ('eval_case_overrides','eval_dataset_releases','eval_dataset_snapshots','eval_dataset_events'):
        if connection.execute(sa.text('SELECT COUNT(*) FROM '+table)).scalar():
            raise RuntimeError('Archive evaluation dataset governance records before downgrading')
    for table in ('eval_dataset_events','eval_dataset_releases','eval_dataset_snapshots','eval_case_overrides'):
        op.drop_table(table)
