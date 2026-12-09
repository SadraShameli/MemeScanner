lazy import asyncio
lazy import logging
lazy from collections.abc import Callable
lazy from dataclasses import dataclass
lazy from datetime import datetime, timedelta
lazy from typing import override

lazy from meme_scanner.domain.trading import Currency, CurveLaunch, CurveTrade, LaunchEntry, WatchedLaunch
lazy from meme_scanner.pipeline.trader import AutoTrader, MomentumScout, PriceUnavailableError
lazy from meme_scanner.settings import StreamSettings
lazy from meme_scanner.sources.http import HttpGatewayError
lazy from meme_scanner.sources.ports import (
    CurveTradeFeed,
    LaunchFeed,
    LaunchListener,
    SwapVenue,
    TradeListener,
)

logger = logging.getLogger(__name__)

PRICE_ERRORS = (HttpGatewayError, PriceUnavailableError)


@dataclass(frozen=True, slots=True)
class _SolQuote:
    usd: float
    at: datetime


class SolPrice:
    def __init__(self, venue: SwapVenue, max_age: timedelta) -> None:
        self._venue = venue
        self._max_age = max_age
        self._last: _SolQuote | None = None

    async def usd(self, now: datetime) -> float:
        last = self._last
        if last is not None and now - last.at < self._max_age:
            return last.usd
        price = (await self._venue.prices((Currency.SOL,))).get(Currency.SOL)
        if price is None:
            raise PriceUnavailableError(Currency.SOL)
        self._last = _SolQuote(price.usd, now)
        return price.usd


class TriggerGate:
    def __init__(self, retry_after: timedelta) -> None:
        self._retry_after = retry_after
        self._busy: set[str] = set()
        self._bought: set[str] = set()
        self._retry_at: dict[str, datetime] = {}

    def admit(self, mint: str, now: datetime) -> bool:
        if mint in self._busy or mint in self._bought:
            return False
        retry = self._retry_at.get(mint)
        return retry is None or now >= retry

    def start(self, mint: str) -> None:
        self._busy.add(mint)

    def finish(self, mint: str, now: datetime, *, bought: bool) -> None:
        self._busy.discard(mint)
        if bought:
            self._bought.add(mint)
            self._retry_at.pop(mint, None)
        else:
            self._retry_at[mint] = now + self._retry_after

    def keep(self, mints: frozenset[str]) -> None:
        self._retry_at = {m: at for m, at in self._retry_at.items() if m in mints}


@dataclass(frozen=True, slots=True)
class Trigger:
    launch: WatchedLaunch
    price_usd: float
    sol_usd: float
    traded_at: datetime


@dataclass(frozen=True, slots=True)
class StreamParts:
    launches: LaunchFeed
    trades: CurveTradeFeed
    trader: AutoTrader
    scout: MomentumScout
    sol: SolPrice


type StreamEvent = CurveLaunch | CurveTrade


class LaunchStreamer(LaunchListener, TradeListener):
    def __init__(
        self, parts: StreamParts, entry: LaunchEntry, settings: StreamSettings, clock: Callable[[], datetime]
    ) -> None:
        self._launches = parts.launches
        self._trades = parts.trades
        self._trader = parts.trader
        self._scout = parts.scout
        self._sol = parts.sol
        self._entry = entry
        self._settings = settings
        self._clock = clock
        self._gate = TriggerGate(settings.retry_after)
        self._waiting: dict[str, WatchedLaunch] = {}
        self._events: asyncio.Queue[StreamEvent] = asyncio.Queue()
        self._triggers: asyncio.Queue[Trigger] = asyncio.Queue()

    async def run_until(self, stop: asyncio.Event) -> None:
        logger.info("launch stream on: new coins from PumpPortal, their trades from the Solana node")
        async with asyncio.TaskGroup() as group:
            feeds = (group.create_task(self._launches.run(self)), group.create_task(self._trades.run(self)))
            group.create_task(self._keep_following(stop))
            group.create_task(self._handle_events())
            group.create_task(self._buy_triggers())
            await stop.wait()
            for feed in feeds:
                feed.cancel()
            self._events.shutdown()

    @override
    async def launched(self, launch: CurveLaunch) -> None:
        self._events.put_nowait(launch)

    @override
    async def traded(self, trade: CurveTrade) -> None:
        self._events.put_nowait(trade)

    async def _handle_events(self) -> None:
        while True:
            try:
                event = await self._events.get()
            except asyncio.QueueShutDown:
                self._triggers.shutdown()
                return
            match event:
                case CurveLaunch():
                    await self._adopt(event)
                case CurveTrade():
                    await self._check(event)

    async def _adopt(self, launch: CurveLaunch) -> None:
        now = self._clock()
        coin = launch.coin
        if not self._entry.open(now) or not await self._scout.wants(coin, now):
            return
        try:
            sol_usd = await self._sol.usd(now)
        except PRICE_ERRORS as error:
            logger.warning("themed launch %s not watched from the stream: %s", coin.symbol, error)
            return
        watched = launch.watched(sol_usd)
        await self._scout.watch(watched)
        logger.info(
            "themed launch %s (%s, %s) seen on the stream at a launch price of $%.4g; following its trades",
            coin.symbol,
            coin.name,
            coin.mint,
            watched.launch_price_usd,
        )
        await self._follow()

    async def _check(self, trade: CurveTrade) -> None:
        launch = self._waiting.get(trade.mint)
        now = self._clock()
        if launch is None or not self._gate.admit(trade.mint, now):
            return
        try:
            sol_usd = await self._sol.usd(now)
        except PRICE_ERRORS as error:
            logger.warning("trade in %s not priced: %s", launch.coin.symbol, error)
            return
        price_usd = trade.price_sol * sol_usd
        if not self._entry.triggered(launch, price_usd):
            return
        logger.info(
            "%s (%s) reached %.1fx its launch price on a %.3f SOL %s %.1fs after it landed on chain; buying",
            launch.coin.symbol,
            launch.coin.mint,
            launch.multiple(price_usd),
            trade.sol,
            trade.side,
            trade.lag(now).total_seconds(),
        )
        self._gate.start(trade.mint)
        self._triggers.put_nowait(Trigger(launch, price_usd, sol_usd, trade.at))

    async def _buy_triggers(self) -> None:
        while True:
            try:
                trigger = await self._triggers.get()
            except asyncio.QueueShutDown:
                return
            await self._buy(trigger)

    async def _buy(self, trigger: Trigger) -> None:
        launch = trigger.launch
        fill = await self._trader.buy_launch(launch, trigger.price_usd, trigger.sol_usd)
        self._gate.finish(launch.coin.mint, self._clock(), bought=fill is not None)
        if fill is not None:
            logger.info(
                "%s bought %.1fs after the trade that reached the entry",
                launch.coin.symbol,
                (fill.at - trigger.traded_at).total_seconds(),
            )
        await self._follow()

    async def _keep_following(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            await self._follow()
            try:
                await asyncio.wait_for(stop.wait(), timeout=self._settings.follow_every.total_seconds())
            except TimeoutError:
                continue

    async def _follow(self) -> None:
        self._waiting = {w.coin.mint: w for w in await self._trader.awaiting_entry()}
        mints = frozenset(self._waiting)
        self._gate.keep(mints)
        await self._trades.follow(mints)
