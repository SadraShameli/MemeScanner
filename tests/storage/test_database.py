lazy import sqlite3
lazy from datetime import UTC, datetime
lazy from pathlib import Path

lazy import pytest
lazy from alembic import command
lazy from alembic.autogenerate import compare_metadata
lazy from alembic.runtime.migration import MigrationContext
lazy from alembic.script import ScriptDirectory
lazy from sqlalchemy import Connection, create_engine, inspect, text
lazy from sqlalchemy.exc import OperationalError

lazy from meme_scanner.domain.trading import Holding, Strategy, TradeFill, TradeSide
lazy from meme_scanner.storage.database import (
    BUSY_TIMEOUT_MS,
    MIGRATIONS_DIRECTORY,
    Database,
    MissingDatabaseError,
    migration_config,
    sqlite_url,
)
lazy from meme_scanner.storage.models import Base
lazy from meme_scanner.storage.trades import StoredTradeBook

BEFORE_TRAILING = "0012"
OLD_FRESH_HOLDING = text(
    "INSERT INTO trade_holdings (mint, live, symbol, decimals, tokens, sol_spent, entry_price_usd, "
    "opened_at, took_profit, strategy) VALUES ('Mint', 0, 'GTAX', 6, 1000, 0.25, 0.01, "
    "'2026-11-13 00:00:00', 0, 'fresh_launch')"
)
STRATEGIES = text("SELECT strategy FROM trade_holdings")
TRADED = datetime(2026, 11, 14, 13, 26, tzinfo=UTC)
LIVE_HOLDING = Holding("Mint", "GTA6", 6, 1_000, 0.5, 0.01, TRADED, took_profit=False, live=True)
LIVE_FILL = TradeFill(TRADED, "Mint", "GTA6", TradeSide.BUY, 0.5, 1_000, None, "signature", live=True)


def _drift(connection: Connection) -> list[object]:
    return list(compare_metadata(MigrationContext.configure(connection), Base.metadata))


async def test_opening_migrates_to_head_and_reopening_is_a_no_op(tmp_path: Path) -> None:
    path = tmp_path / "archive.db"
    head = ScriptDirectory(str(MIGRATIONS_DIRECTORY)).get_current_head()
    for _ in range(2):
        async with Database.open(path) as database, database.transaction() as session:
            version = await session.scalar(text("SELECT version_num FROM alembic_version"))
            tables = set(
                (await session.scalars(text("SELECT name FROM sqlite_master WHERE type = 'table'"))).all()
            )
    assert version == head
    assert set(Base.metadata.tables) <= tables


async def test_migrations_match_the_models_exactly(database: Database) -> None:
    async with database.transaction() as session:
        connection = await session.connection()
        assert await connection.run_sync(_drift) == []


async def test_a_busy_database_makes_writers_wait_instead_of_failing(database: Database) -> None:
    async with database.transaction() as session:
        waits = (await session.execute(text("PRAGMA busy_timeout"))).scalar_one()
    assert waits == BUSY_TIMEOUT_MS


async def test_the_trailing_migration_keeps_old_holdings_and_reverses_cleanly(tmp_path: Path) -> None:
    path = tmp_path / "archive.db"
    engine = create_engine(sqlite_url(path, driver="pysqlite"))
    with engine.begin() as connection:
        command.upgrade(migration_config(connection, None), BEFORE_TRAILING)
        connection.execute(OLD_FRESH_HOLDING)

    async with Database.open(path) as database:
        (held,) = await StoredTradeBook(database, live=False).holdings()
    with engine.begin() as connection:
        command.downgrade(migration_config(connection, None), BEFORE_TRAILING)
        strategies = connection.execute(STRATEGIES).scalars().all()
        tables = set(inspect(connection).get_table_names())
        columns = {c["name"] for c in inspect(connection).get_columns("trade_holdings")}
    engine.dispose()

    assert (held.strategy, held.peak_price_usd, held.trail_checked_at) == (Strategy.MOMENTUM, None, None)
    assert strategies == ["fresh_launch"]
    assert not {"basket_rounds", "basket_orders"} & tables
    assert not {"peak_price_usd", "trail_checked_at"} & columns


async def test_a_read_only_open_reads_the_book_and_refuses_to_write(tmp_path: Path) -> None:
    path = tmp_path / "live" / "meme-scanner.db"
    async with Database.open(path) as database:
        await StoredTradeBook(database, live=True).record(LIVE_FILL, LIVE_HOLDING)

    async with Database.read_only(path) as database:
        book = StoredTradeBook(database, live=True)
        assert await book.fills() == (LIVE_FILL,)
        with pytest.raises(OperationalError, match="readonly"):
            await book.record(LIVE_FILL, LIVE_HOLDING)


async def test_a_read_only_open_never_creates_a_missing_database(tmp_path: Path) -> None:
    path = tmp_path / "live" / "meme-scanner.db"

    with pytest.raises(MissingDatabaseError, match=r"meme-scanner\.db"):
        async with Database.read_only(path):
            pass

    assert not path.parent.exists()


async def test_a_read_only_open_never_migrates(tmp_path: Path) -> None:
    path = tmp_path / "empty.db"
    sqlite3.connect(path).close()

    async with Database.read_only(path) as database:
        with pytest.raises(OperationalError, match="no such table"):
            await StoredTradeBook(database, live=True).fills()

    engine = create_engine(sqlite_url(path, driver="pysqlite"))
    assert inspect(engine).get_table_names() == []
    engine.dispose()
