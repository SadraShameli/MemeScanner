lazy import asyncio
lazy from datetime import UTC, datetime, timedelta

lazy from sqlalchemy import func, select

lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.models import ResponseBody, ResponseFetch
lazy from meme_scanner.storage.responses import ResponseArchive

URL = "https://api.dexscreener.com/latest/dex/search?q=GTA"
TTL = timedelta(minutes=2)


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 11, 11, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


def archive(
    database: Database, clock: Clock, *, offline: bool = False, refresh: bool = False
) -> ResponseArchive:
    return ResponseArchive(database, offline=offline, refresh=refresh, clock=clock)


async def test_fresh_responses_are_served_and_stale_ones_are_not(database: Database) -> None:
    clock = Clock()
    online = archive(database, clock)
    await online.record(URL, "api.dexscreener.com", b"first")
    assert await online.lookup(URL, TTL) == b"first"
    clock.now += TTL * 2
    assert await online.lookup(URL, TTL) is None


async def test_every_fetch_is_kept_and_identical_bodies_are_stored_once(database: Database) -> None:
    clock = Clock()
    online = archive(database, clock)
    for body in (b"same", b"same", b"changed"):
        await online.record(URL, "api.dexscreener.com", body)
        clock.now += timedelta(seconds=1)
    async with database.transaction() as session:
        fetches = await session.scalar(select(func.count()).select_from(ResponseFetch))
        bodies = await session.scalar(select(func.count()).select_from(ResponseBody))
    assert (fetches, bodies) == (3, 2)
    assert await online.lookup(URL, TTL) == b"changed"


async def test_offline_replays_the_latest_body_whatever_its_age(database: Database) -> None:
    clock = Clock()
    await archive(database, clock).record(URL, "api.dexscreener.com", b"old")
    clock.now += timedelta(days=30)
    assert await archive(database, clock, offline=True).lookup(URL, TTL) == b"old"
    assert await archive(database, clock, offline=True).lookup(URL + "x", TTL) is None


async def test_refresh_ignores_fresh_responses(database: Database) -> None:
    clock = Clock()
    await archive(database, clock).record(URL, "api.dexscreener.com", b"fresh")
    assert await archive(database, clock, refresh=True).lookup(URL, TTL) is None


async def test_concurrent_identical_bodies_are_all_recorded(database: Database) -> None:
    archive = ResponseArchive(database, offline=False, refresh=False)

    await asyncio.gather(*(archive.record(f"https://x/{i}", "x", b'{"pairs":[]}') for i in range(12)))

    async with database.transaction() as session:
        fetches = await session.scalar(select(func.count()).select_from(ResponseFetch))
        bodies = await session.scalar(select(func.count()).select_from(ResponseBody))
    assert (fetches, bodies) == (12, 1)
