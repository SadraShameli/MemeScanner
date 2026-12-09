lazy import math
lazy from bisect import bisect_left
lazy from collections.abc import Sequence
lazy from dataclasses import dataclass
lazy from enum import StrEnum

lazy import numpy as np

lazy from meme_scanner.domain.candles import DailyCandle
lazy from meme_scanner.domain.dataset import CoinProfile, CurveProfile, ResolvedEvent
lazy from meme_scanner.domain.theme import words
lazy from meme_scanner.settings import ModelSettings

MIN_WORD = 4
SHORT_WINDOW = 7
LONG_WINDOW = 30
SURGE_RECENT = 3
SURGE_BASELINE = 14
MIN_RETURNS = 3
MIN_LONG_RETURNS = 6
STOP_WORDS = frozenset(
    {"coin", "token", "official", "meme", "will", "this", "that", "from", "pump", "solana", "with"}
)


class Feature(StrEnum):
    RETURN_1D = "return_1d"
    RETURN_3D = "return_3d"
    RETURN_7D = "return_7d"
    RETURN_14D = "return_14d"
    RETURN_30D = "return_30d"
    VOLATILITY_7D = "volatility_7d"
    VOLATILITY_30D = "volatility_30d"
    LOG_VOLUME = "log_volume"
    VOLUME_SURGE = "volume_surge"
    FROM_30D_HIGH = "from_30d_high"
    FROM_30D_LOW = "from_30d_low"
    FROM_ALL_TIME_HIGH = "from_all_time_high"
    AGE_DAYS = "age_days"
    DAYS_TO_BIG_EVENT = "days_to_big_event"
    DAYS_SINCE_BIG_EVENT = "days_since_big_event"
    NEXT_BIG_EVENT_VOLUME = "next_big_event_volume"
    LAST_BIG_EVENT_VOLUME = "last_big_event_volume"
    LAST_BIG_EVENT_SURPRISE = "last_big_event_surprise"
    BIG_EVENTS_NEXT_WEEK = "big_events_next_week"
    DAYS_TO_LINKED_EVENT = "days_to_linked_event"
    DAYS_SINCE_LINKED_EVENT = "days_since_linked_event"
    CURVE_TXS = "curve_txs"
    CURVE_FAILED_SHARE = "curve_failed_share"
    MINUTES_TO_GRADUATE = "minutes_to_graduate"
    TXS_PER_MINUTE = "txs_per_minute"
    TXS_FIRST_SLOTS = "txs_first_slots"
    DISTINCT_SLOTS_SHARE = "distinct_slots_share"
    SAMPLE_BUYERS = "sample_buyers"
    SAMPLE_SELLERS = "sample_sellers"
    CREATOR_BUY_SHARE = "creator_buy_share"
    CREATOR_SOLD = "creator_sold"
    SNIPER_SHARE = "sniper_share"
    TOP1_BUYER_SHARE = "top1_buyer_share"
    TOP5_BUYER_SHARE = "top5_buyer_share"
    MAX_BUYERS_IN_ONE_SLOT = "max_buyers_in_one_slot"
    SAMPLE_SOL_SPENT = "sample_sol_spent"
    HAS_TWITTER = "has_twitter"
    HAS_TELEGRAM = "has_telegram"
    HAS_WEBSITE = "has_website"


FEATURES = tuple(Feature)


def known(value: float | None) -> float:
    return math.nan if value is None else float(value)


def curve_values(curve: CurveProfile | None) -> tuple[float, ...]:
    if curve is None:
        return (math.nan,) * 15
    return (
        curve.curve_txs,
        curve.failed_share,
        curve.minutes_to_graduate,
        curve.txs_per_minute,
        curve.txs_first_slots,
        curve.distinct_slots_share,
        curve.sample_buyers,
        curve.sample_sellers,
        known(curve.creator_buy_share),
        float(curve.creator_sold),
        known(curve.sniper_share),
        known(curve.top1_buyer_share),
        known(curve.top5_buyer_share),
        curve.max_buyers_in_one_slot,
        curve.sample_sol_spent,
    )


def social_values(profile: CoinProfile | None) -> tuple[float, ...]:
    if profile is None:
        return (math.nan,) * 3
    return (float(profile.has_twitter), float(profile.has_telegram), float(profile.has_website))


@dataclass(frozen=True, slots=True)
class EventIndex:
    days: tuple[int, ...]
    volumes: tuple[float, ...]
    surprises: tuple[float | None, ...]
    by_word: dict[str, tuple[int, ...]]

    @classmethod
    def build(cls, events: Sequence[ResolvedEvent], big_volume: float) -> EventIndex:
        big = sorted((e for e in events if e.volume_usd >= big_volume), key=lambda e: e.day)
        linked: dict[str, set[int]] = {}
        for event in events:
            for word in set(words(event.title)):
                if len(word) >= MIN_WORD and word not in STOP_WORDS:
                    linked.setdefault(word, set()).add(event.day)
        return cls(
            days=tuple(e.day for e in big),
            volumes=tuple(e.volume_usd for e in big),
            surprises=tuple(e.surprise for e in big),
            by_word={w: tuple(sorted(d)) for w, d in linked.items()},
        )

    def linked_days(self, profile: CoinProfile | None) -> tuple[int, ...]:
        if profile is None:
            return ()
        found = {
            day
            for word in set(words(f"{profile.name} {profile.symbol}"))
            if len(word) >= MIN_WORD and word not in STOP_WORDS
            for day in self.by_word.get(word, ())
        }
        return tuple(sorted(found))


def around(days: Sequence[int], day: int, cap: int) -> tuple[float, float, int]:
    i = bisect_left(days, day)
    ahead = days[i] - day if i < len(days) else cap
    behind = day - days[i - 1] if i > 0 else cap
    return float(min(ahead, cap)), float(min(behind, cap)), i


@dataclass(frozen=True, slots=True)
class CoinFacts:
    first_day: int
    curve: CurveProfile | None
    profile: CoinProfile | None


@dataclass(frozen=True, slots=True)
class FeatureRow:
    day: int
    values: tuple[float, ...]
    volume_usd: float
    close: float


class FeatureBuilder:
    def __init__(self, events: EventIndex, settings: ModelSettings) -> None:
        self._events = events
        self._settings = settings

    def rows(self, candles: Sequence[DailyCandle], facts: CoinFacts) -> tuple[FeatureRow, ...]:
        if not candles or any(c.close <= 0 for c in candles):
            return ()
        days = [c.day for c in candles]
        index = {d: i for i, d in enumerate(days)}
        log_close = np.log(np.array([c.close for c in candles]))
        volume = np.array([c.volume_usd for c in candles])
        peak = np.maximum.accumulate(np.array([c.close for c in candles]))
        static = curve_values(facts.curve) + social_values(facts.profile)
        linked = self._events.linked_days(facts.profile)
        found: list[FeatureRow] = []
        for i, day in enumerate(days):
            recent = float(volume[max(0, i - SURGE_RECENT + 1) : i + 1].mean())
            if recent < self._settings.min_volume_usd:
                continue

            def change(back: int, i: int = i, day: int = day) -> float:
                j = index.get(day - back)
                return math.nan if j is None else float(log_close[i] - log_close[j])

            short = np.diff(log_close[max(0, i - SHORT_WINDOW) : i + 1])
            long = np.diff(log_close[max(0, i - LONG_WINDOW) : i + 1])
            baseline = volume[
                max(0, i - SURGE_BASELINE - SURGE_RECENT + 1) : max(1, i - SURGE_RECENT + 1)
            ].mean()
            window = log_close[max(0, i - LONG_WINDOW) : i + 1]
            found.append(
                FeatureRow(
                    day=day,
                    values=(
                        change(1),
                        change(3),
                        change(SHORT_WINDOW),
                        change(SURGE_BASELINE),
                        change(LONG_WINDOW),
                        float(short.std()) if len(short) >= MIN_RETURNS else math.nan,
                        float(long.std()) if len(long) >= MIN_LONG_RETURNS else math.nan,
                        math.log1p(recent),
                        math.log((recent + 1) / (float(baseline) + 1)),
                        float(log_close[i] - window.max()),
                        float(log_close[i] - window.min()),
                        float(log_close[i] - math.log(peak[i])),
                        float(day - facts.first_day),
                        *self._calendar(day),
                        *around(linked, day, self._settings.calendar_cap_days)[:2],
                        *static,
                    ),
                    volume_usd=recent,
                    close=float(candles[i].close),
                )
            )
        return tuple(found)

    def _calendar(self, day: int) -> tuple[float, ...]:
        events = self._events
        ahead, behind, i = around(events.days, day, self._settings.calendar_cap_days)
        next_volume = math.log10(events.volumes[i]) if i < len(events.days) else math.nan
        last_volume = math.log10(events.volumes[i - 1]) if i > 0 else math.nan
        last_surprise = known(events.surprises[i - 1]) if i > 0 else math.nan
        week = sum(1 for d in events.days[i:] if d - day <= SHORT_WINDOW)
        return ahead, behind, next_volume, last_volume, last_surprise, float(week)
