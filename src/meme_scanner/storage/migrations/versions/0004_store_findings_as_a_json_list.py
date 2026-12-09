lazy import json

lazy import sqlalchemy as sa
lazy from alembic import op
lazy from pydantic import TypeAdapter

revision: str = "0004"
down_revision: str | None = "0003_history_end"
branch_labels: str | None = None
depends_on: str | None = None

LEGACY_SEPARATOR = "; "
FINDINGS = TypeAdapter(list[str])
SELECT_FINDINGS = "SELECT run_id, chain, address, findings FROM token_snapshots"
UPDATE_FINDINGS = (
    "UPDATE token_snapshots SET findings = :findings "
    "WHERE run_id = :run_id AND chain = :chain AND address = :address"
)


def _rewrite(convert: type[_ToJson | _ToText]) -> None:
    bind = op.get_bind()
    rows = bind.execute(sa.text(SELECT_FINDINGS)).all()
    update = sa.text(UPDATE_FINDINGS)
    for run_id, chain, address, findings in rows:
        bind.execute(
            update,
            {"findings": convert.apply(str(findings)), "run_id": run_id, "chain": chain, "address": address},
        )


class _ToJson:
    @staticmethod
    def apply(legacy: str) -> str:
        return json.dumps(legacy.split(LEGACY_SEPARATOR) if legacy else [])


class _ToText:
    @staticmethod
    def apply(stored: str) -> str:
        return LEGACY_SEPARATOR.join(FINDINGS.validate_json(stored))


def upgrade() -> None:
    _rewrite(_ToJson)
    with op.batch_alter_table("token_snapshots", schema=None) as batch_op:
        batch_op.alter_column(
            "findings", existing_type=sa.VARCHAR(), type_=sa.JSON(), existing_nullable=False
        )


def downgrade() -> None:
    with op.batch_alter_table("token_snapshots", schema=None) as batch_op:
        batch_op.alter_column(
            "findings", existing_type=sa.JSON(), type_=sa.VARCHAR(), existing_nullable=False
        )
    _rewrite(_ToText)
