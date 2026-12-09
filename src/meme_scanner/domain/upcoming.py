lazy from dataclasses import dataclass
lazy from datetime import datetime, timedelta
lazy from enum import StrEnum


class EventSource(StrEnum):
    THEME = "theme"
    POLYMARKET = "polymarket"
    KALSHI = "kalshi"

    @property
    def label(self) -> str:
        match self:
            case EventSource.THEME:
                return "Theme"
            case EventSource.POLYMARKET:
                return "Polymarket"
            case EventSource.KALSHI:
                return "Kalshi"

    @property
    def dates_the_event(self) -> bool:
        return self is EventSource.THEME


DEADLINE_ADVICE = (
    "Market deadline, not an event date: if it resolves as a surprise, coins usually pop and then "
    "fall within 2 weeks, so sell within 1 to 3 days"
)


class TradeTiming(StrEnum):
    TOO_EARLY = "too_early"
    RUN_UP = "run_up"
    SELL = "sell"
    PASSED = "passed"

    @property
    def advice(self) -> str:
        match self:
            case TradeTiming.TOO_EARLY:
                return "Too early: nothing consistent happens this far ahead"
            case TradeTiming.RUN_UP:
                return (
                    "Run-up window: GTA coins rose here, other narratives barely moved, so buying is a gamble"
                )
            case TradeTiming.SELL:
                return "Sell window: coins almost always fell on the event day, so do not hold through it"
            case TradeTiming.PASSED:
                return "Passed: coins kept falling in the 2 weeks after, so do not buy the dip"


@dataclass(frozen=True, slots=True)
class EventWindow:
    run_up_starts: timedelta
    sell_by: timedelta

    def timing(self, remaining: timedelta) -> TradeTiming:
        if remaining <= timedelta(0):
            return TradeTiming.PASSED
        if remaining <= self.sell_by:
            return TradeTiming.SELL
        if remaining <= self.run_up_starts:
            return TradeTiming.RUN_UP
        return TradeTiming.TOO_EARLY


@dataclass(frozen=True, slots=True)
class UpcomingEvent:
    source: EventSource
    title: str
    closes_at: datetime
    volume_usd: float | None

    def remaining(self, now: datetime) -> timedelta:
        return self.closes_at - now

    def advice(self, now: datetime, window: EventWindow) -> str:
        if self.source.dates_the_event:
            return window.timing(self.remaining(now)).advice
        return DEADLINE_ADVICE
