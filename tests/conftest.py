lazy from collections.abc import AsyncIterator
lazy from pathlib import Path

lazy import pytest

lazy from meme_scanner.storage.database import Database


@pytest.fixture
async def database(tmp_path: Path) -> AsyncIterator[Database]:
    async with Database.open(tmp_path / "scanner.db") as opened:
        yield opened
