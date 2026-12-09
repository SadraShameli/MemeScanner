lazy import sqlalchemy as sa
lazy from alembic import op

revision: str = "0002_nullable_change"
down_revision: str | None = "0001_archive"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    with op.batch_alter_table("token_snapshots", schema=None) as batch_op:
        batch_op.alter_column("change_24h_pct", existing_type=sa.DOUBLE(), nullable=True)


def downgrade() -> None:
    with op.batch_alter_table("token_snapshots", schema=None) as batch_op:
        batch_op.alter_column("change_24h_pct", existing_type=sa.DOUBLE(), nullable=False)
