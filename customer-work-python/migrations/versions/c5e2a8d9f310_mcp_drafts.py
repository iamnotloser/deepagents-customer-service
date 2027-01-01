"""MCP read-only bindings and personal draft publication."""
from alembic import op
import sqlalchemy as sa

revision = 'c5e2a8d9f310'
down_revision = 'b4d9e1a7c260'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('agent_definitions', sa.Column('mcp_bindings_json', sa.Text(), nullable=True))
    op.execute("UPDATE agent_definitions SET mcp_bindings_json='[]'")
    with op.batch_alter_table('agent_definitions') as batch:
        batch.alter_column('mcp_bindings_json', existing_type=sa.Text(), nullable=False)
    op.create_table('mcp_endpoints',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('mcp_name', sa.String(120), nullable=False, unique=True),
        sa.Column('url', sa.String(512), nullable=False),
        sa.Column('description', sa.String(1000), nullable=False),
        sa.Column('secret_ciphertext', sa.Text(), nullable=True),
        sa.Column('enabled', sa.Boolean(), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('catalog_json', sa.Text(), nullable=False),
        sa.Column('approved_tools_json', sa.Text(), nullable=False),
        sa.Column('contract_hash', sa.String(64), nullable=True),
        sa.Column('tested_at_ms', sa.BigInteger(), nullable=True),
        sa.Column('created_at_ms', sa.BigInteger(), nullable=False),
        sa.Column('updated_at_ms', sa.BigInteger(), nullable=False))
    op.create_table('agent_drafts',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('owner_id', sa.String(40), sa.ForeignKey('admin_accounts.id'), nullable=False),
        sa.Column('agent_id', sa.Integer(), nullable=True),
        sa.Column('base_revision', sa.Integer(), nullable=True),
        sa.Column('title', sa.String(120), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('configuration_json', sa.Text(), nullable=False),
        sa.Column('updated_at_ms', sa.BigInteger(), nullable=False),
        sa.Column('published_at_ms', sa.BigInteger(), nullable=True),
        sa.Column('deleted_at_ms', sa.BigInteger(), nullable=True))
    op.create_index('ix_agent_drafts_owner_id', 'agent_drafts', ['owner_id'])
    op.create_table('agent_publications',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('draft_id', sa.String(36), nullable=False),
        sa.Column('draft_version', sa.Integer(), nullable=False),
        sa.Column('actor_id', sa.String(40), nullable=False),
        sa.Column('agent_id', sa.Integer(), nullable=False),
        sa.Column('agent_revision', sa.Integer(), nullable=False),
        sa.Column('snapshot_json', sa.Text(), nullable=False),
        sa.Column('created_at_ms', sa.BigInteger(), nullable=False),
        sa.UniqueConstraint('draft_id', 'draft_version', name='uq_agent_draft_publication'))
    op.create_index('ix_agent_publications_agent_id', 'agent_publications', ['agent_id'])
    op.create_table('mcp_tool_calls',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('mcp_id', sa.Integer(), nullable=False),
        sa.Column('mcp_revision', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.String(40), nullable=False),
        sa.Column('session_id', sa.String(40), nullable=False),
        sa.Column('tool_name', sa.String(64), nullable=False),
        sa.Column('status', sa.String(16), nullable=False),
        sa.Column('error_code', sa.String(32), nullable=True),
        sa.Column('started_at_ms', sa.BigInteger(), nullable=False),
        sa.Column('finished_at_ms', sa.BigInteger(), nullable=False))
    op.create_index('ix_mcp_tool_calls_mcp_id', 'mcp_tool_calls', ['mcp_id'])


def downgrade():
    op.drop_table('mcp_tool_calls')
    op.drop_table('agent_publications')
    op.drop_table('agent_drafts')
    op.drop_table('mcp_endpoints')
    with op.batch_alter_table('agent_definitions') as batch:
        batch.drop_column('mcp_bindings_json')
