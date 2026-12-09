lazy import asyncio
lazy import logging
lazy from collections.abc import Sequence
lazy from datetime import datetime

lazy from meme_scanner.domain.theme import Theme
lazy from meme_scanner.domain.upcoming import EventSource, UpcomingEvent
lazy from meme_scanner.settings import EventSettings
lazy from meme_scanner.sources.http import HttpGatewayError
lazy from meme_scanner.sources.ports import EventCalendar

logger = logging.getLogger(__name__)
NO_SYMBOL = ""


class EventDesk:
    def __init__(self, calendars: Sequence[EventCalendar], settings: EventSettings) -> None:
        self._calendars = tuple(calendars)
        self._settings = settings

    async def upcoming(self, theme: Theme | None, now: datetime) -> tuple[UpcomingEvent, ...]:
        until = now + self._settings.horizon
        found = await asyncio.gather(*(self._read(calendar, now, until) for calendar in self._calendars))
        market = [
            e for batch in found for e in batch if (e.volume_usd or 0.0) >= self._settings.min_volume_usd
        ]
        if theme is not None:
            matcher = theme.matcher()
            market = [e for e in market if matcher.matches(e.title, NO_SYMBOL)]
        own = () if theme is None else self._theme_events(theme, now, until)
        return tuple(sorted((*own, *market), key=lambda e: e.closes_at))

    @staticmethod
    def _theme_events(theme: Theme, now: datetime, until: datetime) -> tuple[UpcomingEvent, ...]:
        if theme.release is None:
            return ()
        first = theme.release.unlocks()[0].instant
        if not now < first <= until:
            return ()
        return (
            UpcomingEvent(
                source=EventSource.THEME, title=theme.release.title, closes_at=first, volume_usd=None
            ),
        )

    @staticmethod
    async def _read(calendar: EventCalendar, now: datetime, until: datetime) -> tuple[UpcomingEvent, ...]:
        try:
            return await calendar.upcoming(now, until)
        except HttpGatewayError as error:
            logger.warning("%s unavailable, continuing without it: %s", type(calendar).__name__, error)
            return ()
