lazy import sqlalchemy as sa
lazy from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "event_reads",
        sa.Column("event", sa.String(), nullable=False),
        sa.Column("mint", sa.String(), nullable=False),
        sa.Column("start", sa.DateTime(), nullable=False),
        sa.Column("end", sa.DateTime(), nullable=False),
        sa.Column("transactions", sa.Integer(), nullable=False),
        sa.Column("capped", sa.Boolean(), nullable=False),
        sa.Column("last_price", sa.Double(), nullable=False),
        sa.PrimaryKeyConstraint("event", "mint"),
    )
    op.create_table(
        "event_positions",
        sa.Column("event", sa.String(), nullable=False),
        sa.Column("mint", sa.String(), nullable=False),
        sa.Column("wallet", sa.String(), nullable=False),
        sa.Column("first_trade_at", sa.DateTime(), nullable=False),
        sa.Column("trades", sa.Integer(), nullable=False),
        sa.Column("sol_spent", sa.Double(), nullable=False),
        sa.Column("sol_received", sa.Double(), nullable=False),
        sa.Column("tokens_bought", sa.Double(), nullable=False),
        sa.Column("tokens_sold", sa.Double(), nullable=False),
        sa.PrimaryKeyConstraint("event", "mint", "wallet"),
    )


def downgrade() -> None:
    op.drop_table("event_positions")
    op.drop_table("event_reads")
