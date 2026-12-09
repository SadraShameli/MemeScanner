lazy import json
lazy from dataclasses import replace
lazy from datetime import UTC, date, datetime, timedelta

lazy import httpx
lazy import pytest

lazy from meme_scanner.domain.basket import BarSize, PriceBar
lazy from meme_scanner.domain.candles import SECONDS_PER_DAY, HistoryEnd, StudySubject
lazy from meme_scanner.settings import ApiHost, HostBudget, HttpSettings
lazy from meme_scanner.sources.http import HttpGateway
lazy from meme_scanner.sources.jupiter import (
    JupiterActivity,
    JupiterAssetStats,
    JupiterCharts,
    JupiterLaunches,
    JupiterPriceBars,
    JupiterProfiles,
    day_number,
)
lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.responses import ResponseArchive
lazy from tests.builders import identity

TODAY = 20_000
HORIZON = date(2024, 6, 14)
SUBJECT = StudySubject(token=identity(), pools=("Pool",))
UNTIL = "to"


def clock() -> datetime:
    return datetime.fromtimestamp(TODAY * SECONDS_PER_DAY + 7_200, tz=UTC)


def chart(days: range) -> bytes:
    rows = [
        {"time": d * SECONDS_PER_DAY, "open": 1, "high": 2, "low": 0.5, "close": d, "volume": 9.0}
        for d in days
    ]
    return json.dumps({"candles": rows}).encode()


def chart_gateway(respond: httpx.MockTransport, database: Database) -> HttpGateway:
    settings = HttpSettings(
        budgets={h: HostBudget(requests_per_minute=60_000, max_concurrency=2) for h in ApiHost}
    )
    archive = ResponseArchive(database, offline=False, refresh=True)
    return HttpGateway(httpx.AsyncClient(transport=respond), settings, archive)


def charts(respond: httpx.MockTransport, database: Database, page_size: int) -> JupiterCharts:
    return JupiterCharts(chart_gateway(respond, database), timedelta(hours=1), page_size, HORIZON, clock)


@pytest.mark.parametrize(
    ("size", "interval"), [(BarSize.HOUR, "1_HOUR"), (BarSize.QUARTER_HOUR, "15_MINUTE")]
)
async def test_price_bars_come_oldest_first_up_to_now(
    database: Database, size: BarSize, interval: str
) -> None:
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        rows = [{"time": t, "close": t / 3_600, "volume": 5.0} for t in (7_200, 3_600)]
        return httpx.Response(200, content=json.dumps({"candles": rows}).encode())

    source = JupiterPriceBars(chart_gateway(httpx.MockTransport(respond), database), clock)
    bars = await source.bars("Mint", size, 72)

    assert bars == (PriceBar(1.0, 5.0), PriceBar(2.0, 5.0))
    (request,) = requests
    assert request.url.path.endswith("/charts/Mint")
    assert request.url.params["interval"] == interval
    assert request.url.params["candles"] == "72"
    assert int(request.url.params[UNTIL]) == int(clock().timestamp()) * 1000


def until_day(request: httpx.Request) -> int:
    return int(request.url.params[UNTIL]) // 1000 // SECONDS_PER_DAY


async def test_one_short_page_is_the_whole_life_of_the_token(database: Database) -> None:
    requests: list[int] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(until_day(request))
        return httpx.Response(200, content=chart(range(TODAY - 40, TODAY + 1)))

    fetched = await charts(httpx.MockTransport(respond), database, 1000).fetch(SUBJECT, stop_day=TODAY - 500)

    assert requests == [TODAY + 1]
    assert fetched.candles[0].day == TODAY - 40
    assert fetched.candles[-1].volume_usd == 9.0
    assert fetched.end is HistoryEnd.NO_OLDER_DATA


async def test_full_pages_are_followed_backwards_until_the_stop_day(database: Database) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        newest = until_day(request)
        return httpx.Response(200, content=chart(range(newest - 10, newest)))

    fetched = await charts(httpx.MockTransport(respond), database, 10).fetch(SUBJECT, stop_day=TODAY - 25)

    days = [c.day for c in fetched.candles]
    assert days == list(range(days[0], TODAY + 1))
    assert days[0] <= TODAY - 25
    assert fetched.end is HistoryEnd.REACHED_START


async def test_history_that_reaches_the_chart_horizon_is_marked_as_cut_off(database: Database) -> None:
    first = day_number(HORIZON)

    def respond(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=chart(range(first, TODAY)))

    fetched = await charts(httpx.MockTransport(respond), database, 10_000).fetch(
        SUBJECT, stop_day=first - 100
    )

    assert fetched.end is HistoryEnd.HORIZON


async def test_an_unknown_token_returns_no_candles(database: Database) -> None:
    fetched = await charts(
        httpx.MockTransport(lambda _: httpx.Response(200, content=b'{"candles": []}')), database, 1000
    ).fetch(SUBJECT, stop_day=0)

    assert fetched.candles == ()
    assert fetched.end is HistoryEnd.NO_OLDER_DATA


async def test_signals_are_read_in_batches_and_matched_to_their_mints(database: Database) -> None:
    queries: list[str] = []
    detail = {
        "organicScore": 76.3,
        "launchpad": "pump.fun",
        "audit": {
            "botHoldersPercentage": 2.5,
            "devBalancePercentage": 0.1,
            "devMints": 8483,
            "bundlerStats": {"holdingPct": 0.06},
        },
    }

    def respond(request: httpx.Request) -> httpx.Response:
        query = request.url.params["query"]
        queries.append(query)
        return httpx.Response(
            200, json=[{"id": mint, **detail} for mint in query.split(",")] + [{"id": "Stranger"}]
        )

    tokens = [identity(symbol, symbol) for symbol in ("A", "B", "C")]
    tokens = [replace(t, address=f"Mint{t.symbol}") for t in tokens]
    settings = HttpSettings(
        budgets={h: HostBudget(requests_per_minute=60_000, max_concurrency=2) for h in ApiHost}
    )
    gateway = HttpGateway(
        httpx.AsyncClient(transport=httpx.MockTransport(respond)),
        settings,
        ResponseArchive(database, offline=False, refresh=True),
    )

    found = await JupiterActivity(gateway, timedelta(minutes=5), batch_size=2).lookup(tokens)

    assert sorted(queries) == ["MintA,MintB", "MintC"]
    assert sorted(ref.address for ref in found) == ["MintA", "MintB", "MintC"]
    signal = found[tokens[0].ref]
    assert (signal.organic_score, signal.dev_launches, signal.bundled_holding_pct) == (76.3, 8483, 0.06)


async def test_profiles_keep_name_socials_and_creator(database: Database) -> None:
    assets = [
        {
            "id": "MintA",
            "name": "GTA 6 Coin",
            "symbol": "GTA6",
            "telegram": "https://t.me/x",
            "dev": "Dev1",
            "launchpad": "pump.fun",
        }
    ]
    settings = HttpSettings(
        budgets={h: HostBudget(requests_per_minute=60_000, max_concurrency=2) for h in ApiHost}
    )
    gateway = HttpGateway(
        httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=assets))),
        settings,
        ResponseArchive(database, offline=False, refresh=True),
    )

    (profile,) = await JupiterProfiles(gateway, timedelta(hours=1), 30).lookup(["MintA"])

    assert (profile.name, profile.has_telegram, profile.has_twitter, profile.creator) == (
        "GTA 6 Coin",
        True,
        False,
        "Dev1",
    )


def gateway_of(respond: httpx.MockTransport, database: Database) -> HttpGateway:
    settings = HttpSettings(
        budgets={h: HostBudget(requests_per_minute=60_000, max_concurrency=2) for h in ApiHost}
    )
    archive = ResponseArchive(database, offline=False, refresh=True)
    return HttpGateway(httpx.AsyncClient(transport=respond), settings, archive)


async def test_launches_come_from_every_query_and_their_price_is_the_first_minutes_open(
    database: Database,
) -> None:
    born = clock() - timedelta(minutes=20)
    asset = {
        "id": "Launch",
        "name": "GTA X",
        "symbol": "GTAX",
        "createdAt": born.isoformat(),
        "liquidity": 9_000.0,
        "audit": {"mintAuthorityDisabled": True, "freezeAuthorityDisabled": False},
    }
    minute = int(born.timestamp()) // 60 * 60
    candles = [
        {"time": minute + 60, "open": 0.000_02, "close": 0.000_05, "volume": 900.0},
        {"time": minute, "open": 0.000_01, "close": 0.000_02, "volume": 400.0},
    ]
    intervals: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        if "charts" in request.url.path:
            intervals.append(request.url.params["interval"])
            return httpx.Response(200, json={"candles": candles})
        return httpx.Response(200, json=[asset])

    source = JupiterLaunches(gateway_of(httpx.MockTransport(respond), database))

    found = await source.search(("GTA", "GTA 6"))

    assert [(c.mint, c.authorities_revoked) for c in found] == [("Launch", False)]
    assert await source.launch_price(found[0]) == 0.000_01
    assert intervals == ["1_MINUTE"]


async def test_a_launch_without_a_trade_yet_has_no_launch_price(database: Database) -> None:
    asset = {"id": "Launch", "name": "GTA X", "symbol": "GTAX", "createdAt": clock().isoformat()}

    def respond(request: httpx.Request) -> httpx.Response:
        if "charts" in request.url.path:
            return httpx.Response(200, json={"candles": []})
        return httpx.Response(200, json=[asset])

    source = JupiterLaunches(gateway_of(httpx.MockTransport(respond), database))
    (found,) = await source.search(("GTA",))

    assert await source.launch_price(found) is None


async def test_daily_changes_and_live_prices_come_from_the_asset_stats_in_batches(database: Database) -> None:
    assets = {
        "MintA": {"id": "MintA", "stats24h": {"priceChange": 12.5}, "usdPrice": 0.25},
        "MintB": {"id": "MintB", "stats24h": {"priceChange": -40.0}},
        "MintC": {"id": "MintC", "usdPrice": 3.0},
    }
    queries: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        query = request.url.params["query"]
        queries.append(query)
        return httpx.Response(200, json=[assets[m] for m in query.split(",")])

    source = JupiterAssetStats(gateway_of(httpx.MockTransport(respond), database), batch_size=2)

    changes = await source.changes(("MintA", "MintB", "MintC"))
    prices = await source.prices(("MintA", "MintB", "MintC"))

    assert sorted(queries) == ["MintA,MintB", "MintA,MintB", "MintC", "MintC"]
    assert changes == {"MintA": 12.5, "MintB": -40.0}
    assert prices == {"MintA": 0.25, "MintC": 3.0}
