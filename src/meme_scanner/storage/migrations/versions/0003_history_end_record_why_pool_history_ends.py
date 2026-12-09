lazy import sqlalchemy as sa
lazy from alembic import op

revision: str = "0003_history_end"
down_revision: str | None = "0002_nullable_change"
branch_labels: str | None = None
depends_on: str | None = None

REACHED_START = "reached_start"
NO_OLDER_DATA = "no_older_data"


def _end_type() -> sa.Enum:
    return sa.Enum(REACHED_START, NO_OLDER_DATA, "horizon", name="historyend", native_enum=False, length=16)


FILL_END = sa.text(
    'UPDATE pool_reach SET "end" = CASE WHEN exhausted THEN :finished ELSE :started END'
).bindparams(finished=NO_OLDER_DATA, started=REACHED_START)
FILL_EXHAUSTED = sa.text('UPDATE pool_reach SET exhausted = ("end" != :started)').bindparams(
    started=REACHED_START
)


def upgrade() -> None:
    with op.batch_alter_table("pool_reach", schema=None) as batch_op:
        batch_op.add_column(sa.Column("end", _end_type(), nullable=True))
    op.execute(FILL_END)
    with op.batch_alter_table("pool_reach", schema=None) as batch_op:
        batch_op.alter_column("end", existing_type=_end_type(), nullable=False)
        batch_op.drop_column("exhausted")


def downgrade() -> None:
    with op.batch_alter_table("pool_reach", schema=None) as batch_op:
        batch_op.add_column(sa.Column("exhausted", sa.Boolean(), nullable=True))
    op.execute(FILL_EXHAUSTED)
    with op.batch_alter_table("pool_reach", schema=None) as batch_op:
        batch_op.alter_column("exhausted", existing_type=sa.Boolean(), nullable=False)
        batch_op.drop_column("end")
