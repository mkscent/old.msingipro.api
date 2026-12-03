"""kill.sms flag

Revision ID: 0008
Revises: 0007
Create Date: 2026-10-19 17:40:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '0008'
down_revision: Union[str, Sequence[str], None] = '0007'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    feature_flags = sa.table('feature_flags', sa.column('key', sa.Text), sa.column('type', sa.Text), sa.column('value_type', sa.Text),
                             sa.column('default_value', postgresql.JSONB(none_as_null=False)), sa.column('description', sa.Text), schema='public')
    op.bulk_insert(feature_flags, [{'key': 'kill.sms', 'type': 'ops', 'value_type': 'bool', 'default_value': False,
                                    'description': 'Pause all SMS sending (incident switch); sends resume when off'}])


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("DELETE FROM public.feature_flags WHERE key = 'kill.sms'")
