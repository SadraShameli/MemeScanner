lazy import sqlalchemy as sa
lazy from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "wallet_positions",
        sa.Column("wallet", sa.String(), nullable=False),
        sa.Column("mint", sa.String(), nullable=False),
        sa.Column("opened_at", sa.DateTime(), nullable=True),
        sa.Column("transactions", sa.Integer(), nullable=False),
        sa.Column("sol_spent", sa.Double(), nullable=False),
        sa.Column("sol_received", sa.Double(), nullable=False),
        sa.Column("tokens_bought", sa.Double(), nullable=False),
        sa.Column("tokens_sold", sa.Double(), nullable=False),
        sa.Column("moved", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("wallet", "mint"),
    )


def downgrade() -> None:
    op.drop_table("wallet_positions")
