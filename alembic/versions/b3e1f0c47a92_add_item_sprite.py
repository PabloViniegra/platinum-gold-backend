"""add item sprite"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b3e1f0c47a92"
down_revision: str | Sequence[str] | None = "a6c85e74d210"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SPRITE_COLUMNS = ("sprite_x", "sprite_y", "sprite_width", "sprite_height")


def upgrade() -> None:
    for column in SPRITE_COLUMNS:
        op.add_column("items", sa.Column(column, sa.Integer(), nullable=True))
    op.create_check_constraint(
        op.f("ck_items_sprite_complete"),
        "items",
        "num_nulls(sprite_x, sprite_y, sprite_width, sprite_height) IN (0, 4)",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_items_sprite_complete"), "items", type_="check")
    for column in reversed(SPRITE_COLUMNS):
        op.drop_column("items", column)
