lazy import sqlalchemy as sa
lazy from alembic import op

revision: str = "0001_archive"
down_revision: str | None = None
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "candles",
        sa.Column("network", sa.String(), nullable=False),
        sa.Column("pool", sa.String(), nullable=False),
        sa.Column("token", sa.String(), nullable=False),
        sa.Column("day", sa.Integer(), nullable=False),
        sa.Column("close", sa.Double(), nullable=False),
        sa.Column("volume_usd", sa.Double(), nullable=False),
        sa.PrimaryKeyConstraint("network", "pool", "token", "day"),
    )
    op.create_table(
        "pool_reach",
        sa.Column("network", sa.String(), nullable=False),
        sa.Column("pool", sa.String(), nullable=False),
        sa.Column("token", sa.String(), nullable=False),
        sa.Column("oldest_day", sa.Integer(), nullable=False),
        sa.Column("exhausted", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("network", "pool", "token"),
    )
    op.create_table(
        "response_bodies",
        sa.Column("digest", sa.String(length=64), nullable=False),
        sa.Column("body", sa.LargeBinary(), nullable=False),
        sa.PrimaryKeyConstraint("digest"),
    )
    op.create_table(
        "runs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("theme", sa.String(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("runs", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_runs_theme"), ["theme"], unique=False)

    op.create_table(
        "theme_members",
        sa.Column("theme", sa.String(), nullable=False),
        sa.Column(
            "chain",
            sa.Enum("solana", "ethereum", "bsc", "base", name="chain", native_enum=False, length=16),
            nullable=False,
        ),
        sa.Column("address", sa.String(), nullable=False),
        sa.Column("first_seen", sa.DateTime(), nullable=False),
        sa.Column("last_seen", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("theme", "chain", "address"),
    )
    op.create_table(
        "tokens",
        sa.Column(
            "chain",
            sa.Enum("solana", "ethereum", "bsc", "base", name="chain", native_enum=False, length=16),
            nullable=False,
        ),
        sa.Column("address", sa.String(), nullable=False),
        sa.Column("symbol", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("chain", "address"),
    )
    op.create_table(
        "response_fetches",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("url", sa.String(), nullable=False),
        sa.Column("host", sa.String(), nullable=False),
        sa.Column("fetched_at", sa.DateTime(), nullable=False),
        sa.Column("digest", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(
            ["digest"],
            ["response_bodies.digest"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("response_fetches", schema=None) as batch_op:
        batch_op.create_index("ix_response_fetches_url_fetched_at", ["url", "fetched_at"], unique=False)

    op.create_table(
        "token_snapshots",
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.Column(
            "chain",
            sa.Enum("solana", "ethereum", "bsc", "base", name="chain", native_enum=False, length=16),
            nullable=False,
        ),
        sa.Column("address", sa.String(), nullable=False),
        sa.Column("price_usd", sa.Double(), nullable=True),
        sa.Column("liquidity_usd", sa.Double(), nullable=False),
        sa.Column("market_cap_usd", sa.Double(), nullable=True),
        sa.Column("volume_24h_usd", sa.Double(), nullable=False),
        sa.Column("buys_6h", sa.Integer(), nullable=False),
        sa.Column("sells_6h", sa.Integer(), nullable=False),
        sa.Column("change_24h_pct", sa.Double(), nullable=False),
        sa.Column("pair_count", sa.Integer(), nullable=False),
        sa.Column("holders", sa.Integer(), nullable=True),
        sa.Column("top10_pct", sa.Double(), nullable=True),
        sa.Column("insider_share", sa.Double(), nullable=True),
        sa.Column("score", sa.Double(), nullable=True),
        sa.Column("rejected", sa.Boolean(), nullable=False),
        sa.Column("findings", sa.String(), nullable=False),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["runs.id"],
        ),
        sa.PrimaryKeyConstraint("run_id", "chain", "address"),
    )
    with op.batch_alter_table("token_snapshots", schema=None) as batch_op:
        batch_op.create_index("ix_token_snapshots_token", ["chain", "address", "run_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("token_snapshots", schema=None) as batch_op:
        batch_op.drop_index("ix_token_snapshots_token")

    op.drop_table("token_snapshots")
    with op.batch_alter_table("response_fetches", schema=None) as batch_op:
        batch_op.drop_index("ix_response_fetches_url_fetched_at")

    op.drop_table("response_fetches")
    op.drop_table("tokens")
    op.drop_table("theme_members")
    with op.batch_alter_table("runs", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_runs_theme"))

    op.drop_table("runs")
    op.drop_table("response_bodies")
    op.drop_table("pool_reach")
    op.drop_table("candles")
