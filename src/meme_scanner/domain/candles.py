lazy from collections.abc import Sequence
lazy from dataclasses import dataclass
lazy from enum import StrEnum

lazy from meme_scanner.domain.market import TokenIdentity

SECONDS_PER_DAY = 86_400


class HistoryEnd(StrEnum):
    REACHED_START = "reached_start"
    NO_OLDER_DATA = "no_older_data"
    HORIZON = "horizon"

    @property
    def final(self) -> bool:
        return self is not HistoryEnd.REACHED_START


@dataclass(frozen=True, slots=True)
class StudySubject:
    token: TokenIdentity
    pools: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class DailyCandle:
    day: int
    close: float
    volume_usd: float


@dataclass(frozen=True, slots=True)
class PoolFetch:
    candles: tuple[DailyCandle, ...]
    end: HistoryEnd


@dataclass(frozen=True, slots=True)
class PoolHistory:
    candles: tuple[DailyCandle, ...]
    truncated: bool


@dataclass(frozen=True, slots=True)
class CandleHistory:
    subject: StudySubject
    candles: tuple[DailyCandle, ...]
    truncated: bool

    @classmethod
    def from_pools(cls, subject: StudySubject, pools: Sequence[PoolHistory]) -> CandleHistory:
        series = [p for p in pools if p.candles]
        if not series:
            return cls(subject=subject, candles=(), truncated=any(p.truncated for p in pools))
        primary = series[0].candles
        first_day = primary[0].day
        earlier: dict[int, DailyCandle] = {}
        for pool in series[1:]:
            for candle in pool.candles:
                if candle.day < first_day:
                    held = earlier.get(candle.day)
                    if held is None or candle.volume_usd > held.volume_usd:
                        earlier[candle.day] = candle
        merged = tuple(earlier[day] for day in sorted(earlier)) + primary
        return cls(subject=subject, candles=merged, truncated=any(p.truncated for p in pools))


@dataclass(frozen=True, slots=True)
class PoolKey:
    network: str
    pool: str
    token: str

    @classmethod
    def of(cls, subject: StudySubject, pool: str) -> PoolKey:
        return cls(network=subject.token.chain.gecko_network, pool=pool, token=subject.token.address)

    @classmethod
    def token_series(cls, subject: StudySubject, series: str) -> PoolKey:
        return cls.of(subject, series)


@dataclass(frozen=True, slots=True)
class PoolReach:
    oldest_day: int
    end: HistoryEnd

    def covers(self, since_day: int) -> bool:
        return self.end.final or self.oldest_day <= since_day

    def truncates(self, since_day: int) -> bool:
        return self.end is HistoryEnd.HORIZON and self.oldest_day > since_day


@dataclass(frozen=True, slots=True)
class StoredPool:
    candles: tuple[DailyCandle, ...]
    reach: PoolReach | None

    @property
    def last_day(self) -> int | None:
        return max((c.day for c in self.candles), default=None)
