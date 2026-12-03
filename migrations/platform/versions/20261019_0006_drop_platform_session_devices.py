"""drop platform session devices

Revision ID: 0006
Revises: 0005
Create Date: 2026-10-19 17:05:12.402117

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0006'
down_revision: Union[str, Sequence[str], None] = '0005'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.drop_index('ix_platform_sessions_user_id_device_id', table_name='platform_sessions', schema='public')
    op.create_index(op.f('ix_platform_sessions_user_id'), 'platform_sessions', ['user_id'], unique=False, schema='public')
    op.drop_column('platform_sessions', 'device_id', schema='public')


def downgrade() -> None:
    """Downgrade schema."""
    op.add_column('platform_sessions', sa.Column('device_id', sa.Text(), nullable=True), schema='public')
    op.drop_index(op.f('ix_platform_sessions_user_id'), table_name='platform_sessions', schema='public')
    op.create_index('ix_platform_sessions_user_id_device_id', 'platform_sessions', ['user_id', 'device_id'], unique=False, schema='public')
