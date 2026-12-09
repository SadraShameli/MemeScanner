lazy from datetime import datetime, timedelta
lazy from typing import override

lazy from meme_scanner.domain.upcoming import EventSource, UpcomingEvent
lazy from meme_scanner.pipeline.upcoming import EventDesk
lazy from meme_scanner.settings import EventSettings
lazy from meme_scanner.sources.http import UpstreamUnavailableError
lazy from meme_scanner.sources.ports import EventCalendar
lazy from tests.builders import GTA_THEME, NOW

SETTINGS = EventSettings(min_volume_usd=1_000.0)
CALENDAR_URL = "calendar"
OUTAGE = "HTTP 503"


class Listed(EventCalendar):
    def __init__(self, *events: UpcomingEvent) -> None:
        self._events = events

    @override
    async def upcoming(self, now: datetime, until: datetime) -> tuple[UpcomingEvent, ...]:
        return self._events


class Down(EventCalendar):
    @override
    async def upcoming(self, now: datetime, until: datetime) -> tuple[UpcomingEvent, ...]:
        raise UpstreamUnavailableError(CALENDAR_URL, 3, OUTAGE)


def market(title: str, days: int, volume: float) -> UpcomingEvent:
    return UpcomingEvent(EventSource.POLYMARKET, title, NOW + timedelta(days=days), volume)


async def test_a_theme_sees_its_release_and_its_own_large_markets_in_date_order() -> None:
    calendar = Listed(
        market("GTA 6 launch postponed again?", 9, 1e6),
        market("Fed decision", 2, 9e7),
        market("GTA tiny", 3, 10),
    )

    found = await EventDesk((calendar, Down()), SETTINGS).upcoming(GTA_THEME, NOW)

    assert [e.source for e in found] == [EventSource.THEME, EventSource.POLYMARKET]
    assert found[1].title == "GTA 6 launch postponed again?"


async def test_without_a_theme_every_large_market_is_listed() -> None:
    calendar = Listed(market("GTA 6 launch postponed again?", 9, 1e6), market("Fed decision", 2, 9e7))

    found = await EventDesk((calendar,), SETTINGS).upcoming(None, NOW)

    assert [e.title for e in found] == ["Fed decision", "GTA 6 launch postponed again?"]
