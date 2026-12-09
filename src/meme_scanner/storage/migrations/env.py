lazy from typing import Literal

lazy from alembic import context
lazy from alembic.autogenerate.api import AutogenContext
lazy from sqlalchemy import Connection, create_engine

lazy from meme_scanner.storage.models import Base, UtcDateTime


def _render_item(kind: str, item: object, _context: AutogenContext) -> str | Literal[False]:
    if kind == "type" and isinstance(item, UtcDateTime):
        return "sa.DateTime()"
    return False


def _migrate(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        render_as_batch=True,
        render_item=_render_item,
    )
    with context.begin_transaction():
        context.run_migrations()


def run() -> None:
    supplied = context.config.attributes.get("connection")
    if isinstance(supplied, Connection):
        _migrate(supplied)
        return
    url = context.config.get_main_option("sqlalchemy.url")
    if url is None:
        message = "set sqlalchemy.url or pass a connection to run migrations"
        raise RuntimeError(message)
    engine = create_engine(url)
    with engine.connect() as connection:
        _migrate(connection)
        connection.commit()


run()
