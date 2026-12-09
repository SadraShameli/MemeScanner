lazy from datetime import timedelta

lazy import httpx
lazy import pytest
lazy from pydantic import BaseModel, TypeAdapter
lazy from sqlalchemy import func, select

lazy from meme_scanner.settings import ApiHost, HostBudget, HttpSettings
lazy from meme_scanner.sources.http import (
    HttpGateway,
    OfflineMissError,
    UpstreamPayloadError,
    UpstreamStatusError,
    UpstreamUnavailableError,
    api_path,
)
lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.models import ResponseFetch
lazy from meme_scanner.storage.responses import ResponseArchive

FAST = HttpSettings(
    max_attempts=3,
    backoff_base=timedelta(milliseconds=1),
    budgets={host: HostBudget(requests_per_minute=60_000, max_concurrency=4) for host in ApiHost},
)
TTL = timedelta(minutes=5)
JSON = TypeAdapter(object)
NUMBERS = TypeAdapter(list[int])


def gateway(
    handler: httpx.MockTransport, database: Database, *, refresh: bool = False, offline: bool = False
) -> HttpGateway:
    archive = ResponseArchive(database, offline=offline, refresh=refresh)
    return HttpGateway(httpx.AsyncClient(transport=handler), FAST, archive)


async def test_rate_limited_request_is_retried_until_it_succeeds(database: Database) -> None:
    calls: list[int] = []

    def respond(_: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, headers={"retry-after": "0"})
        return httpx.Response(200, content=b'{"ok": true}')

    payload = await gateway(httpx.MockTransport(respond), database).get(
        ApiHost.DEXSCREENER, "/x", {}, TTL, JSON
    )
    assert payload == {"ok": True}
    assert len(calls) == 2


async def test_client_errors_fail_immediately(database: Database) -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(404))
    with pytest.raises(UpstreamStatusError):
        await gateway(transport, database).get(ApiHost.RUGCHECK, "/missing", {}, TTL, JSON)


async def test_persistent_server_errors_give_up_after_max_attempts(database: Database) -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(503))
    with pytest.raises(UpstreamUnavailableError):
        await gateway(transport, database).get(ApiHost.GECKOTERMINAL, "/down", {}, TTL, JSON)


async def test_archived_responses_skip_the_network_unless_refreshing(database: Database) -> None:
    calls: list[int] = []

    def respond(_: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(200, content=b"[]")

    transport = httpx.MockTransport(respond)
    await gateway(transport, database).get(ApiHost.DEXSCREENER, "/c", {"q": "GTA"}, TTL, JSON)
    await gateway(transport, database).get(ApiHost.DEXSCREENER, "/c", {"q": "GTA"}, TTL, JSON)
    await gateway(transport, database, refresh=True).get(ApiHost.DEXSCREENER, "/c", {"q": "GTA"}, TTL, JSON)
    assert len(calls) == 2


async def test_offline_mode_never_touches_the_network(database: Database) -> None:
    def respond(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"[1]")

    await gateway(httpx.MockTransport(respond), database).get(ApiHost.DEXSCREENER, "/o", {}, TTL, JSON)

    def forbidden(_: httpx.Request) -> httpx.Response:
        raise AssertionError

    offline = gateway(httpx.MockTransport(forbidden), database, offline=True)
    assert await offline.get(ApiHost.DEXSCREENER, "/o", {}, timedelta(0), JSON) == [1]
    with pytest.raises(OfflineMissError):
        await offline.get(ApiHost.DEXSCREENER, "/never", {}, TTL, JSON)


async def test_payloads_that_break_the_schema_are_rejected_and_never_archived(database: Database) -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(200, content=b"<html>challenge</html>"))

    with pytest.raises(UpstreamPayloadError):
        await gateway(transport, database).get(ApiHost.RUGCHECK, "/report", {}, TTL, NUMBERS)

    async with database.transaction() as session:
        assert await session.scalar(select(func.count()).select_from(ResponseFetch)) == 0


def test_api_paths_encode_each_segment_but_keep_address_lists() -> None:
    assert api_path("v1", "tokens", "a/b?x", "report") == "/v1/tokens/a%2Fb%3Fx/report"
    assert api_path("tokens", "v1", "solana", "A,B") == "/tokens/v1/solana/A,B"


QUERY_CREDENTIAL = "placeholder-query-value"


class RpcRequest(BaseModel):
    method: str


def keyed(handler: httpx.MockTransport, database: Database) -> HttpGateway:
    archive = ResponseArchive(database, offline=False, refresh=False)
    return HttpGateway(
        httpx.AsyncClient(transport=handler),
        FAST,
        archive,
        secret_params={ApiHost.HELIUS_RPC: {"api-key": QUERY_CREDENTIAL}},
    )


async def test_posts_are_cached_per_body_and_the_secret_never_reaches_the_archive(database: Database) -> None:
    seen: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=[1])

    gateway = keyed(httpx.MockTransport(respond), database)
    for method in ("getSlot", "getSlot", "getBlock"):
        await gateway.post(ApiHost.HELIUS_RPC, "/", RpcRequest(method=method), TTL, NUMBERS)

    assert len(seen) == 2
    assert all(r.url.params["api-key"] == QUERY_CREDENTIAL and r.method == "POST" for r in seen)
    async with database.transaction() as session:
        urls = (await session.scalars(select(ResponseFetch.url))).all()
    assert len(urls) == 2
    assert all(QUERY_CREDENTIAL not in url for url in urls)


async def test_errors_name_the_url_without_the_secret(database: Database) -> None:
    with pytest.raises(UpstreamStatusError) as raised:
        await keyed(httpx.MockTransport(lambda _: httpx.Response(404)), database).post(
            ApiHost.HELIUS_RPC, "/", RpcRequest(method="getSlot"), TTL, NUMBERS
        )
    assert QUERY_CREDENTIAL not in str(raised.value)
