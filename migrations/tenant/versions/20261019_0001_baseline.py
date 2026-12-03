"""baseline

Tenant migration: applied to every tenant_<slug> schema through search_path.
Never qualify tables with a schema name in this file.

Revision ID: 0001
Revises: 
Create Date: 2026-10-19 13:43:56.735453

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0001'
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
