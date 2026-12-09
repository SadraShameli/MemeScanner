lazy import time
lazy from datetime import UTC, datetime, timedelta
lazy from email.utils import format_datetime

lazy import httpx
lazy import pytest
lazy from pydantic import TypeAdapter

lazy from meme_scanner.settings import ApiHost, HostBudget, HttpSettings
lazy from meme_scanner.sources.http import HttpGateway, UpstreamUnavailableError
lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.responses import ResponseArchive

JSON = TypeAdapter(object)
TTL = timedelta(minutes=1)
QUICK = 1.0


def gateway(transport: httpx.MockTransport, database: Database, settings: HttpSettings) -> HttpGateway:
    archive = ResponseArchive(database, offline=False, refresh=True)
    return HttpGateway(httpx.AsyncClient(transport=transport), settings, archive)


def settings(*, attempts: int, backoff: timedelta) -> HttpSettings:
    budgets = {h: HostBudget(requests_per_minute=60_000, max_concurrency=4) for h in ApiHost}
    return HttpSettings(
        max_attempts=attempts,
        backoff_base=backoff,
        max_retry_after=timedelta(milliseconds=5),
        budgets=budgets,
    )


def flaky(first: httpx.Response) -> httpx.MockTransport:
    calls: list[int] = []

    def respond(_: httpx.Request) -> httpx.Response:
        calls.append(1)
        return first if len(calls) == 1 else httpx.Response(200, json=[])

    return httpx.MockTransport(respond)


async def test_the_final_failed_attempt_does_not_sleep(database: Database) -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(503))
    started = time.monotonic()
    with pytest.raises(UpstreamUnavailableError):
        await gateway(transport, database, settings(attempts=1, backoff=timedelta(seconds=30))).get(
            ApiHost.DEXSCREENER, "/down", {}, TTL, JSON
        )
    assert time.monotonic() - started < QUICK


SLOW = timedelta(seconds=30)
FAST = timedelta(milliseconds=5)


@pytest.mark.parametrize(
    ("first", "backoff"),
    [
        (httpx.Response(429, headers={"retry-after": "0"}), SLOW),
        (httpx.Response(429, headers={"retry-after": "3600"}), SLOW),
        (
            httpx.Response(
                429, headers={"retry-after": format_datetime(datetime(2000, 1, 1, tzinfo=UTC), usegmt=True)}
            ),
            SLOW,
        ),
        (httpx.Response(408), FAST),
        (httpx.Response(522), FAST),
    ],
)
async def test_server_requested_waits_are_honoured_capped_and_edge_errors_retried(
    database: Database, first: httpx.Response, backoff: timedelta
) -> None:
    started = time.monotonic()
    result = await gateway(flaky(first), database, settings(attempts=2, backoff=backoff)).get(
        ApiHost.DEXSCREENER, "/x", {}, TTL, JSON
    )
    assert result == []
    assert time.monotonic() - started < QUICK
