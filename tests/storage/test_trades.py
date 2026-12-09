lazy from dataclasses import replace
lazy from datetime import UTC, datetime, timedelta

lazy from meme_scanner.domain.trading import Holding, TradeFill, TradeSide
lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.trades import StoredTradeBook

OPENED = datetime(2026, 11, 13, tzinfo=UTC)
HELD = Holding("Mint", "GATO", 6, 1_000, 1.0, 0.01, OPENED, took_profit=False, live=False)
TRACKED = replace(HELD, peak_price_usd=0.02, trail_checked_at=OPENED + timedelta(days=2))


def fill(side: TradeSide, tokens: int) -> TradeFill:
    return TradeFill(OPENED, HELD.mint, HELD.symbol, side, 1.0, tokens, None, None, live=False)


async def test_tracking_stores_the_peak_and_check_time_and_nothing_else(database: Database) -> None:
    book = StoredTradeBook(database, live=False)
    await book.record(fill(TradeSide.BUY, 1_000), HELD)
    await book.record(fill(TradeSide.BUY, 500), replace(HELD, tokens=1_500))

    await book.track(TRACKED)

    assert await book.holdings() == (replace(TRACKED, tokens=1_500),)


async def test_tracking_a_holding_sold_meanwhile_does_not_bring_it_back(database: Database) -> None:
    book = StoredTradeBook(database, live=False)
    await book.record(fill(TradeSide.BUY, 1_000), HELD)
    await book.record(fill(TradeSide.SELL, 1_000), None)

    await book.track(TRACKED)

    assert await book.holdings() == ()


async def test_tracking_touches_only_its_own_book(database: Database) -> None:
    await StoredTradeBook(database, live=False).record(fill(TradeSide.BUY, 1_000), HELD)

    await StoredTradeBook(database, live=True).track(TRACKED)

    assert await StoredTradeBook(database, live=False).holdings() == (HELD,)
