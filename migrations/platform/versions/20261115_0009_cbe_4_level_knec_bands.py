"""CBE 4-level template: KNEC band ranges

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-15 19:00:00.000000

The 4-level template used EE 75 / ME 50 / AE 25 / BE 0. KNEC's published ranges are
EE 75-100, ME 41-74, AE 21-40, BE 0-20, which are also the roll-up of the CBE 8-level
template (ME2 starts at 41, AE2 at 21). Schools already provisioned keep their own copy;
the version bump lets the template update be offered to them.
"""
import json
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '0009'
down_revision: Union[str, Sequence[str], None] = '0008'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _bands(rows):
    return json.dumps([dict(zip(('code', 'min_pct', 'max_pct', 'points', 'descriptor'), r)) for r in rows])


KNEC = _bands([
    ('EE', 75, 100, 4, 'Exceeding expectations'), ('ME', 41, 74, 3, 'Meeting expectations'),
    ('AE', 21, 40, 2, 'Approaching expectations'), ('BE', 0, 20, 1, 'Below expectations'),
])
OLD = _bands([
    ('EE', 75, 100, 4, 'Exceeding expectations'), ('ME', 50, 74, 3, 'Meeting expectations'),
    ('AE', 25, 49, 2, 'Approaching expectations'), ('BE', 0, 24, 1, 'Below expectations'),
])

_UPDATE = sa.text(
    "UPDATE public.grading_scheme_templates "
    "SET bands = CAST(:bands AS jsonb), version = :version, updated_at = now() WHERE code = 'KPSEA_4'"
)


def upgrade() -> None:
    """Upgrade schema."""
    op.get_bind().execute(_UPDATE, {'bands': KNEC, 'version': 2})


def downgrade() -> None:
    """Downgrade schema."""
    op.get_bind().execute(_UPDATE, {'bands': OLD, 'version': 1})
