lazy from datetime import timedelta

lazy import httpx
lazy import pytest

lazy from meme_scanner.settings import ApiHost, HostBudget, HttpSettings
lazy from meme_scanner.sources.dexscreener import DexScreenerDirectory
lazy from meme_scanner.sources.http import HttpGateway, HttpGatewayError
lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.responses import ResponseArchive


async def test_a_malformed_search_payload_surfaces_as_a_gateway_error(database: Database) -> None:
    settings = HttpSettings(
        budgets={h: HostBudget(requests_per_minute=60_000, max_concurrency=2) for h in ApiHost}
    )
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"pairs": [{"chainId": 7}]}))
    gateway = HttpGateway(
        httpx.AsyncClient(transport=transport),
        settings,
        ResponseArchive(database, offline=False, refresh=False),
    )

    with pytest.raises(HttpGatewayError):
        await DexScreenerDirectory(gateway, timedelta(minutes=1)).search("GTA")
