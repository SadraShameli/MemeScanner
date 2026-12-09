lazy import sqlalchemy as sa
lazy from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "watched_launches",
        sa.Column("mint", sa.String(), nullable=False),
        sa.Column("symbol", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("authorities_revoked", sa.Boolean(), nullable=False),
        sa.Column("launch_price_usd", sa.Double(), nullable=False),
        sa.PrimaryKeyConstraint("mint"),
    )
    with op.batch_alter_table("basket_rounds", schema=None) as batch_op:
        batch_op.add_column(sa.Column("usdc_before", sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("basket_rounds", schema=None) as batch_op:
        batch_op.drop_column("usdc_before")

    op.drop_table("watched_launches")
