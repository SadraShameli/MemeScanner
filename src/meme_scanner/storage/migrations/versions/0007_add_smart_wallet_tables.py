lazy import sqlalchemy as sa
lazy from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "early_buys",
        sa.Column("mint", sa.String(), nullable=False),
        sa.Column("wallet", sa.String(), nullable=False),
        sa.Column("slot_offset", sa.Integer(), nullable=False),
        sa.Column("tokens", sa.Double(), nullable=False),
        sa.Column("sol_spent", sa.Double(), nullable=False),
        sa.Column("sniper", sa.Boolean(), nullable=False),
        sa.Column("creator", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("mint", "wallet"),
    )
    op.create_table(
        "traced_coins",
        sa.Column("mint", sa.String(), nullable=False),
        sa.Column("winner", sa.Boolean(), nullable=False),
        sa.Column("peak_multiple", sa.Double(), nullable=False),
        sa.PrimaryKeyConstraint("mint"),
    )


def downgrade() -> None:
    op.drop_table("traced_coins")
    op.drop_table("early_buys")
