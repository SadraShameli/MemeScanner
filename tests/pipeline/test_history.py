lazy from datetime import UTC, datetime
lazy from typing import override

lazy import pytest

lazy from meme_scanner.domain.candles import (
    SECONDS_PER_DAY,
    DailyCandle,
    HistoryEnd,
    PoolFetch,
    PoolKey,
    StudySubject,
)
lazy from meme_scanner.domain.chain import Chain
lazy from meme_scanner.pipeline.history import CandleHistoryUnavailableError, StoredCandleArchive
lazy from meme_scanner.sources.http import UpstreamStatusError
lazy from meme_scanner.sources.ports import PoolCandleSource, TokenCandleSource
lazy from meme_scanner.storage.candles import CandleStore
lazy from meme_scanner.storage.database import Database
lazy from tests.builders import identity

TODAY = 120


def clock() -> datetime:
    return datetime.fromtimestamp(TODAY * SECONDS_PER_DAY + 3_600, tz=UTC)


def candles(days: range, volume: float, close_offset: float = 0.0) -> tuple[DailyCandle, ...]:
    return tuple(DailyCandle(day=d, close=close_offset + d, volume_usd=volume) for d in days)


class ScriptedPools(PoolCandleSource):
    def __init__(
        self,
        history: dict[str, tuple[DailyCandle, ...]],
        missing: frozenset[str] = frozenset(),
        horizon: frozenset[str] = frozenset(),
    ) -> None:
        self._history = history
        self._missing = missing
        self._horizon = horizon
        self.requests: list[tuple[str, int]] = []

    @override
    async def fetch(self, subject: StudySubject, pool: str, stop_day: int) -> PoolFetch:
        self.requests.append((pool, stop_day))
        if pool in self._missing:
            raise UpstreamStatusError(pool, 404)
        newest_first = sorted(self._history[pool], key=lambda c: c.day, reverse=True)
        kept: list[DailyCandle] = []
        for candle in newest_first:
            kept.append(candle)
            if candle.day <= stop_day:
                return PoolFetch(candles=tuple(reversed(kept)), end=HistoryEnd.REACHED_START)
        end = HistoryEnd.HORIZON if pool in self._horizon else HistoryEnd.NO_OLDER_DATA
        return PoolFetch(candles=tuple(reversed(kept)), end=end)


CHART_URL = "chart"


class ScriptedCharts(TokenCandleSource):
    def __init__(self, history: tuple[DailyCandle, ...] | None, *, chains: frozenset[Chain]) -> None:
        self._history = history
        self._chains = chains
        self.requests: list[int] = []

    @property
    @override
    def series(self) -> str:
        return CHART_URL

    @override
    def supports(self, chain: Chain) -> bool:
        return chain in self._chains

    @override
    async def fetch(self, subject: StudySubject, stop_day: int) -> PoolFetch:
        self.requests.append(stop_day)
        if self._history is None:
            raise UpstreamStatusError(CHART_URL, 404)
        return PoolFetch(candles=self._history, end=HistoryEnd.NO_OLDER_DATA)


NO_CHARTS = ScriptedCharts(None, chains=frozenset())


def subject(*pools: str) -> StudySubject:
    return StudySubject(token=identity(), pools=pools)


def archive(
    source: PoolCandleSource,
    database: Database,
    *,
    offline: bool = False,
    charts: TokenCandleSource = NO_CHARTS,
) -> StoredCandleArchive:
    return StoredCandleArchive(charts, source, CandleStore(database), clock, offline=offline)


async def test_a_migrated_token_uses_its_current_pool_and_fills_only_earlier_days(database: Database) -> None:
    source = ScriptedPools(
        {
            "LaunchPool": candles(range(100, 106), volume=5_000.0),
            "MigratedPool": candles(range(104, 110), volume=900.0, close_offset=1000.0),
        }
    )

    history = await archive(source, database).daily_history(
        subject("MigratedPool", "LaunchPool"), since_day=100
    )

    by_day = {c.day: c for c in history.candles}
    assert sorted(by_day) == list(range(100, 110))
    assert by_day[101].close == 101
    assert by_day[104].close == 1104
    assert by_day[105].close == 1105


async def test_one_unavailable_pool_does_not_discard_the_others(database: Database) -> None:
    source = ScriptedPools({"LivePool": candles(range(104, 110), volume=10.0)}, missing=frozenset({"Curve"}))

    history = await archive(source, database).daily_history(subject("LivePool", "Curve"), since_day=104)

    assert [c.day for c in history.candles] == list(range(104, 110))


async def test_a_subject_fails_only_when_every_pool_fails(database: Database) -> None:
    source = ScriptedPools({}, missing=frozenset({"A", "B"}))
    with pytest.raises(CandleHistoryUnavailableError):
        await archive(source, database).daily_history(subject("A", "B"), since_day=1)


async def test_second_run_only_fetches_the_tail_from_the_last_stored_day(database: Database) -> None:
    source = ScriptedPools({"Pool": candles(range(100, 119), volume=10.0)})

    await archive(source, database).daily_history(subject("Pool"), since_day=90)
    again = await archive(source, database).daily_history(subject("Pool"), since_day=90)

    assert source.requests == [("Pool", 90), ("Pool", 118)]
    assert [c.day for c in again.candles] == list(range(100, 119))


async def test_the_unfinished_current_day_is_never_stored(database: Database) -> None:
    source = ScriptedPools({"Pool": candles(range(110, TODAY + 1), volume=10.0)})

    returned = await archive(source, database).daily_history(subject("Pool"), since_day=110)
    stored = await CandleStore(database).load(PoolKey.of(subject("Pool"), "Pool"))

    assert returned.candles[-1].day == TODAY
    assert stored.last_day == TODAY - 1


async def test_offline_serves_stored_history_and_fails_loudly_when_nothing_is_stored(
    database: Database,
) -> None:
    await archive(ScriptedPools({"Pool": candles(range(100, 105), volume=10.0)}), database).daily_history(
        subject("Pool"), since_day=100
    )
    offline_source = ScriptedPools({})

    history = await archive(offline_source, database, offline=True).daily_history(
        subject("Pool"), since_day=100
    )

    assert offline_source.requests == []
    assert [c.day for c in history.candles] == list(range(100, 105))
    with pytest.raises(CandleHistoryUnavailableError):
        await archive(offline_source, database, offline=True).daily_history(subject("Never"), since_day=100)


async def test_history_cut_off_by_the_api_horizon_is_flagged_as_truncated(database: Database) -> None:
    source = ScriptedPools({"Pool": candles(range(100, 110), volume=10.0)}, horizon=frozenset({"Pool"}))

    history = await archive(source, database).daily_history(subject("Pool"), since_day=50)

    assert history.truncated


async def test_a_whole_token_chart_replaces_the_pool_requests(database: Database) -> None:
    pools = ScriptedPools({"Pool": candles(range(110, 119), volume=10.0)})
    charts = ScriptedCharts(candles(range(60, 119), volume=10.0), chains=frozenset({Chain.SOLANA}))

    history = await archive(pools, database, charts=charts).daily_history(subject("Pool"), since_day=50)
    stored = await CandleStore(database).load(PoolKey.token_series(subject("Pool"), CHART_URL))

    assert pools.requests == []
    assert [c.day for c in history.candles] == list(range(60, 119))
    assert stored.last_day == 118


async def test_pools_are_used_when_the_token_chart_fails_or_is_empty(database: Database) -> None:
    for charts in (
        ScriptedCharts(None, chains=frozenset({Chain.SOLANA})),
        ScriptedCharts((), chains=frozenset({Chain.SOLANA})),
    ):
        pools = ScriptedPools({"Pool": candles(range(110, 119), volume=10.0)})

        history = await archive(pools, database, charts=charts).daily_history(subject("Pool"), since_day=110)

        assert charts.requests
        assert [c.day for c in history.candles] == list(range(110, 119))


async def test_a_chain_without_token_charts_never_asks_for_one(database: Database) -> None:
    charts = ScriptedCharts(candles(range(60, 119), volume=10.0), chains=frozenset({Chain.ETHEREUM}))
    pools = ScriptedPools({"Pool": candles(range(110, 119), volume=10.0)})

    await archive(pools, database, charts=charts).daily_history(subject("Pool"), since_day=110)

    assert charts.requests == []
    assert pools.requests == [("Pool", 110)]
