lazy import math
lazy from datetime import UTC, datetime

lazy from meme_scanner.domain.candles import SECONDS_PER_DAY, DailyCandle
lazy from meme_scanner.domain.dataset import CoinProfile, ResolvedEvent
lazy from meme_scanner.model.features import FEATURES, CoinFacts, EventIndex, Feature, FeatureBuilder
lazy from meme_scanner.settings import ModelSettings

SETTINGS = ModelSettings(min_volume_usd=1_000.0)
DAY = 20_000


def on(day: int) -> datetime:
    return datetime.fromtimestamp(day * SECONDS_PER_DAY, UTC)


def candles(count: int, volume: float) -> tuple[DailyCandle, ...]:
    return tuple(DailyCandle(day=DAY + i, close=1.0 + i, volume_usd=volume) for i in range(count))


TRUMP = CoinProfile(
    mint="Mint",
    name="Trump Cat",
    symbol="TCAT",
    has_twitter=True,
    has_telegram=False,
    has_website=True,
    launchpad="pump.fun",
    creator="Dev",
)
EVENTS = EventIndex.build(
    (
        ResolvedEvent("1", "Will Trump win the election?", on(DAY + 20), 50_000_000.0, 0.4),
        ResolvedEvent("2", "Fed decision in March?", on(DAY + 5), 30_000_000.0, None),
    ),
    big_volume=20_000_000.0,
)


def value(row_values: tuple[float, ...], feature: Feature) -> float:
    return row_values[FEATURES.index(feature)]


def test_only_tradable_days_become_rows_and_every_feature_is_filled_in_order() -> None:
    builder = FeatureBuilder(EVENTS, SETTINGS)
    thin = builder.rows(candles(10, volume=10.0), CoinFacts(first_day=DAY, curve=None, profile=None))
    rows = builder.rows(candles(10, volume=5_000.0), CoinFacts(first_day=DAY, curve=None, profile=TRUMP))

    assert thin == ()
    assert len(rows) == 10
    assert all(len(r.values) == len(FEATURES) for r in rows)
    last = rows[-1].values
    assert math.isclose(value(last, Feature.RETURN_1D), math.log(10 / 9))
    assert value(last, Feature.AGE_DAYS) == 9
    assert value(last, Feature.HAS_TWITTER) == 1.0
    assert math.isnan(value(last, Feature.SNIPER_SHARE))


def test_events_reach_every_coin_and_linked_events_reach_coins_named_after_them() -> None:
    rows = FeatureBuilder(EVENTS, SETTINGS).rows(candles(3, volume=5_000.0), CoinFacts(DAY, None, TRUMP))
    first = rows[0].values

    assert value(first, Feature.DAYS_TO_BIG_EVENT) == 5
    assert value(first, Feature.DAYS_TO_LINKED_EVENT) == 20
    assert value(first, Feature.DAYS_SINCE_LINKED_EVENT) == SETTINGS.calendar_cap_days
