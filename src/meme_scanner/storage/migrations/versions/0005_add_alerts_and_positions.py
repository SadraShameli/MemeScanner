lazy import sqlalchemy as sa
lazy from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "alerts",
        sa.Column("key", sa.String(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "new_safe_coin",
                "liquidity_pulled",
                "insiders_growing",
                "top_holders_growing",
                "newly_rejected",
                "take_profit",
                "stop_loss",
                "position_liquidity",
                "release_countdown",
                name="alertkind",
                native_enum=False,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "chain",
            sa.Enum("solana", "ethereum", "bsc", "base", name="chain", native_enum=False, length=16),
            nullable=True,
        ),
        sa.Column("address", sa.String(), nullable=True),
        sa.Column("queued_at", sa.DateTime(), nullable=False),
        sa.Column("sent_at", sa.DateTime(), nullable=True),
        sa.Column("text", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("key"),
    )
    with op.batch_alter_table("alerts", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_alerts_queued_at"), ["queued_at"], unique=False)

    op.create_table(
        "positions",
        sa.Column(
            "chain",
            sa.Enum("solana", "ethereum", "bsc", "base", name="chain", native_enum=False, length=16),
            nullable=False,
        ),
        sa.Column("address", sa.String(), nullable=False),
        sa.Column("entry_price_usd", sa.Double(), nullable=False),
        sa.Column("take_profit_multiple", sa.Double(), nullable=False),
        sa.Column("stop_multiple", sa.Double(), nullable=False),
        sa.Column("opened_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("chain", "address"),
    )


def downgrade() -> None:
    op.drop_table("positions")
    with op.batch_alter_table("alerts", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_alerts_queued_at"))

    op.drop_table("alerts")
