lazy import json
lazy from datetime import timedelta

lazy import httpx

lazy from meme_scanner.domain.chain import Chain
lazy from meme_scanner.domain.market import TokenRef
lazy from meme_scanner.settings import ApiHost, HostBudget, HttpSettings
lazy from meme_scanner.sources.dexscreener import DexScreenerFeeds
lazy from meme_scanner.sources.geckoterminal import GeckoTerminalSearch
lazy from meme_scanner.sources.http import HttpGateway
lazy from meme_scanner.sources.jupiter import JupiterTokenSearch
lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.responses import ResponseArchive

TTL = timedelta(minutes=5)
SOLANA = frozenset({Chain.SOLANA})
MINT = "GtaMint1111"
BROKEN_QUERY = "broken"


def gateway(respond: httpx.MockTransport, database: Database) -> HttpGateway:
    settings = HttpSettings(
        max_attempts=1,
        budgets={h: HostBudget(requests_per_minute=60_000, max_concurrency=4) for h in ApiHost},
    )
    archive = ResponseArchive(database, offline=False, refresh=True)
    return HttpGateway(httpx.AsyncClient(transport=respond), settings, archive)


def gecko_pools(*token_ids: str) -> bytes:
    rows = [{"relationships": {"base_token": {"data": {"id": token_id}}}} for token_id in token_ids]
    return json.dumps({"data": rows}).encode()


async def test_gecko_search_pages_every_query_and_keeps_wanted_chains(database: Database) -> None:
    pages: list[tuple[str, str]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        pages.append((request.url.params["query"], request.url.params["page"]))
        return httpx.Response(200, content=gecko_pools(f"solana_{MINT}", "eth_0xabc", "nonsense"))

    finder = GeckoTerminalSearch(gateway(httpx.MockTransport(respond), database), TTL, pages=2, chains=SOLANA)
    result = await finder.find(["GTA", "Vice City"])

    assert sorted(pages) == [("GTA", "1"), ("GTA", "2"), ("Vice City", "1"), ("Vice City", "2")]
    assert result.refs == (TokenRef(chain=Chain.SOLANA, address=MINT),)


async def test_a_failed_lookup_is_counted_and_the_rest_are_kept(database: Database) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.params["query"] == BROKEN_QUERY:
            return httpx.Response(503)
        return httpx.Response(200, json=[{"id": MINT, "name": "GTA 6 Coin"}])

    finder = JupiterTokenSearch(gateway(httpx.MockTransport(respond), database), TTL)
    result = await finder.find(["GTA", BROKEN_QUERY])

    assert result.refs == (TokenRef(chain=Chain.SOLANA, address=MINT),)
    assert result.failed_requests == 1


async def test_dexscreener_feeds_are_read_once_each_whatever_the_queries(database: Database) -> None:
    paths: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        listed = [{"chainId": "solana", "tokenAddress": MINT}, {"chainId": "elysium", "tokenAddress": "0x1"}]
        return httpx.Response(200, json=listed)

    finder = DexScreenerFeeds(gateway(httpx.MockTransport(respond), database), TTL, SOLANA)
    result = await finder.find(["GTA", "Vice City", "Leonida"])

    assert sorted(paths) == ["/token-boosts/latest/v1", "/token-boosts/top/v1", "/token-profiles/latest/v1"]
    assert result.refs == (TokenRef(chain=Chain.SOLANA, address=MINT),)
