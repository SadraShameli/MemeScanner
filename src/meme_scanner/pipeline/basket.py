lazy import asyncio
lazy import logging
lazy from collections.abc import Callable, Sequence
lazy from dataclasses import dataclass, replace
lazy from datetime import datetime

lazy from meme_scanner.domain.basket import Basket, BasketOrder, BasketRound, RoundOutcome
lazy from meme_scanner.domain.trading import MOMENT_FORMAT, Currency, Quote, Strategy
lazy from meme_scanner.pipeline.trader import BUY_ERRORS, SWAP_ERRORS, AutoTrader, TradeMessenger
lazy from meme_scanner.pipeline.treasury import Treasury
lazy from meme_scanner.settings import TradeSettings
lazy from meme_scanner.sources.http import HttpGatewayError
lazy from meme_scanner.sources.ports import DailyChangeSource, PriceBarSource, SpotPriceSource
lazy from meme_scanner.storage.ports import BasketBook, TradeBook

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class BasketParts:
    trader: AutoTrader
    treasury: Treasury
    changes: DailyChangeSource
    bars: PriceBarSource
    spot: SpotPriceSource
    rounds: BasketBook
    trades: TradeBook
    messenger: TradeMessenger


class BasketRunner:
    def __init__(
        self, parts: BasketParts, basket: Basket, settings: TradeSettings, clock: Callable[[], datetime]
    ) -> None:
        self._trader = parts.trader
        self._treasury = parts.treasury
        self._changes = parts.changes
        self._bars = parts.bars
        self._spot = parts.spot
        self._rounds = parts.rounds
        self._trades = parts.trades
        self._messenger = parts.messenger
        self._basket = basket
        self._settings = settings
        self._clock = clock

    async def step(self) -> None:
        now = self._clock()
        recorded = {r.at: r for r in await self._rounds.rounds()}
        for at in self._basket.rounds:
            current = recorded.get(at)
            if current is None:
                if now < at:
                    return
                current = await self._open(at, now, tuple(recorded.values()))
                recorded[at] = current
            if current.outcome is RoundOutcome.FUNDING:
                current = await self._resolve(current, now)
                recorded[at] = current
            if current.outcome is RoundOutcome.FUNDED:
                await self._fill(current, now)

    async def finished(self) -> bool:
        return self._basket.finished(await self._rounds.rounds())

    async def run_until(self, stop: asyncio.Event) -> None:
        await self._messenger.say(f"basket started: {self._basket.describe()}")
        while not stop.is_set() and not await self.finished():
            try:
                await self.step()
            except SWAP_ERRORS:
                logger.exception("basket cycle failed; retrying after the interval")
            try:
                await asyncio.wait_for(stop.wait(), timeout=self._settings.basket.check_every.total_seconds())
            except TimeoutError:
                continue
        if await self.finished():
            await self._messenger.say("basket finished: every round is done, skipped or missed")

    async def _open(self, at: datetime, now: datetime, recorded: Sequence[BasketRound]) -> BasketRound:
        limits = self._settings.basket
        if now > at + limits.late_after:
            return await self._close(BasketRound(at, RoundOutcome.MISSED))
        changes = await self._changes.changes(tuple(c.address for c in self._basket.coins))
        for coin in self._basket.coins:
            if coin.address not in changes:
                logger.warning("no 24h change for %s; bought without the pump check", coin.symbol)
        kept = self._basket.kept(changes, limits.max_change_24h_pct)
        if not kept:
            return await self._close(BasketRound(at, RoundOutcome.SKIPPED))
        share = self._basket.share_usd(recorded)
        before = await self._treasury.usdc()
        quote = await self._treasury.quote(share)
        expected = self._expected_sol(quote)
        funding = BasketRound(
            at=at,
            outcome=RoundOutcome.FUNDING,
            funded_usd=share,
            sol=expected,
            funded_at=self._clock(),
            orders=self._basket.orders(kept, expected),
            usdc_before=before,
        )
        await self._rounds.save(funding)
        return await self._settle(funding, quote)

    async def _settle(self, funding: BasketRound, quote: Quote) -> BasketRound:
        try:
            conversion = await self._treasury.settle(funding.funded_usd, quote)
        except SWAP_ERRORS as error:
            grace = self._settings.basket.funding_grace
            logger.warning("basket funding not settled, the balance decides after %s: %s", grace, error)
            await self._messenger.say(
                f"BASKET round {funding.at:{MOMENT_FORMAT}}: funding swap not confirmed ({error}); "
                "the USDC balance decides whether it landed before anything is swapped again"
            )
            return funding
        return await self._opened(funding.funded(conversion.sol, self._clock()))

    async def _resolve(self, funding: BasketRound, now: datetime) -> BasketRound:
        limits = self._settings.basket
        if funding.awaiting(now, limits.funding_grace):
            return funding
        usdc_now = await self._treasury.usdc()
        if funding.landed(usdc_now):
            return await self._opened(funding.funded(funding.sol, now), "; the funding swap landed late")
        if now > funding.at + limits.late_after:
            return await self._close(funding.abandoned(), "; the funding swap never landed")
        quote = await self._treasury.quote(funding.funded_usd)
        expected = self._expected_sol(quote)
        retry = replace(
            funding.funded(expected, self._clock()),
            outcome=RoundOutcome.FUNDING,
            usdc_before=usdc_now,
        )
        await self._rounds.save(retry)
        return await self._settle(retry, quote)

    async def _opened(self, opened: BasketRound, note: str = "") -> BasketRound:
        await self._rounds.save(opened)
        limits = self._settings.basket
        skipped = [c.symbol for c in self._basket.skipped(opened.orders)]
        if skipped:
            note += f"; skipped {', '.join(skipped)} (up more than {limits.max_change_24h_pct:.0f}% in a day)"
        await self._messenger.say(
            f"BASKET round {opened.at:{MOMENT_FORMAT}}: {opened.funded_usd:,.2f} USDC became "
            f"{opened.sol:.3f} SOL for {', '.join(o.symbol for o in opened.orders)}{note}"
        )
        return opened

    def _expected_sol(self, quote: Quote) -> float:
        return Currency.SOL.amount(quote.out_amount) * (1 - self._settings.slippage)

    async def _fill(self, current: BasketRound, now: datetime) -> None:
        pending = current.pending(await self._trades.fills())
        live = await self._live_prices(pending, now)
        for order in pending:
            if not await self._ready(order, now, live.get(order.mint)):
                continue
            try:
                await self._trader.buy(order.mint, order.symbol, order.sol, Strategy.RELEASE_RUN)
            except BUY_ERRORS as error:
                logger.warning("basket buy of %s failed; retried next cycle: %s", order.symbol, error)
        left = current.pending(await self._trades.fills())
        if not left:
            await self._close(current.closed())
        elif self._basket.overdue(current, now, self._settings.basket.late_after):
            symbols = ", ".join(o.symbol for o in left)
            await self._close(current.closed(), f"; gave up on {symbols}, their SOL stays in the wallet")

    async def _live_prices(self, pending: Sequence[BasketOrder], now: datetime) -> dict[str, float]:
        if not pending or not self._basket.waiting(now):
            return {}
        try:
            return await self._spot.prices(tuple(o.mint for o in pending))
        except HttpGatewayError as error:
            logger.warning("no live prices this second; dips use the last candle: %s", error)
            return {}

    async def _ready(self, order: BasketOrder, now: datetime, live_price: float | None) -> bool:
        waiting = self._basket.waiting(now)
        if not waiting:
            return True
        for rule in waiting:
            try:
                bars = await self._bars.bars(order.mint, rule.bar, rule.history_bars)
            except HttpGatewayError as error:
                logger.warning("no %s bars for %s; dip checked next cycle: %s", rule.bar, order.symbol, error)
                continue
            if rule.dipping(bars, live_price):
                await self._messenger.say(
                    f"BASKET {order.symbol} is {rule.describe()}: buying {order.sol:.3f} SOL"
                )
                return True
        return False

    async def _close(self, closed: BasketRound, note: str = "") -> BasketRound:
        await self._rounds.save(closed)
        await self._messenger.say(f"BASKET round {closed.at:{MOMENT_FORMAT}} {closed.outcome.label}{note}")
        return closed
