lazy from datetime import UTC, datetime, timedelta
lazy from typing import override

lazy import httpx
lazy import pytest
lazy from sqlalchemy import select

lazy from meme_scanner.domain.candles import SECONDS_PER_DAY, DailyCandle, HistoryEnd, PoolFetch, StudySubject
lazy from meme_scanner.domain.chain import Chain
lazy from meme_scanner.settings import ApiHost, HostBudget, HttpSettings
lazy from meme_scanner.sources.birdeye import (
    API_KEY_HEADER,
    MISSING_KEY_WARNING,
    BirdeyeCharts,
    birdeye_credentials,
    birdeye_layers,
)
lazy from meme_scanner.sources.http import HttpGateway, UpstreamStatusError
lazy from meme_scanner.sources.layered import LayeredCharts
lazy from meme_scanner.sources.ports import TokenCandleSource
lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.models import ResponseFetch
lazy from meme_scanner.storage.responses import ResponseArchive
lazy from tests.builders import identity

TODAY = 20_000
KEY = "test-birdeye-key"
SUBJECT = StudySubject(token=identity(chain=Chain.ETHEREUM), pools=())
FAILED_LAYER = "layer"


def clock() -> datetime:
    return datetime.fromtimestamp(TODAY * SECONDS_PER_DAY + 60, tz=UTC)


def candle_rows(days: range) -> list[dict[str, float]]:
    return [
        {"unix_time": d * SECONDS_PER_DAY, "o": 1, "h": 1, "l": 1, "c": d, "v": 5, "v_usd": 50.0}
        for d in days
    ]


def keyed_gateway(respond: httpx.MockTransport, database: Database) -> HttpGateway:
    settings = HttpSettings(
        budgets={h: HostBudget(requests_per_minute=60_000, max_concurrency=2) for h in ApiHost}
    )
    archive = ResponseArchive(database, offline=False, refresh=True)
    return HttpGateway(
        httpx.AsyncClient(transport=respond), settings, archive, credentials=birdeye_credentials(KEY)
    )


def charts(respond: httpx.MockTransport, database: Database) -> BirdeyeCharts:
    return BirdeyeCharts(keyed_gateway(respond, database), timedelta(hours=1), clock)


async def test_the_whole_range_comes_in_one_keyed_call_and_the_key_is_never_archived(
    database: Database,
) -> None:
    seen: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"data": {"items": candle_rows(range(TODAY - 900, TODAY + 1))}})

    fetched = await charts(httpx.MockTransport(respond), database).fetch(SUBJECT, stop_day=TODAY - 900)

    (request,) = seen
    assert request.headers[API_KEY_HEADER] == KEY
    assert request.headers["x-chain"] == "ethereum"
    assert int(request.url.params["time_from"]) == (TODAY - 900) * SECONDS_PER_DAY
    assert fetched.end is HistoryEnd.REACHED_START
    assert fetched.candles[0].volume_usd == 50.0
    async with database.transaction() as session:
        keys = (await session.scalars(select(ResponseFetch.url))).all()
    assert keys
    assert all(KEY not in key and "x-chain=ethereum" in key for key in keys)


def test_without_a_key_birdeye_is_left_out_and_the_gap_is_logged(
    database: Database, caplog: pytest.LogCaptureFixture
) -> None:
    gateway = keyed_gateway(httpx.MockTransport(lambda _: httpx.Response(500)), database)
    layers = birdeye_layers(gateway, "", timedelta(hours=1), clock)

    assert layers == ()
    assert birdeye_credentials("") == {}
    assert MISSING_KEY_WARNING in caplog.text


def test_with_a_key_birdeye_is_a_chart_layer(database: Database) -> None:
    gateway = keyed_gateway(httpx.MockTransport(lambda _: httpx.Response(500)), database)

    (layer,) = birdeye_layers(gateway, KEY, timedelta(hours=1), clock)

    assert isinstance(layer, BirdeyeCharts)


class Layer(TokenCandleSource):
    def __init__(self, fetch: PoolFetch | None) -> None:
        self._fetch = fetch
        self.calls = 0

    @property
    @override
    def series(self) -> str:
        return FAILED_LAYER

    @override
    def supports(self, chain: Chain) -> bool:
        return True

    @override
    async def fetch(self, subject: StudySubject, stop_day: int) -> PoolFetch:
        self.calls += 1
        if self._fetch is None:
            raise UpstreamStatusError(FAILED_LAYER, 500)
        return self._fetch


def series(days: range, close: float) -> tuple[DailyCandle, ...]:
    return tuple(DailyCandle(day=d, close=close, volume_usd=1.0) for d in days)


async def test_an_older_layer_fills_only_the_days_before_a_horizon() -> None:
    newer = Layer(PoolFetch(candles=series(range(50, 60), close=1.0), end=HistoryEnd.HORIZON))
    older = Layer(PoolFetch(candles=series(range(10, 55), close=2.0), end=HistoryEnd.REACHED_START))

    fetched = await LayeredCharts((newer, older)).fetch(SUBJECT, stop_day=10)

    closes = {c.day: c.close for c in fetched.candles}
    assert sorted(closes) == list(range(10, 60))
    assert closes[49] == 2.0
    assert closes[50] == 1.0
    assert fetched.end is HistoryEnd.REACHED_START


async def test_a_complete_first_layer_skips_the_rest_and_a_failed_one_falls_through() -> None:
    complete = Layer(PoolFetch(candles=series(range(50, 60), close=1.0), end=HistoryEnd.NO_OLDER_DATA))
    spare = Layer(PoolFetch(candles=series(range(10, 60), close=2.0), end=HistoryEnd.REACHED_START))

    await LayeredCharts((complete, spare)).fetch(SUBJECT, stop_day=10)
    rescued = await LayeredCharts((Layer(None), spare)).fetch(SUBJECT, stop_day=10)

    assert spare.calls == 1
    assert rescued.candles[0].day == 10


async def test_every_layer_failing_raises_the_gateway_error() -> None:
    with pytest.raises(UpstreamStatusError):
        await LayeredCharts((Layer(None), Layer(None))).fetch(SUBJECT, stop_day=10)
