"""add item version index"""

from collections.abc import Sequence

from alembic import op

revision: str = "7c9f4d2e6a1b"
down_revision: str | Sequence[str] | None = "4f7c8e9a1b2d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        op.f("ix_items_introduced_in_version"),
        "items",
        ["introduced_in_version"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_items_introduced_in_version"),
        table_name="items",
    )
