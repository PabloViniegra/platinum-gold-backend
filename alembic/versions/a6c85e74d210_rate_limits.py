from alembic import op

revision = "a6c85e74d210"
down_revision = "7c9f4d2e6a1b"


def upgrade() -> None:
    op.execute("""
        CREATE UNLOGGED TABLE rate_limits (
            period bigint NOT NULL,
            key_hash text NOT NULL,
            hits integer NOT NULL,
            PRIMARY KEY (period, key_hash)
        )
    """)


def downgrade() -> None:
    op.drop_table("rate_limits")
