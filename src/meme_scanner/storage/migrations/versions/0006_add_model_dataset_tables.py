lazy import sqlalchemy as sa
lazy from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "coin_profiles",
        sa.Column("mint", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("symbol", sa.String(), nullable=False),
        sa.Column("has_twitter", sa.Boolean(), nullable=False),
        sa.Column("has_telegram", sa.Boolean(), nullable=False),
        sa.Column("has_website", sa.Boolean(), nullable=False),
        sa.Column("launchpad", sa.String(), nullable=True),
        sa.Column("creator", sa.String(), nullable=True),
        sa.PrimaryKeyConstraint("mint"),
    )
    op.create_table(
        "curve_profiles",
        sa.Column("mint", sa.String(), nullable=False),
        sa.Column("curve_txs", sa.Integer(), nullable=False),
        sa.Column("failed_share", sa.Double(), nullable=False),
        sa.Column("minutes_to_graduate", sa.Double(), nullable=False),
        sa.Column("txs_per_minute", sa.Double(), nullable=False),
        sa.Column("txs_first_slots", sa.Integer(), nullable=False),
        sa.Column("distinct_slots_share", sa.Double(), nullable=False),
        sa.Column("sample_buyers", sa.Integer(), nullable=False),
        sa.Column("sample_sellers", sa.Integer(), nullable=False),
        sa.Column("creator_buy_share", sa.Double(), nullable=True),
        sa.Column("creator_sold", sa.Boolean(), nullable=False),
        sa.Column("sniper_share", sa.Double(), nullable=True),
        sa.Column("top1_buyer_share", sa.Double(), nullable=True),
        sa.Column("top5_buyer_share", sa.Double(), nullable=True),
        sa.Column("max_buyers_in_one_slot", sa.Integer(), nullable=False),
        sa.Column("sample_sol_spent", sa.Double(), nullable=False),
        sa.Column("creator", sa.String(), nullable=True),
        sa.PrimaryKeyConstraint("mint"),
    )
    op.create_table(
        "graduations",
        sa.Column("mint", sa.String(), nullable=False),
        sa.Column("graduated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("mint"),
    )
    with op.batch_alter_table("graduations", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_graduations_graduated_at"), ["graduated_at"], unique=False)

    op.create_table(
        "resolved_events",
        sa.Column("key", sa.String(), nullable=False),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("resolved_at", sa.DateTime(), nullable=False),
        sa.Column("volume_usd", sa.Double(), nullable=False),
        sa.Column("surprise", sa.Double(), nullable=True),
        sa.PrimaryKeyConstraint("key"),
    )
    with op.batch_alter_table("resolved_events", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_resolved_events_resolved_at"), ["resolved_at"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("resolved_events", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_resolved_events_resolved_at"))

    op.drop_table("resolved_events")
    with op.batch_alter_table("graduations", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_graduations_graduated_at"))

    op.drop_table("graduations")
    op.drop_table("curve_profiles")
    op.drop_table("coin_profiles")
