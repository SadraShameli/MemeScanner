lazy from datetime import timedelta

lazy import httpx

lazy from meme_scanner.domain.upcoming import EventSource
lazy from meme_scanner.settings import ApiHost, DatasetSettings, EventSettings, HostBudget, HttpSettings
lazy from meme_scanner.sources.http import HttpGateway
lazy from meme_scanner.sources.kalshi import KalshiCalendar
lazy from meme_scanner.sources.polymarket import PolymarketCalendar, PolymarketHistory
lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.responses import ResponseArchive
lazy from tests.builders import NOW

TTL = timedelta(hours=1)
SETTINGS = EventSettings(page_size=2, kalshi_page_size=2, min_volume_usd=1_000.0)
SOON = (NOW + timedelta(days=10)).isoformat()
LATER = (NOW + timedelta(days=200)).isoformat()
PAST = (NOW - timedelta(days=1)).isoformat()


def gateway(respond: httpx.MockTransport, database: Database) -> HttpGateway:
    settings = HttpSettings(
        budgets={h: HostBudget(requests_per_minute=60_000, max_concurrency=2) for h in ApiHost}
    )
    return HttpGateway(
        httpx.AsyncClient(transport=respond), settings, ResponseArchive(database, offline=False, refresh=True)
    )


async def test_polymarket_pages_by_volume_and_keeps_events_inside_the_horizon(database: Database) -> None:
    offsets: list[str] = []
    pages = {
        "0": [
            {"title": "GTA 6 postponed?", "endDate": SOON, "volume": "5000"},
            {"title": "Later", "endDate": LATER, "volume": 4000},
        ],
        "2": [{"title": "Over", "endDate": PAST, "volume": 3000}, {"title": "No date", "volume": 2000}],
        "4": [{"title": "Tiny", "endDate": SOON, "volume": 10}],
    }

    def respond(request: httpx.Request) -> httpx.Response:
        offsets.append(request.url.params["offset"])
        return httpx.Response(200, json=pages[request.url.params["offset"]])

    found = await PolymarketCalendar(gateway(httpx.MockTransport(respond), database), SETTINGS, TTL).upcoming(
        NOW, NOW + timedelta(days=90)
    )

    assert [e.title for e in found] == ["GTA 6 postponed?", "Tiny"]
    assert offsets == ["0", "2", "4"]
    assert {e.source for e in found} == {EventSource.POLYMARKET}


async def test_kalshi_follows_the_cursor_and_keeps_each_events_busiest_market(database: Database) -> None:
    pages = {
        None: {
            "markets": [
                {"event_ticker": "FED", "title": "Cut 25bp?", "close_time": SOON, "volume": 900},
                {"event_ticker": "FED", "title": "Hold?", "close_time": SOON, "volume": 5000},
            ],
            "cursor": "next",
        },
        "next": {
            "markets": [{"event_ticker": "FAR", "title": "Far away", "close_time": LATER, "volume": 9000}],
            "cursor": "",
        },
    }

    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=pages[request.url.params.get("cursor")])

    found = await KalshiCalendar(gateway(httpx.MockTransport(respond), database), SETTINGS, TTL).upcoming(
        NOW, NOW + timedelta(days=90)
    )

    assert [(e.title, e.volume_usd) for e in found] == [("Hold?", 5000.0)]


async def test_resolved_events_carry_how_surprising_the_winner_was(database: Database) -> None:
    events = [
        {
            "id": "1",
            "title": "Election",
            "closedTime": "2024-11-06 10:00:00+00",
            "volume": "5000000",
            "markets": [
                {
                    "volume": "5000000",
                    "outcomes": '["Yes", "No"]',
                    "outcomePrices": '["1", "0"]',
                    "clobTokenIds": '["win", "lose"]',
                }
            ],
        },
        {"id": "2", "title": "Small", "closedTime": "2024-11-06 10:00:00+00", "volume": "10"},
    ]

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.host == ApiHost.POLYMARKET_PRICES.value:
            assert request.url.params["market"] == "win"
            return httpx.Response(200, json={"history": [{"t": 1, "p": 0.4}, {"t": 2, "p": 0.62}]})
        return httpx.Response(200, json=events)

    history = PolymarketHistory(
        gateway(httpx.MockTransport(respond), database), DatasetSettings(), 100, NOW - timedelta(days=1000)
    )
    (found,) = await history.resolved()

    assert found.title == "Election"
    assert abs((found.surprise or 0.0) - 0.38) < 1e-9
