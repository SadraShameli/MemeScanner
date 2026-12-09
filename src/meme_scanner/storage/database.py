lazy import asyncio
lazy from collections.abc import AsyncGenerator
lazy from contextlib import asynccontextmanager
lazy from pathlib import Path
lazy from sqlite3 import Connection as SqliteConnection

lazy from alembic import command
lazy from alembic.config import Config
lazy from sqlalchemy import Connection, event
lazy from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
lazy from sqlalchemy.pool import ConnectionPoolEntry

MIGRATIONS_DIRECTORY = Path(__file__).parent / "migrations"


BUSY_TIMEOUT_MS = 30_000
READ_ONLY_BUSY_TIMEOUT_MS = 2_000
ASYNC_DRIVER = "aiosqlite"
READ_ONLY_QUERY = "?mode=ro&uri=true"


class MissingDatabaseError(Exception):
    def __init__(self, path: Path) -> None:
        super().__init__(f"{path} does not exist, so there is nothing to read")


def sqlite_url(path: Path, *, driver: str) -> str:
    return f"sqlite+{driver}:///{path}"


def read_only_url(path: Path) -> str:
    return f"{sqlite_url(Path(f'file:{path}'), driver=ASYNC_DRIVER)}{READ_ONLY_QUERY}"


def migration_config(connection: Connection | None, url: str | None) -> Config:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIRECTORY))
    if url is not None:
        config.set_main_option("sqlalchemy.url", url)
    config.attributes["connection"] = connection
    return config


def _configure_sqlite(connection: SqliteConnection, _record: ConnectionPoolEntry) -> None:
    cursor = connection.cursor()
    cursor.execute("PRAGMA journal_mode = WAL")
    cursor.execute("PRAGMA foreign_keys = ON")
    cursor.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
    cursor.close()


def _configure_read_only(connection: SqliteConnection, _record: ConnectionPoolEntry) -> None:
    cursor = connection.cursor()
    cursor.execute(f"PRAGMA busy_timeout = {READ_ONLY_BUSY_TIMEOUT_MS}")
    cursor.close()


def _upgrade(connection: Connection) -> None:
    command.upgrade(migration_config(connection, None), "head")


class Database:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine
        self._sessions = async_sessionmaker(engine, expire_on_commit=False)

    @classmethod
    @asynccontextmanager
    async def open(cls, path: Path) -> AsyncGenerator[Database]:
        path.parent.mkdir(parents=True, exist_ok=True)
        engine = create_async_engine(sqlite_url(path, driver=ASYNC_DRIVER))
        event.listen(engine.sync_engine, "connect", _configure_sqlite)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(_upgrade)
            yield cls(engine)
        finally:
            await engine.dispose()

    @classmethod
    @asynccontextmanager
    async def read_only(cls, path: Path) -> AsyncGenerator[Database]:
        if not await asyncio.to_thread(path.is_file):
            raise MissingDatabaseError(path)
        engine = create_async_engine(read_only_url(path))
        event.listen(engine.sync_engine, "connect", _configure_read_only)
        try:
            yield cls(engine)
        finally:
            await engine.dispose()

    @asynccontextmanager
    async def transaction(self) -> AsyncGenerator[AsyncSession]:
        async with self._sessions.begin() as session:
            yield session
