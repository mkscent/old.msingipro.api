"""drop session devices

Tenant migration: applied to every tenant_<slug> schema through search_path.
Never qualify tables with a schema name in this file.

Revision ID: 0006
Revises: 0005
Create Date: 2026-10-19 17:05:40.881954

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
    op.drop_index('ix_sessions_user_id_device_id', table_name='sessions')
    op.create_index(op.f('ix_sessions_user_id'), 'sessions', ['user_id'], unique=False)
    op.drop_column('sessions', 'device_id')


def downgrade() -> None:
    """Downgrade schema."""
    op.add_column('sessions', sa.Column('device_id', sa.Text(), nullable=True))
    op.drop_index(op.f('ix_sessions_user_id'), table_name='sessions')
    op.create_index('ix_sessions_user_id_device_id', 'sessions', ['user_id', 'device_id'], unique=False)
