lazy import json
lazy from datetime import timedelta

lazy import httpx

lazy from meme_scanner.domain.candles import SECONDS_PER_DAY, HistoryEnd, StudySubject
lazy from meme_scanner.settings import ApiHost, HostBudget, HttpSettings
lazy from meme_scanner.sources.geckoterminal import GeckoTerminalPools
lazy from meme_scanner.sources.http import HttpGateway
lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.responses import ResponseArchive
lazy from tests.builders import identity

PAGE = 3
SUBJECT = StudySubject(token=identity(), pools=("Pool",))


def page(days: range) -> bytes:
    rows = [[d * SECONDS_PER_DAY, 1.0, 2.0, 0.5, float(d), 100.0] for d in reversed(days)]
    return json.dumps({"data": {"attributes": {"ohlcv_list": rows}}}).encode()


def pools(respond: httpx.MockTransport, database: Database, page_size: int) -> GeckoTerminalPools:
    settings = HttpSettings(
        budgets={h: HostBudget(requests_per_minute=60_000, max_concurrency=2) for h in ApiHost}
    )
    archive = ResponseArchive(database, offline=False, refresh=True)
    gateway = HttpGateway(httpx.AsyncClient(transport=respond), settings, archive)
    return GeckoTerminalPools(gateway, timedelta(hours=1), page_size=page_size)


async def test_pages_backwards_until_the_stop_day(database: Database) -> None:
    requested_before: list[str | None] = []

    def respond(request: httpx.Request) -> httpx.Response:
        before = request.url.params.get("before_timestamp")
        requested_before.append(before)
        newest = 110 if before is None else int(before) // SECONDS_PER_DAY
        return httpx.Response(200, content=page(range(max(newest - PAGE, 100), newest)))

    fetched = await pools(httpx.MockTransport(respond), database, PAGE).fetch(SUBJECT, "Pool", stop_day=102)

    days = [c.day for c in fetched.candles]
    assert days == list(range(days[0], 110))
    assert days[0] <= 102
    assert fetched.end is HistoryEnd.REACHED_START
    assert requested_before[0] is None
    assert len(requested_before) == 3


async def test_keeps_paging_when_the_server_caps_pages_below_the_limit(database: Database) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        before = request.url.params.get("before_timestamp")
        newest = 110 if before is None else int(before) // SECONDS_PER_DAY
        return httpx.Response(200, content=page(range(max(newest - PAGE, 90), newest)))

    fetched = await pools(httpx.MockTransport(respond), database, 1000).fetch(SUBJECT, "Pool", stop_day=95)

    days = [c.day for c in fetched.candles]
    assert days[0] <= 95
    assert days == list(range(days[0], 110))


async def test_stops_at_the_public_history_horizon_and_keeps_what_it_read(database: Database) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("before_timestamp") is not None:
            return httpx.Response(401, json={"errors": [{"status": "401", "title": "past 180 days only"}]})
        return httpx.Response(200, content=page(range(104, 110)))

    fetched = await pools(httpx.MockTransport(respond), database, 1000).fetch(SUBJECT, "Pool", stop_day=50)

    assert [c.day for c in fetched.candles] == list(range(104, 110))
    assert fetched.end is HistoryEnd.HORIZON
