lazy import asyncio
lazy import logging
lazy import math
lazy from collections.abc import Callable, Sequence
lazy from dataclasses import dataclass, replace
lazy from datetime import datetime

lazy from meme_scanner.domain.theme import Theme
lazy from meme_scanner.domain.trading import (
    MOMENT_FORMAT,
    Currency,
    EmptyQuoteError,
    ExitReason,
    Holding,
    LaunchedCoin,
    PlannedExit,
    Quote,
    Strategy,
    SwapPace,
    TokenPrice,
    TradeFill,
    TradePlan,
    TradeSide,
    WatchedLaunch,
)
lazy from meme_scanner.notify.ports import Notifier, NotifierError
lazy from meme_scanner.settings import MomentumSettings, TradeSettings
lazy from meme_scanner.sources.http import HttpGatewayError
lazy from meme_scanner.sources.ports import LaunchSource, SwapVenue, TradeWallet
lazy from meme_scanner.storage.ports import LaunchWatchBook, TradeBook

logger = logging.getLogger(__name__)

LIVE_MODE = "LIVE"
PAPER_MODE = "PAPER"
COIN_PAGE = "https://dexscreener.com/solana/"
TRANSACTION_PAGE = "https://solscan.io/tx/"


class PriceImpactTooHighError(Exception):
    def __init__(self, impact: float, limit: float) -> None:
        super().__init__(f"price impact {impact:.1%} is above the {limit:.1%} limit; trade a smaller amount")


class PriceUnavailableError(Exception):
    def __init__(self, mint: str) -> None:
        super().__init__(f"no price for {mint}; it may not be tradable on Jupiter")


class NotHeldError(Exception):
    def __init__(self, mint: str) -> None:
        super().__init__(f"{mint} is not held in this book")


SWAP_ERRORS = (HttpGatewayError, EmptyQuoteError)
BUY_ERRORS = (*SWAP_ERRORS, PriceImpactTooHighError, PriceUnavailableError)


class TradeMessenger:
    def __init__(self, notifier: Notifier, *, live: bool) -> None:
        self._notifier = notifier
        self._live = live

    @property
    def mode(self) -> str:
        return LIVE_MODE if self._live else PAPER_MODE

    async def say(self, text: str, signature: str | None = None, mint: str | None = None) -> None:
        coin = "" if mint is None else f"\n{COIN_PAGE}{mint}"
        transaction = "" if signature is None else f"\n{TRANSACTION_PAGE}{signature}"
        message = f"{self.mode} {text}{coin}{transaction}"
        logger.info("%s", message)
        try:
            await self._notifier.send(message)
        except NotifierError:
            logger.exception("trade message not delivered")


@dataclass(frozen=True, slots=True)
class LaunchWatch:
    source: LaunchSource
    book: LaunchWatchBook


class MomentumScout:
    def __init__(self, watch: LaunchWatch, theme: Theme, settings: MomentumSettings, usd: float) -> None:
        self._source = watch.source
        self._book = watch.book
        self._theme = theme
        self._matcher = theme.matcher()
        self._settings = settings
        self.usd = usd
        self._watched: dict[str, WatchedLaunch] = {}
        self._restored = False

    async def discover(self, now: datetime) -> tuple[WatchedLaunch, ...]:
        await self._restore(now)
        self._watched = {m: w for m, w in self._watched.items() if self._in_watch(w, now)}
        for coin in await self._source.search(self._theme.queries):
            if not self._wanted(coin, now):
                continue
            try:
                first = await self._source.launch_price(coin)
            except HttpGatewayError as error:
                logger.warning("launch price of %s unknown this cycle: %s", coin.symbol, error)
                continue
            if first is not None:
                await self.watch(WatchedLaunch(coin, first))
        return await self.watching(now)

    async def wants(self, coin: LaunchedCoin, now: datetime) -> bool:
        await self._restore(now)
        return self._wanted(coin, now)

    async def watch(self, launch: WatchedLaunch) -> None:
        self._watched[launch.coin.mint] = launch
        await self._book.watch(launch)

    async def watching(self, now: datetime) -> tuple[WatchedLaunch, ...]:
        await self._restore(now)
        return tuple(w for w in self._watched.values() if self._in_watch(w, now))

    async def _restore(self, now: datetime) -> None:
        if self._restored:
            return
        for launch in await self._book.watched(now - self._settings.watch_for):
            self._watched.setdefault(launch.coin.mint, launch)
        self._restored = True

    def affordable(self, staked_usd: float) -> bool:
        return staked_usd + self.usd <= self._settings.max_open_usd

    def _wanted(self, coin: LaunchedCoin, now: datetime) -> bool:
        young = coin.age(now) <= self._settings.found_within
        if coin.mint in self._watched or not young or not coin.authorities_revoked:
            return False
        return self._matcher.matches(coin.name, coin.symbol)

    def _in_watch(self, launch: WatchedLaunch, now: datetime) -> bool:
        return launch.coin.age(now) <= self._settings.watch_for


@dataclass(frozen=True, slots=True)
class LaunchOffer:
    launch: WatchedLaunch
    price_usd: float


@dataclass(frozen=True, slots=True)
class TradeParts:
    venue: SwapVenue
    wallet: TradeWallet
    book: TradeBook
    messenger: TradeMessenger
    scout: MomentumScout | None = None


@dataclass(frozen=True, slots=True)
class HoldingView:
    holding: Holding
    price: TokenPrice | None

    @property
    def gain(self) -> float | None:
        return self.holding.gain(self.price.usd) if self.price is not None else None


class TradeLedger:
    def __init__(self, venue: SwapVenue, book: TradeBook) -> None:
        self._venue = venue
        self._book = book

    async def views(self) -> tuple[HoldingView, ...]:
        holdings = await self._book.holdings()
        prices = await self._venue.prices(tuple(h.mint for h in holdings)) if holdings else {}
        return tuple(HoldingView(h, prices.get(h.mint)) for h in holdings)

    async def fills(self) -> tuple[TradeFill, ...]:
        return await self._book.fills()


class AutoTrader:
    def __init__(
        self, parts: TradeParts, plan: TradePlan, settings: TradeSettings, clock: Callable[[], datetime]
    ) -> None:
        self._venue = parts.venue
        self._wallet = parts.wallet
        self._book = parts.book
        self._messenger = parts.messenger
        self._scout = parts.scout
        self._plan = plan
        self._settings = settings
        self._clock = clock
        self._failed_sells: dict[str, int] = {}
        self._slow_sells: set[str] = set()
        self._momentum = asyncio.Lock()

    async def buy(
        self, mint: str, symbol: str, sol: float, strategy: Strategy = Strategy.RELEASE_RUN
    ) -> TradeFill:
        limit = self._plan.rules(strategy).max_price_impact
        prices = await self._venue.prices((mint, Currency.SOL))
        if mint not in prices or Currency.SOL not in prices:
            raise PriceUnavailableError(mint)
        quote = await self._venue.quote(
            Currency.SOL,
            mint,
            Currency.SOL.raw(sol),
            slippage_bps=self._settings.slippage_bps_for(SwapPace.NOW),
        )
        if quote.price_impact > limit:
            raise PriceImpactTooHighError(quote.price_impact, limit)
        settled = await self._wallet.settle(quote)
        now = self._clock()
        decimals = prices[mint].decimals
        bought = settled.received / 10**decimals
        entry = sol * prices[Currency.SOL].usd / bought
        held = {h.mint: h for h in await self._book.holdings()}.get(mint)
        holding = Holding(
            mint=mint,
            symbol=symbol,
            decimals=decimals,
            tokens=settled.received,
            sol_spent=sol,
            entry_price_usd=entry,
            opened_at=now,
            took_profit=False,
            live=self._wallet.live,
            strategy=strategy,
        )
        if held is not None:
            total = held.tokens + settled.received
            holding = replace(
                held,
                symbol=symbol,
                decimals=decimals,
                tokens=total,
                sol_spent=held.sol_spent + sol,
                entry_price_usd=(held.entry_price_usd * held.tokens + entry * settled.received) / total,
            )
        fill = TradeFill(
            now, mint, symbol, TradeSide.BUY, sol, settled.received, None, settled.signature, holding.live
        )
        await self._book.record(fill, holding)
        await self._messenger.say(
            f"BUY {symbol} ({strategy.label}): {sol:.3f} SOL for {bought:,.0f} tokens at ${entry:.6g}"
            f"{settled.note}",
            fill.signature,
            mint,
        )
        return fill

    async def sell(self, mint: str) -> TradeFill:
        held = {h.mint: h for h in await self._book.holdings()}.get(mint)
        if held is None:
            raise NotHeldError(mint)
        prices = await self._venue.prices((mint,))
        return await self._sell(held, PlannedExit(ExitReason.MANUAL, 1.0), prices.get(mint), SwapPace.NOW)

    async def step(self) -> tuple[TradeFill, ...]:
        holdings = await self._book.holdings()
        if not holdings:
            return ()
        prices = await self._venue.prices(tuple(h.mint for h in holdings))
        now = self._clock()
        fills: list[TradeFill] = []
        for holding in holdings:
            price = prices.get(holding.mint)
            review = holding.review(
                price.usd if price is not None else None, now, self._plan.rules(holding.strategy)
            )
            planned = review.planned
            if planned is None:
                if review.holding != holding:
                    await self._book.track(review.holding)
                if price is None:
                    logger.warning("no price for %s this cycle", holding.symbol)
                continue
            pace = self._pace(holding, planned, now)
            try:
                fills.append(await self._sell(review.holding, planned, price, pace))
            except SWAP_ERRORS as error:
                written_off = await self._sale_failed(holding, planned, price, pace, error)
                if written_off is not None:
                    fills.append(written_off)
            else:
                self._failed_sells.pop(holding.mint, None)
        return tuple(fills)

    async def _sale_failed(
        self,
        holding: Holding,
        planned: PlannedExit,
        price: TokenPrice | None,
        pace: SwapPace,
        error: HttpGatewayError | EmptyQuoteError,
    ) -> TradeFill | None:
        if pace is SwapPace.PATIENT:
            await self._slice_failed(holding, planned, error)
            return None
        failures = self._failed_sells.get(holding.mint, 0) + 1
        limit = self._settings.sell_failures_before_write_off
        if (price is None or failures >= limit) and not await self._still_in_wallet(holding.mint):
            self._failed_sells.pop(holding.mint, None)
            return await self._write_off(holding)
        self._failed_sells[holding.mint] = failures
        logger.warning("could not sell %s (attempt %d of %d): %s", holding.symbol, failures, limit, error)
        if failures == 1:
            await self._messenger.say(
                f"could not sell {holding.symbol} ({planned.reason.label}): {error}; retrying every "
                f"cycle, written off after {limit} failed attempts only once the wallet holds none of it",
                mint=holding.mint,
            )
        if failures == limit:
            await self._messenger.say(
                f"still could not sell {holding.symbol} after {limit} attempts; not written off because "
                "the wallet still holds it; retrying every cycle",
                mint=holding.mint,
            )
        return None

    async def _still_in_wallet(self, mint: str) -> bool:
        held = await self._wallet.token_balance(mint)
        return held is not None and held > 0

    def _patient_until(self, holding: Holding) -> datetime:
        return self._plan.rules(holding.strategy).exit_by + self._settings.patience

    def _pace(self, holding: Holding, planned: PlannedExit, now: datetime) -> SwapPace:
        if planned.reason.patient and now < self._patient_until(holding):
            return SwapPace.PATIENT
        return SwapPace.NOW

    async def _slice_failed(
        self, holding: Holding, planned: PlannedExit, error: HttpGatewayError | EmptyQuoteError
    ) -> None:
        logger.warning("could not sell a slice of %s this cycle: %s", holding.symbol, error)
        if holding.mint in self._slow_sells:
            return
        self._slow_sells.add(holding.mint)
        until = self._patient_until(holding)
        await self._messenger.say(
            f"could not sell a slice of {holding.symbol} ({planned.reason.label}): {error}; retrying every "
            f"cycle, and whatever is left sells in one swap at {until:{MOMENT_FORMAT}}",
            mint=holding.mint,
        )

    async def _write_off(self, holding: Holding) -> TradeFill:
        reason = ExitReason.WRITTEN_OFF
        fill = TradeFill(
            self._clock(),
            holding.mint,
            holding.symbol,
            TradeSide.SELL,
            0.0,
            holding.tokens,
            reason,
            None,
            holding.live,
        )
        await self._book.record(fill, None)
        await self._messenger.say(f"WRITE OFF {holding.symbol}: {reason.label}", mint=holding.mint)
        return fill

    async def discover_launches(self) -> tuple[WatchedLaunch, ...]:
        scout = self._scout
        now = self._clock()
        if scout is None or not self._plan.momentum_entry.open(now):
            return ()
        return await scout.discover(now)

    async def awaiting_entry(self) -> tuple[WatchedLaunch, ...]:
        scout = self._scout
        now = self._clock()
        if scout is None or not self._plan.momentum_entry.open(now):
            return ()
        seen = {f.mint for f in await self._book.fills()}
        return tuple(w for w in await scout.watching(now) if w.coin.mint not in seen)

    async def buy_launches(self) -> tuple[TradeFill, ...]:
        scout = self._scout
        if scout is None:
            return ()
        async with self._momentum:
            waiting = await self.awaiting_entry()
            if not waiting:
                return ()
            prices = await self._venue.prices((*(w.coin.mint for w in waiting), Currency.SOL))
            sol_price = prices.get(Currency.SOL)
            if sol_price is None:
                logger.warning("no SOL price this cycle; no launch bought")
                return ()
            offers = tuple(
                LaunchOffer(w, price.usd) for w in waiting if (price := prices.get(w.coin.mint)) is not None
            )
            return await self._buy_offers(scout, offers, sol_price.usd)

    async def buy_launch(self, launch: WatchedLaunch, price_usd: float, sol_usd: float) -> TradeFill | None:
        scout = self._scout
        if scout is None:
            return None
        async with self._momentum:
            if launch.coin.mint not in {w.coin.mint for w in await self.awaiting_entry()}:
                return None
            fills = await self._buy_offers(scout, (LaunchOffer(launch, price_usd),), sol_usd)
        return fills[0] if fills else None

    async def _buy_offers(
        self, scout: MomentumScout, offers: Sequence[LaunchOffer], sol_usd: float
    ) -> tuple[TradeFill, ...]:
        entry = self._plan.momentum_entry
        held = await self._book.holdings()
        staked = sum(h.stake_usd for h in held if h.strategy is Strategy.MOMENTUM)
        fills: list[TradeFill] = []
        for offer in offers:
            launch = offer.launch
            if not entry.triggered(launch, offer.price_usd):
                continue
            if not scout.affordable(staked):
                logger.warning("launch %s not bought: open stakes at the cap", launch.coin.symbol)
                break
            try:
                fill = await self.buy(
                    launch.coin.mint, launch.coin.symbol, scout.usd / sol_usd, Strategy.MOMENTUM
                )
            except BUY_ERRORS as error:
                logger.warning("launch %s not bought: %s", launch.coin.symbol, error)
                continue
            fills.append(fill)
            staked += scout.usd
        return tuple(fills)

    async def run_until(self, stop: asyncio.Event) -> None:
        plan = (
            f"buying theme launches with ${self._scout.usd:,.0f} each. {self._plan.describe()}"
            if self._scout is not None
            else f"not buying launches. {self._plan.describe_release()}"
        )
        await self._messenger.say(f"trader started, {plan}")
        cycle = 0
        while not stop.is_set():
            try:
                await self.step()
                if cycle % self._settings.momentum.discover_every == 0:
                    await self.discover_launches()
                await self.buy_launches()
            except HttpGatewayError:
                logger.exception("trade cycle failed; retrying after the interval")
            cycle += 1
            try:
                await asyncio.wait_for(stop.wait(), timeout=self._settings.interval.total_seconds())
            except TimeoutError:
                continue

    async def _sell(
        self, holding: Holding, planned: PlannedExit, price: TokenPrice | None, pace: SwapPace
    ) -> TradeFill:
        available = await self._wallet.available(holding.mint, holding.tokens)
        wanted = min(holding.amount_for(planned.share), available)
        quote = await self._quote_sale(holding.mint, wanted, pace)
        amount = quote.in_amount
        closes = amount >= available
        settled = await self._wallet.settle(quote)
        sol = Currency.SOL.amount(settled.received)
        fill = TradeFill(
            self._clock(),
            holding.mint,
            holding.symbol,
            TradeSide.SELL,
            sol,
            amount,
            planned.reason,
            settled.signature,
            holding.live,
        )
        await self._book.record(fill, None if closes else holding.after_sale(amount, planned.reason))
        gain = f", {holding.gain(price.usd):+.0%} vs entry" if price is not None else ""
        why = planned.reason.label
        await self._messenger.say(
            f"SELL {amount / holding.tokens:.0%} of {holding.symbol} ({why}): {sol:.3f} SOL back{gain}"
            f"{settled.note}",
            fill.signature,
            holding.mint,
        )
        return fill

    async def _quote_sale(self, mint: str, wanted: int, pace: SwapPace) -> Quote:
        cap = self._settings.slippage_bps_for(pace)
        whole = await self._venue.quote(mint, Currency.SOL, wanted, slippage_bps=cap)
        probe_amount = int(wanted * self._settings.slice_probe_share)
        if pace is SwapPace.NOW or probe_amount <= 0:
            return whole
        try:
            probe = await self._venue.quote(mint, Currency.SOL, probe_amount, slippage_bps=cap)
        except EmptyQuoteError:
            logger.info("a small quote of %s returned nothing; selling the rest as one slice", mint)
            return whole
        impact = 1 - whole.rate / probe.rate
        slices = min(math.ceil(impact / self._settings.slice_impact), self._settings.max_slices)
        if slices <= 1:
            return whole
        return await self._venue.quote(mint, Currency.SOL, wanted // slices, slippage_bps=cap)
