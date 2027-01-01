"""Managed model deployments, agents, selection and credential-free audit events."""
from alembic import op
import sqlalchemy as sa

revision = 'b4d9e1a7c260'
down_revision = 'a9c4e7b1d523'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('model_deployments',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('deployment_code', sa.String(80), nullable=False, unique=True),
        sa.Column('model_name', sa.String(120), nullable=False),
        sa.Column('model_key', sa.String(128), nullable=False),
        sa.Column('base_url', sa.String(512), nullable=False),
        sa.Column('credential_source', sa.String(16), nullable=False),
        sa.Column('credential_ciphertext', sa.Text(), nullable=True),
        sa.Column('enabled', sa.Boolean(), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('test_status', sa.String(16), nullable=True),
        sa.Column('test_time_ms', sa.BigInteger(), nullable=True),
        sa.Column('latency_ms', sa.Integer(), nullable=True),
        sa.Column('created_at_ms', sa.BigInteger(), nullable=False),
        sa.Column('updated_at_ms', sa.BigInteger(), nullable=False))
    op.create_table('agent_definitions',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('agent_code', sa.String(80), nullable=False, unique=True),
        sa.Column('agent_name', sa.String(120), nullable=False),
        sa.Column('model_id', sa.Integer(), sa.ForeignKey('model_deployments.id'), nullable=False),
        sa.Column('system_prompt', sa.Text(), nullable=False),
        sa.Column('temperature', sa.Float(53), nullable=True),
        sa.Column('top_p', sa.Float(53), nullable=True),
        sa.Column('max_tokens', sa.Integer(), nullable=True),
        sa.Column('recursion_limit', sa.Integer(), nullable=False),
        sa.Column('enabled', sa.Boolean(), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('created_at_ms', sa.BigInteger(), nullable=False),
        sa.Column('updated_at_ms', sa.BigInteger(), nullable=False))
    selection = op.create_table('runtime_selection',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('default_model_id', sa.Integer(), sa.ForeignKey('model_deployments.id'), nullable=True),
        sa.Column('default_agent_id', sa.Integer(), sa.ForeignKey('agent_definitions.id'), nullable=True),
        sa.Column('revision', sa.Integer(), nullable=False))
    op.bulk_insert(selection, [{'id': 1, 'revision': 1}])
    op.create_table('runtime_config_events',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('actor_id', sa.String(40), nullable=False),
        sa.Column('resource_type', sa.String(16), nullable=False),
        sa.Column('resource_id', sa.Integer(), nullable=False),
        sa.Column('action', sa.String(24), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('created_at_ms', sa.BigInteger(), nullable=False))


def downgrade():
    op.drop_table('runtime_config_events')
    op.drop_table('runtime_selection')
    op.drop_table('agent_definitions')
    op.drop_table('model_deployments')
