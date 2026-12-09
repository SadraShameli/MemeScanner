lazy import sqlalchemy as sa
lazy from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | None = None
depends_on: str | None = None

FILL_STRATEGY = sa.text("UPDATE trade_holdings SET strategy = 'release_run'")


def upgrade() -> None:
    with op.batch_alter_table("trade_holdings", schema=None) as batch_op:
        batch_op.add_column(sa.Column("strategy", sa.String(), nullable=True))
    op.execute(FILL_STRATEGY)
    with op.batch_alter_table("trade_holdings", schema=None) as batch_op:
        batch_op.alter_column("strategy", existing_type=sa.String(), nullable=False)


def downgrade() -> None:
    with op.batch_alter_table("trade_holdings", schema=None) as batch_op:
        batch_op.drop_column("strategy")
