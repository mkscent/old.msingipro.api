"""support sessions and activity

Revision ID: 0005
Revises: 0004
Create Date: 2026-10-19 16:02:41.118204

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '0005'
down_revision: Union[str, Sequence[str], None] = '0004'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('support_sessions',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('platform_user_id', sa.Uuid(), nullable=False),
    sa.Column('platform_session_id', sa.Uuid(), nullable=True),
    sa.Column('access', sa.Text(), nullable=False),
    sa.Column('reason', sa.Text(), nullable=False),
    sa.Column('user_agent', sa.Text(), nullable=True),
    sa.Column('ip', postgresql.INET(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('ended_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('ended_by', sa.Uuid(), nullable=True),
    sa.CheckConstraint("access IN ('read', 'admin')", name=op.f('ck_support_sessions_access')),
    sa.ForeignKeyConstraint(['platform_session_id'], ['public.platform_sessions.id'], name=op.f('fk_support_sessions_platform_session_id_platform_sessions'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['platform_user_id'], ['public.platform_users.id'], name=op.f('fk_support_sessions_platform_user_id_platform_users')),
    sa.ForeignKeyConstraint(['tenant_id'], ['public.tenants.id'], name=op.f('fk_support_sessions_tenant_id_tenants')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_support_sessions')),
    schema='public'
    )
    op.create_index('ix_support_sessions_tenant_id_created_at', 'support_sessions', ['tenant_id', 'created_at'], unique=False, schema='public')
    op.create_index('ix_support_sessions_platform_user_id_created_at', 'support_sessions', ['platform_user_id', 'created_at'], unique=False, schema='public')
    op.create_table('support_activity',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('session_id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('platform_user_id', sa.Uuid(), nullable=False),
    sa.Column('request_id', sa.Text(), nullable=False),
    sa.Column('method', sa.Text(), nullable=False),
    sa.Column('path', sa.Text(), nullable=False),
    sa.Column('query', sa.Text(), nullable=True),
    sa.Column('status', sa.Integer(), nullable=False),
    sa.Column('duration_ms', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['session_id'], ['public.support_sessions.id'], name=op.f('fk_support_activity_session_id_support_sessions')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_support_activity')),
    schema='public'
    )
    op.create_index('ix_support_activity_session_id_created_at', 'support_activity', ['session_id', 'created_at', 'id'], unique=False, schema='public')
    op.create_index('ix_support_activity_tenant_id_created_at', 'support_activity', ['tenant_id', 'created_at'], unique=False, schema='public')
    # Append-only, whatever role connects (the API role has UPDATE/DELETE on public tables by default).
    op.execute("""
        CREATE FUNCTION public.reject_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION '% is append-only', TG_TABLE_NAME;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER support_activity_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON public.support_activity
        FOR EACH STATEMENT EXECUTE FUNCTION public.reject_change()
    """)


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("DROP TRIGGER support_activity_append_only ON public.support_activity")
    op.execute("DROP FUNCTION public.reject_change()")
    op.drop_index('ix_support_activity_tenant_id_created_at', table_name='support_activity', schema='public')
    op.drop_index('ix_support_activity_session_id_created_at', table_name='support_activity', schema='public')
    op.drop_table('support_activity', schema='public')
    op.drop_index('ix_support_sessions_platform_user_id_created_at', table_name='support_sessions', schema='public')
    op.drop_index('ix_support_sessions_tenant_id_created_at', table_name='support_sessions', schema='public')
    op.drop_table('support_sessions', schema='public')
