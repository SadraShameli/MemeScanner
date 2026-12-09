lazy import asyncio
lazy import logging
lazy from collections.abc import AsyncGenerator
lazy from contextlib import asynccontextmanager
lazy from dataclasses import dataclass
lazy from datetime import datetime, timedelta
lazy from typing import override

lazy import pytest

lazy from meme_scanner.domain.trading import CurveLaunch, CurveTrade, LaunchedCoin, TradeSide
lazy from meme_scanner.pipeline.launch_stream import LaunchStreamer, SolPrice, StreamParts, TriggerGate
lazy from meme_scanner.pipeline.trader import AutoTrader, LaunchWatch, MomentumScout
lazy from meme_scanner.settings import MomentumSettings, StreamSettings
lazy from meme_scanner.sources.ports import CurveTradeFeed, LaunchFeed, LaunchListener, TradeListener
lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.launches import StoredLaunchWatchBook
lazy from meme_scanner.storage.trades import StoredTradeBook
lazy from tests.builders import GTA_THEME, SOL_USD, TEST_TIMEOUT, Inbox, TradeMarket, forever, settled
lazy from tests.pipeline.test_trader import LAUNCH_USD, PLAN, STAKE_USD, START, Launches, trader_at

SETTINGS = StreamSettings()
CURVE_TOKENS = 1_000_000_000_000_000
LAMPORTS_PER_TOKEN_UNIT = 1_000
TRADE_LAMPORTS = 100_000_000


class SilentLaunches(LaunchFeed):
    @override
    async def run(self, listener: LaunchListener) -> None:
        await forever()


class FollowedTrades(CurveTradeFeed):
    def __init__(self) -> None:
        self.followed: list[frozenset[str]] = []
        self.following = asyncio.Event()

    @override
    async def run(self, listener: TradeListener) -> None:
        await forever()

    @override
    async def follow(self, mints: frozenset[str]) -> None:
        self.followed.append(mints)
        self.following.set()


@dataclass(frozen=True, slots=True)
class Stream:
    streamer: LaunchStreamer
    trader: AutoTrader
    trades: FollowedTrades
    market: TradeMarket


def stream_of(database: Database, clock: list[datetime]) -> Stream:
    market, trades = TradeMarket(), FollowedTrades()
    scout = MomentumScout(
        LaunchWatch(Launches((), {}), StoredLaunchWatchBook(database)),
        GTA_THEME,
        MomentumSettings(),
        STAKE_USD,
    )
    trader = trader_at(database, market, Inbox(), clock, scout)
    parts = StreamParts(SilentLaunches(), trades, trader, scout, SolPrice(market, SETTINGS.sol_price_max_age))
    return Stream(
        LaunchStreamer(parts, PLAN.momentum_entry, SETTINGS, lambda: clock[0]), trader, trades, market
    )


@asynccontextmanager
async def streaming(stream: Stream) -> AsyncGenerator[None]:
    stop = asyncio.Event()
    task = asyncio.create_task(stream.streamer.run_until(stop))
    await settled(task, stream.trades.following)
    try:
        yield
    finally:
        stop.set()
        async with asyncio.timeout(TEST_TIMEOUT):
            await task


def curve_launch(mint: str, name: str) -> CurveLaunch:
    coin = LaunchedCoin(mint, mint.upper(), name, START, authorities_revoked=True)
    return CurveLaunch(coin, creator_sol=0.5, creator_tokens=5_000_000.0, curve_sol=30.5, curve_tokens=1.0e9)


def trade_at(mint: str, price_usd: float, at: datetime = START) -> CurveTrade:
    virtual_sol = round(price_usd / SOL_USD * CURVE_TOKENS * LAMPORTS_PER_TOKEN_UNIT)
    return CurveTrade(
        mint, at, TradeSide.BUY, lamports=TRADE_LAMPORTS, virtual_sol=virtual_sol, virtual_tokens=CURVE_TOKENS
    )


async def test_a_themed_launch_is_watched_and_its_trades_followed_while_another_is_ignored(
    database: Database,
) -> None:
    stream = stream_of(database, [START])
    gta, cat = curve_launch("Vice", "GTA Vice"), curve_launch("Cat", "Just a cat")

    async with streaming(stream):
        await stream.streamer.launched(gta)
        await stream.streamer.launched(cat)

    (watched,) = await StoredLaunchWatchBook(database).watched(START - timedelta(hours=1))
    assert watched.coin == gta.coin
    assert watched.launch_price_usd == pytest.approx(LAUNCH_USD)
    assert stream.trades.followed[-1] == frozenset({"Vice"})


async def test_the_first_trade_at_5x_buys_the_launch_once(
    database: Database, caplog: pytest.LogCaptureFixture
) -> None:
    stream = stream_of(database, [START])
    stream.market.usd["Vice"] = 5.2 * LAUNCH_USD

    with caplog.at_level(logging.INFO):
        async with streaming(stream):
            await stream.streamer.launched(curve_launch("Vice", "GTA Vice"))
            for multiple in (2.0, 4.9, 5.2, 6.0, 7.0):
                await stream.streamer.traded(trade_at("Vice", multiple * LAUNCH_USD))

    fills = await StoredTradeBook(database, live=False).fills()
    assert [(f.mint, f.side) for f in fills] == [("Vice", TradeSide.BUY)]
    assert "VICE (Vice) reached 5.2x its launch price" in caplog.text
    assert "6.0x" not in caplog.text
    assert stream.trades.followed[-1] == frozenset()


async def test_a_launch_restored_from_the_book_is_followed_and_bought_from_its_trades(
    database: Database,
) -> None:
    gta = curve_launch("Vice", "GTA Vice")
    await StoredLaunchWatchBook(database).watch(gta.watched(SOL_USD))
    stream = stream_of(database, [START + timedelta(hours=1)])

    async with streaming(stream):
        assert stream.trades.followed[0] == frozenset({"Vice"})
        await stream.streamer.traded(trade_at("Vice", 6 * LAUNCH_USD))
        await stream.streamer.traded(trade_at("Unwatched", 60 * LAUNCH_USD))

    assert [f.mint for f in await StoredTradeBook(database, live=False).fills()] == ["Vice"]


async def test_no_launch_is_taken_from_the_stream_after_the_momentum_cutoff(database: Database) -> None:
    stream = stream_of(database, [PLAN.momentum_entry.buy_until])

    async with streaming(stream):
        await stream.streamer.launched(curve_launch("Vice", "GTA Vice"))
        await stream.streamer.traded(trade_at("Vice", 9 * LAUNCH_USD))

    assert await StoredLaunchWatchBook(database).watched(START) == ()
    assert await StoredTradeBook(database, live=False).fills() == ()


def test_a_refused_trigger_waits_before_it_is_tried_again_and_one_in_flight_is_never_doubled() -> None:
    gate = TriggerGate(timedelta(seconds=20))

    first = gate.admit("Vice", START)
    gate.start("Vice")
    doubled = gate.admit("Vice", START)
    gate.finish("Vice", START, bought=False)
    soon = gate.admit("Vice", START + timedelta(seconds=19))
    later = gate.admit("Vice", START + timedelta(seconds=20))
    gate.start("Vice")
    gate.finish("Vice", START + timedelta(seconds=20), bought=True)
    after_buy = gate.admit("Vice", START + timedelta(hours=1))

    assert (first, doubled, soon, later, after_buy) == (True, False, False, True, False)
