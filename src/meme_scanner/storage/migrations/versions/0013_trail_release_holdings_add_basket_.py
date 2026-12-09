lazy import sqlalchemy as sa
lazy from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | None = None
depends_on: str | None = None

TO_MOMENTUM = sa.text("UPDATE trade_holdings SET strategy = 'momentum' WHERE strategy = 'fresh_launch'")
TO_FRESH_LAUNCH = sa.text("UPDATE trade_holdings SET strategy = 'fresh_launch' WHERE strategy = 'momentum'")


def upgrade() -> None:
    op.create_table(
        "basket_orders",
        sa.Column("at", sa.DateTime(), nullable=False),
        sa.Column("live", sa.Boolean(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("mint", sa.String(), nullable=False),
        sa.Column("symbol", sa.String(), nullable=False),
        sa.Column("sol", sa.Double(), nullable=False),
        sa.PrimaryKeyConstraint("at", "live", "position"),
    )
    op.create_table(
        "basket_rounds",
        sa.Column("at", sa.DateTime(), nullable=False),
        sa.Column("live", sa.Boolean(), nullable=False),
        sa.Column("outcome", sa.String(), nullable=False),
        sa.Column("funded_usd", sa.Double(), nullable=False),
        sa.Column("sol", sa.Double(), nullable=False),
        sa.Column("funded_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("at", "live"),
    )
    with op.batch_alter_table("trade_holdings", schema=None) as batch_op:
        batch_op.add_column(sa.Column("peak_price_usd", sa.Double(), nullable=True))
        batch_op.add_column(sa.Column("trail_checked_at", sa.DateTime(), nullable=True))
    op.execute(TO_MOMENTUM)


def downgrade() -> None:
    op.execute(TO_FRESH_LAUNCH)
    with op.batch_alter_table("trade_holdings", schema=None) as batch_op:
        batch_op.drop_column("trail_checked_at")
        batch_op.drop_column("peak_price_usd")

    op.drop_table("basket_rounds")
    op.drop_table("basket_orders")
