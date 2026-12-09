lazy from collections.abc import Mapping, Sequence
lazy from dataclasses import dataclass, replace
lazy from datetime import datetime, timedelta
lazy from enum import StrEnum

lazy from meme_scanner.domain.trading import Currency, TradeFill, TradeSide

LANDED_SHARE = 0.99
EMA_WARMUP_SPANS = 3
MINUTES_PER_HOUR = 60


class RoundOutcome(StrEnum):
    FUNDING = "funding"
    FUNDED = "funded"
    DONE = "done"
    SKIPPED = "skipped"
    MISSED = "missed"

    @property
    def label(self) -> str:
        match self:
            case RoundOutcome.FUNDING:
                return "funding: waiting for the USDC to SOL swap to settle"
            case RoundOutcome.FUNDED:
                return "funded, buying"
            case RoundOutcome.DONE:
                return "done"
            case RoundOutcome.SKIPPED:
                return "skipped: every coin rose too much in a day, the money stays USDC"
            case RoundOutcome.MISSED:
                return "missed: too late to start, the money stays USDC"

    @property
    def is_open(self) -> bool:
        return self in {RoundOutcome.FUNDING, RoundOutcome.FUNDED}


@dataclass(frozen=True, slots=True)
class BasketCoin:
    address: str
    symbol: str
    weight: float


@dataclass(frozen=True, slots=True)
class BasketOrder:
    mint: str
    symbol: str
    sol: float


@dataclass(frozen=True, slots=True)
class BasketRound:
    at: datetime
    outcome: RoundOutcome
    funded_usd: float = 0.0
    sol: float = 0.0
    funded_at: datetime | None = None
    orders: tuple[BasketOrder, ...] = ()
    usdc_before: int | None = None

    def pending(self, fills: Sequence[TradeFill]) -> tuple[BasketOrder, ...]:
        start = self.funded_at
        if start is None:
            return self.orders
        bought = {f.mint for f in fills if f.side is TradeSide.BUY and f.at >= start}
        return tuple(o for o in self.orders if o.mint not in bought)

    def closed(self) -> BasketRound:
        return replace(self, outcome=RoundOutcome.DONE)

    def funded(self, sol: float, at: datetime) -> BasketRound:
        scale = sol / self.sol if self.sol > 0 else 0.0
        orders = tuple(replace(o, sol=o.sol * scale) for o in self.orders)
        return replace(self, outcome=RoundOutcome.FUNDED, sol=sol, funded_at=at, orders=orders)

    def awaiting(self, now: datetime, grace: timedelta) -> bool:
        return self.funded_at is not None and now < self.funded_at + grace

    def landed(self, usdc_now: int | None) -> bool:
        if usdc_now is None or self.usdc_before is None:
            return False
        return usdc_now <= self.usdc_before - Currency.USDC.raw(self.funded_usd * LANDED_SHARE)

    def abandoned(self) -> BasketRound:
        return replace(
            self, outcome=RoundOutcome.MISSED, funded_usd=0.0, sol=0.0, orders=(), usdc_before=None
        )


class BarSize(StrEnum):
    MINUTE = "1m"
    QUARTER_HOUR = "15m"
    HOUR = "1h"

    @property
    def minutes(self) -> int:
        match self:
            case BarSize.MINUTE:
                return 1
            case BarSize.QUARTER_HOUR:
                return 15
            case BarSize.HOUR:
                return 60

    def bars(self, hours: int) -> int:
        return hours * MINUTES_PER_HOUR // self.minutes


@dataclass(frozen=True, slots=True)
class PriceBar:
    close: float
    volume: float


@dataclass(frozen=True, slots=True)
class DipRule:
    ema_hours: int
    below_ema: float
    volume_hours: int
    volume_ratio: float
    until: datetime
    bar: BarSize = BarSize.HOUR

    @property
    def history_bars(self) -> int:
        return self.bar.bars(self.ema_hours) * EMA_WARMUP_SPANS

    def waiting(self, now: datetime) -> bool:
        return now < self.until

    def dipping(self, bars: Sequence[PriceBar], live_price: float | None = None) -> bool:
        span = self.bar.bars(self.ema_hours)
        if len(bars) < span:
            return False
        if live_price is not None:
            bars = (*bars[:-1], replace(bars[-1], close=live_price))
        smoothing = 2 / (span + 1)
        average = bars[0].close
        for bar in bars[1:]:
            average += smoothing * (bar.close - average)
        recent = [b.volume for b in bars[-self.bar.bars(self.volume_hours) :]]
        window = [b.volume for b in bars[-span:]]
        volume_rising = sum(recent) / len(recent) >= self.volume_ratio * sum(window) / len(window)
        return bars[-1].close <= average * (1 - self.below_ema) and volume_rising

    def describe(self) -> str:
        dip = f"{self.below_ema:.0%} below its {self.ema_hours}h average on {self.bar.value} bars"
        if self.volume_ratio <= 0:
            return dip
        volume = f"{self.volume_hours}h volume at least {self.volume_ratio:g}x its {self.ema_hours}h average"
        return f"{dip} with {volume}"


@dataclass(frozen=True, slots=True)
class Basket:
    budget_usd: float
    rounds: tuple[datetime, ...]
    coins: tuple[BasketCoin, ...]
    entries: tuple[DipRule, ...] = ()

    def overdue(self, current: BasketRound, now: datetime, late_after: timedelta) -> bool:
        start = current.funded_at
        if start is None:
            return False
        return now >= max((start, *(r.until for r in self.entries))) + late_after

    def waiting(self, now: datetime) -> tuple[DipRule, ...]:
        return tuple(r for r in self.entries if r.waiting(now))

    def describe(self) -> str:
        total = sum(c.weight for c in self.coins)
        split = ", ".join(f"{c.symbol} {c.weight / total:.0%}" for c in self.coins)
        rounds = f"${self.budget_usd:,.0f} over {len(self.rounds)} rounds into {split}"
        if not self.entries:
            return rounds
        rules = " or ".join(r.describe() for r in self.entries)
        last = max(r.until for r in self.entries)
        return f"{rounds}; each coin is bought once it is {rules}, the rest at {last:%a %H:%M} UTC"

    def share_usd(self, recorded: Sequence[BasketRound]) -> float:
        left = self.budget_usd - sum(r.funded_usd for r in recorded)
        return left / (len(self.rounds) - len(recorded))

    def kept(self, changes_pct: Mapping[str, float], max_change_pct: float) -> tuple[BasketCoin, ...]:
        return tuple(
            c
            for c in self.coins
            if (change := changes_pct.get(c.address)) is None or change <= max_change_pct
        )

    def skipped(self, orders: Sequence[BasketOrder]) -> tuple[BasketCoin, ...]:
        chosen = {o.mint for o in orders}
        return tuple(c for c in self.coins if c.address not in chosen)

    def orders(self, coins: Sequence[BasketCoin], sol: float) -> tuple[BasketOrder, ...]:
        total = sum(c.weight for c in coins)
        return tuple(BasketOrder(c.address, c.symbol, sol * c.weight / total) for c in coins)

    def finished(self, recorded: Sequence[BasketRound]) -> bool:
        closed = {r.at for r in recorded if not r.outcome.is_open}
        return all(at in closed for at in self.rounds)
