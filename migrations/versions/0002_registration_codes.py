"""Add one-time registration email codes.

Revision ID: 0002_registration_codes
Revises: 0001_initial
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_registration_codes"
down_revision: str | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "registration_codes",
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempts_remaining", sa.Integer(), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_registration_codes")),
    )
    op.create_index(op.f("ix_registration_codes_email"), "registration_codes", ["email"])
    op.create_index(op.f("ix_registration_codes_expires_at"), "registration_codes", ["expires_at"])


def downgrade() -> None:
    op.drop_index(op.f("ix_registration_codes_expires_at"), table_name="registration_codes")
    op.drop_index(op.f("ix_registration_codes_email"), table_name="registration_codes")
    op.drop_table("registration_codes")
