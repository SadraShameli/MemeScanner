lazy from dataclasses import dataclass, replace
lazy from datetime import datetime, timedelta
lazy from enum import StrEnum

MOMENT_FORMAT = "%a %d %b %H:%M %Z"
SECONDS_PER_HOUR = 3_600


def hours(span: timedelta) -> str:
    return f"{span.total_seconds() / SECONDS_PER_HOUR:.0f}h"


class Currency(StrEnum):
    SOL = "So11111111111111111111111111111111111111112"
    USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
    JL_USDC = "9BEcn9aPEmhSPbPQeFGjidRiEKki46fVQDyPpSQXPA2D"

    @property
    def decimals(self) -> int:
        match self:
            case Currency.SOL:
                return 9
            case Currency.USDC | Currency.JL_USDC:
                return 6

    @property
    def scale(self) -> float:
        return 10.0**self.decimals

    def raw(self, amount: float) -> int:
        return int(amount * self.scale)

    def amount(self, raw: int) -> float:
        return raw / self.scale


class ExitReason(StrEnum):
    STOP = "stop"
    TAKE_PROFIT = "take_profit"
    TRAILING_STOP = "trailing_stop"
    CRASH = "crash"
    DEADLINE = "deadline"
    HOLD_LIMIT = "hold_limit"
    WRITTEN_OFF = "written_off"
    MANUAL = "manual"

    @property
    def label(self) -> str:
        match self:
            case ExitReason.STOP:
                text = "stop loss hit"
            case ExitReason.TAKE_PROFIT:
                text = "take profit hit"
            case ExitReason.TRAILING_STOP:
                text = "fell too far below its peak at the hourly check"
            case ExitReason.CRASH:
                text = "crashed below its peak"
            case ExitReason.DEADLINE:
                text = "final exit time reached"
            case ExitReason.HOLD_LIMIT:
                text = "held for its full time"
            case ExitReason.WRITTEN_OFF:
                text = "no price and no buyers left, written off at zero"
            case ExitReason.MANUAL:
                text = "sold by hand"
        return text

    @property
    def patient(self) -> bool:
        return self is ExitReason.DEADLINE


class SwapPace(StrEnum):
    PATIENT = "patient"
    NOW = "now"


class Strategy(StrEnum):
    RELEASE_RUN = "release_run"
    MOMENTUM = "momentum"

    @property
    def label(self) -> str:
        match self:
            case Strategy.RELEASE_RUN:
                return "release run-up"
            case Strategy.MOMENTUM:
                return "launch momentum"


@dataclass(frozen=True, slots=True)
class PlannedExit:
    reason: ExitReason
    share: float


@dataclass(frozen=True, slots=True)
class TrailingStop:
    start: datetime
    drop: float
    crash_drop: float
    check_every: timedelta

    def describe(self) -> str:
        return (
            f"from {self.start:{MOMENT_FORMAT}} sell all {self.drop:.0%} below the peak "
            f"(checked every {hours(self.check_every)}) or {self.crash_drop:.0%} below it at any time"
        )

    def active(self, now: datetime) -> bool:
        return now >= self.start

    def review(self, holding: Holding, price_usd: float, now: datetime) -> Review:
        if holding.trail_due(now, self.check_every):
            tracked = holding.tracked(price_usd, now)
            fell = tracked.below_peak(price_usd, self.drop)
            return Review(tracked, PlannedExit(ExitReason.TRAILING_STOP, 1.0) if fell else None)
        crashed = holding.below_peak(price_usd, self.crash_drop)
        return Review(holding, PlannedExit(ExitReason.CRASH, 1.0) if crashed else None)


@dataclass(frozen=True, slots=True)
class TradeRules:
    take_profit_multiple: float | None
    take_profit_share: float
    stop_multiple: float | None
    exit_by: datetime
    max_price_impact: float
    max_hold: timedelta | None = None
    trail: TrailingStop | None = None

    def describe(self) -> str:
        profit = (
            "no take-profit"
            if self.take_profit_multiple is None
            else f"take {self.take_profit_share:.0%} at {self.take_profit_multiple:.2f}x"
        )
        stop = "no stop" if self.stop_multiple is None else f"stop at {self.stop_multiple:.2f}x"
        hold = "" if self.max_hold is None else f", sell after {hours(self.max_hold)}"
        trail = "" if self.trail is None else f"; {self.trail.describe()}"
        return f"{profit}, {stop}{hold}{trail}; everything sold by {self.exit_by:{MOMENT_FORMAT}}"


@dataclass(frozen=True, slots=True)
class LaunchedCoin:
    mint: str
    symbol: str
    name: str
    created_at: datetime
    authorities_revoked: bool

    def age(self, now: datetime) -> timedelta:
        return now - self.created_at


@dataclass(frozen=True, slots=True)
class WatchedLaunch:
    coin: LaunchedCoin
    launch_price_usd: float

    def multiple(self, price_usd: float) -> float:
        return price_usd / self.launch_price_usd


CURVE_TOKEN_DECIMALS = 6


@dataclass(frozen=True, slots=True)
class CurveLaunch:
    coin: LaunchedCoin
    creator_sol: float
    creator_tokens: float
    curve_sol: float
    curve_tokens: float

    @property
    def launch_price_sol(self) -> float:
        if self.creator_tokens > 0:
            return self.creator_sol / self.creator_tokens
        return self.curve_sol / self.curve_tokens

    def watched(self, sol_usd: float) -> WatchedLaunch:
        return WatchedLaunch(self.coin, self.launch_price_sol * sol_usd)


@dataclass(frozen=True, slots=True)
class CurveTrade:
    mint: str
    at: datetime
    side: TradeSide
    lamports: int
    virtual_sol: int
    virtual_tokens: int

    @property
    def price_sol(self) -> float:
        return Currency.SOL.amount(self.virtual_sol) / (self.virtual_tokens / 10.0**CURVE_TOKEN_DECIMALS)

    @property
    def sol(self) -> float:
        return Currency.SOL.amount(self.lamports)

    def lag(self, now: datetime) -> timedelta:
        return now - self.at


@dataclass(frozen=True, slots=True)
class LaunchEntry:
    multiple: float
    buy_until: datetime
    ceiling: float | None = None

    def describe(self) -> str:
        price = (
            f"at {self.multiple:.0f}x"
            if self.ceiling is None
            else f"between {self.multiple:g}x and {self.ceiling:g}x"
        )
        return f"buy theme launches {price} their first price, none after {self.buy_until:{MOMENT_FORMAT}}"

    def open(self, now: datetime) -> bool:
        return now < self.buy_until

    def triggered(self, launch: WatchedLaunch, price_usd: float) -> bool:
        if price_usd < launch.launch_price_usd * self.multiple:
            return False
        return self.ceiling is None or price_usd <= launch.launch_price_usd * self.ceiling


@dataclass(frozen=True, slots=True)
class TradePlan:
    release_run: TradeRules
    momentum: TradeRules
    momentum_entry: LaunchEntry

    def describe(self) -> str:
        return (
            f"{self.describe_release()}. "
            f"launch momentum: {self.momentum_entry.describe()}, then {self.momentum.describe()}"
        )

    def describe_release(self) -> str:
        return f"release run-up: {self.release_run.describe()}"

    def rules(self, strategy: Strategy) -> TradeRules:
        match strategy:
            case Strategy.RELEASE_RUN:
                return self.release_run
            case Strategy.MOMENTUM:
                return self.momentum


@dataclass(frozen=True, slots=True)
class Holding:
    mint: str
    symbol: str
    decimals: int
    tokens: int
    sol_spent: float
    entry_price_usd: float
    opened_at: datetime
    took_profit: bool
    live: bool
    strategy: Strategy = Strategy.RELEASE_RUN
    peak_price_usd: float | None = None
    trail_checked_at: datetime | None = None

    def review(self, price_usd: float | None, now: datetime, rules: TradeRules) -> Review:
        if now >= rules.exit_by:
            return Review(self, PlannedExit(ExitReason.DEADLINE, 1.0))
        if rules.max_hold is not None and now >= self.opened_at + rules.max_hold:
            return Review(self, PlannedExit(ExitReason.HOLD_LIMIT, 1.0))
        if price_usd is None:
            return Review(self, None)
        if rules.trail is not None and rules.trail.active(now):
            return rules.trail.review(self, price_usd, now)
        return Review(self, self._fixed_exit(price_usd, rules))

    def _fixed_exit(self, price_usd: float, rules: TradeRules) -> PlannedExit | None:
        stop = rules.stop_multiple
        if stop is not None and price_usd <= self.entry_price_usd * stop:
            return PlannedExit(ExitReason.STOP, 1.0)
        target = rules.take_profit_multiple
        if target is not None and not self.took_profit and price_usd >= self.entry_price_usd * target:
            return PlannedExit(ExitReason.TAKE_PROFIT, rules.take_profit_share)
        return None

    def trail_due(self, now: datetime, every: timedelta) -> bool:
        return self.trail_checked_at is None or now - self.trail_checked_at >= every

    def tracked(self, price_usd: float, now: datetime) -> Holding:
        peak = price_usd if self.peak_price_usd is None else max(self.peak_price_usd, price_usd)
        return replace(self, peak_price_usd=peak, trail_checked_at=now)

    def below_peak(self, price_usd: float, drop: float) -> bool:
        return self.peak_price_usd is not None and price_usd <= self.peak_price_usd * (1 - drop)

    @property
    def stake_usd(self) -> float:
        return self.entry_price_usd * self.tokens / 10.0**self.decimals

    def amount_for(self, share: float) -> int:
        return self.tokens if share >= 1.0 else int(self.tokens * share)

    def after_sale(self, sold: int, reason: ExitReason) -> Holding | None:
        left = self.tokens - sold
        if left <= 0:
            return None
        return replace(self, tokens=left, took_profit=self.took_profit or reason is ExitReason.TAKE_PROFIT)

    def gain(self, price_usd: float) -> float:
        return price_usd / self.entry_price_usd - 1 if self.entry_price_usd else 0.0


@dataclass(frozen=True, slots=True)
class Review:
    holding: Holding
    planned: PlannedExit | None


class EmptyQuoteError(Exception):
    def __init__(self, input_mint: str, output_mint: str, amount: int) -> None:
        super().__init__(f"a swap of {amount} of {input_mint} into {output_mint} returns nothing; not traded")


@dataclass(frozen=True, slots=True)
class Quote:
    input_mint: str
    output_mint: str
    in_amount: int
    out_amount: int
    price_impact: float
    raw: bytes

    def __post_init__(self) -> None:
        if self.out_amount <= 0:
            raise EmptyQuoteError(self.input_mint, self.output_mint, self.in_amount)

    @property
    def rate(self) -> float:
        return self.out_amount / self.in_amount

    def settled_as_quoted(self, signature: str | None, source: FillSource) -> Settlement:
        return Settlement(signature, self.out_amount, self.out_amount, source)


class FillSource(StrEnum):
    CHAIN = "chain"
    QUOTE = "quote"
    PAPER = "paper"


@dataclass(frozen=True, slots=True)
class Settlement:
    signature: str | None
    received: int
    quoted: int
    source: FillSource

    @property
    def note(self) -> str:
        match self.source:
            case FillSource.CHAIN:
                return f", {self.received / self.quoted - 1:+.2%} vs quote"
            case FillSource.QUOTE:
                return ", the quoted amount is recorded because the fill could not be read on chain"
            case FillSource.PAPER:
                return ""


@dataclass(frozen=True, slots=True)
class Conversion:
    usd: float
    sol: float
    signature: str | None


@dataclass(frozen=True, slots=True)
class Parking:
    usdc: float
    shares: float
    signature: str | None


@dataclass(frozen=True, slots=True)
class TokenPrice:
    usd: float
    decimals: int


class TradeSide(StrEnum):
    BUY = "buy"
    SELL = "sell"


@dataclass(frozen=True, slots=True)
class TradeFill:
    at: datetime
    mint: str
    symbol: str
    side: TradeSide
    sol: float
    tokens: int
    reason: ExitReason | None
    signature: str | None
    live: bool
