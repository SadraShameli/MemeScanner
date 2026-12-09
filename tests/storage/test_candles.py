lazy from meme_scanner.domain.candles import DailyCandle, HistoryEnd, PoolKey, PoolReach, StudySubject
lazy from meme_scanner.storage.candles import CandleStore
lazy from meme_scanner.storage.database import Database
lazy from tests.builders import identity

KEY = PoolKey.of(StudySubject(token=identity(), pools=("Pool",)), "Pool")


def candles(days: range, close: float = 1.0) -> tuple[DailyCandle, ...]:
    return tuple(DailyCandle(day=d, close=close + d, volume_usd=10.0) for d in days)


async def test_unknown_pools_load_empty(database: Database) -> None:
    stored = await CandleStore(database).load(KEY)
    assert stored.candles == ()
    assert stored.reach is None


async def test_saves_overwrite_days_and_reach_only_widens(database: Database) -> None:
    store = CandleStore(database)
    await store.save(KEY, candles(range(100, 105)), PoolReach(oldest_day=100, end=HistoryEnd.REACHED_START))
    await store.save(
        KEY, candles(range(104, 107), close=500.0), PoolReach(oldest_day=104, end=HistoryEnd.HORIZON)
    )

    stored = await store.load(KEY)

    assert [c.day for c in stored.candles] == list(range(100, 107))
    assert stored.candles[4].close == 604.0
    assert stored.reach == PoolReach(oldest_day=100, end=HistoryEnd.REACHED_START)
    assert stored.last_day == 106
    assert not stored.reach.covers(50)
    assert stored.reach.covers(100)


async def test_a_wider_reach_takes_its_end_reason(database: Database) -> None:
    store = CandleStore(database)
    await store.save(KEY, candles(range(100, 105)), PoolReach(oldest_day=100, end=HistoryEnd.REACHED_START))
    await store.save(KEY, candles(range(80, 100)), PoolReach(oldest_day=80, end=HistoryEnd.HORIZON))

    reach = (await store.load(KEY)).reach

    assert reach == PoolReach(oldest_day=80, end=HistoryEnd.HORIZON)
    assert reach.covers(10)
    assert reach.truncates(10)


async def test_volume_sums_a_day_range_and_takes_the_busiest_pool(database: Database) -> None:
    store = CandleStore(database)
    reach = PoolReach(oldest_day=100, end=HistoryEnd.REACHED_START)
    for pool in ("Pool", "Other"):
        await store.save(PoolKey(KEY.network, pool, KEY.token), candles(range(100, 110)), reach)
    await store.save(PoolKey(KEY.network, "Pool", "Elsewhere"), candles(range(100, 110)), reach)

    volumes = await store.volumes(KEY.network, frozenset({KEY.token}), 102, 104)

    assert volumes == {KEY.token: 30.0}
