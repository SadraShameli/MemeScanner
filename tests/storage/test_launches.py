lazy from datetime import UTC, datetime, timedelta

lazy from meme_scanner.domain.trading import LaunchedCoin, WatchedLaunch
lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.launches import StoredLaunchWatchBook

NOW = datetime(2026, 11, 13, 12, tzinfo=UTC)


def watched(mint: str, age: timedelta, price: float) -> WatchedLaunch:
    return WatchedLaunch(
        LaunchedCoin(mint, mint.upper(), f"GTA {mint}", NOW - age, authorities_revoked=True), price
    )


async def test_watched_launches_come_back_from_the_window_asked_for(database: Database) -> None:
    book = StoredLaunchWatchBook(database)
    young, old = watched("Young", timedelta(hours=2), 0.000_01), watched("Old", timedelta(hours=7), 0.000_02)

    await book.watch(young)
    await book.watch(old)
    await book.watch(young)

    assert await book.watched(NOW - timedelta(hours=6)) == (young,)
