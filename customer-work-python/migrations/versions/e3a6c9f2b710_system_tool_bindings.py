"""Bind code-defined system tools and retain metadata-only execution audit."""
from alembic import op
import sqlalchemy as sa

revision='e3a6c9f2b710'
down_revision='d9f5b2c8a640'
branch_labels=None
depends_on=None


def upgrade():
    op.add_column('agent_definitions',sa.Column('system_tool_bindings_json',sa.Text(),nullable=True))
    op.execute("UPDATE agent_definitions SET system_tool_bindings_json='[]'")
    with op.batch_alter_table('agent_definitions') as batch:
        batch.alter_column('system_tool_bindings_json',existing_type=sa.Text(),nullable=False)
    op.create_table('system_tool_calls',
        sa.Column('id',sa.String(36),primary_key=True),
        sa.Column('system_tool_id',sa.Integer(),nullable=False),
        sa.Column('agent_id',sa.Integer(),nullable=False),sa.Column('agent_revision',sa.Integer(),nullable=False),
        sa.Column('user_id',sa.String(40),nullable=False),sa.Column('session_id',sa.String(40),nullable=False),
        sa.Column('message_id',sa.String(40),nullable=False),
        sa.Column('tool_name',sa.String(80),nullable=False),sa.Column('status',sa.String(20),nullable=False),
        sa.Column('error_code',sa.String(40),nullable=True),
        sa.Column('started_at_ms',sa.BigInteger(),nullable=False),sa.Column('finished_at_ms',sa.BigInteger(),nullable=False))
    op.create_index('ix_system_tool_calls_system_tool_id','system_tool_calls',['system_tool_id'])
    op.create_index('ix_system_tool_calls_started_at_ms','system_tool_calls',['started_at_ms'])
    op.create_index('ix_system_tool_calls_message_id','system_tool_calls',['message_id'])


def downgrade():
    op.drop_table('system_tool_calls')
    with op.batch_alter_table('agent_definitions') as batch:
        batch.drop_column('system_tool_bindings_json')
