"""add hashed gateway key columns

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-07

Adds gateway_key_hash (bcrypt hash) and gateway_key_prefix (first 8 chars,
indexed) to the farms table. Auth now uses hash comparison instead of a
plain-text equality check.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: Union[str, None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "farms",
        sa.Column("gateway_key_hash", sa.String(128), nullable=False, server_default=""),
    )
    op.add_column(
        "farms",
        sa.Column("gateway_key_prefix", sa.String(8), nullable=False, server_default=""),
    )
    op.create_index("ix_farm_gateway_key_prefix", "farms", ["gateway_key_prefix"])


def downgrade() -> None:
    op.drop_index("ix_farm_gateway_key_prefix", table_name="farms")
    op.drop_column("farms", "gateway_key_prefix")
    op.drop_column("farms", "gateway_key_hash")
