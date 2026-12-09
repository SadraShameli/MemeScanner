lazy from datetime import datetime, timedelta
lazy from enum import StrEnum
lazy from typing import override

lazy from pydantic import BaseModel, ConfigDict, TypeAdapter

lazy from meme_scanner.domain.upcoming import EventSource, UpcomingEvent
lazy from meme_scanner.settings import ApiHost, EventSettings
lazy from meme_scanner.sources.http import api_path
lazy from meme_scanner.sources.ports import EventCalendar, JsonFetcher

OPEN = "open"
LAST_PAGE = ""


class _Schema(BaseModel):
    model_config = ConfigDict(frozen=True)


class KalshiMarket(_Schema):
    event_ticker: str
    title: str
    close_time: datetime
    volume: float = 0.0


class KalshiMarketPage(_Schema):
    markets: list[KalshiMarket]
    cursor: str = LAST_PAGE


_PAGE = TypeAdapter(KalshiMarketPage)


class KalshiParam(StrEnum):
    STATUS = "status"
    LIMIT = "limit"
    CURSOR = "cursor"


class KalshiCalendar(EventCalendar):
    def __init__(self, gateway: JsonFetcher, settings: EventSettings, ttl: timedelta) -> None:
        self._gateway = gateway
        self._settings = settings
        self._ttl = ttl

    @override
    async def upcoming(self, now: datetime, until: datetime) -> tuple[UpcomingEvent, ...]:
        busiest: dict[str, KalshiMarket] = {}
        cursor: str = LAST_PAGE
        for _ in range(self._settings.kalshi_pages):
            page = await self._page(cursor)
            for market in page.markets:
                if not now < market.close_time <= until:
                    continue
                held = busiest.get(market.event_ticker)
                if held is None or market.volume > held.volume:
                    busiest[market.event_ticker] = market
            cursor = page.cursor
            if cursor == LAST_PAGE:
                break
        return tuple(
            UpcomingEvent(
                source=EventSource.KALSHI, title=m.title, closes_at=m.close_time, volume_usd=m.volume
            )
            for m in busiest.values()
        )

    async def _page(self, cursor: str) -> KalshiMarketPage:
        params = {
            KalshiParam.STATUS.value: OPEN,
            KalshiParam.LIMIT.value: str(self._settings.kalshi_page_size),
        }
        if cursor != LAST_PAGE:
            params[KalshiParam.CURSOR.value] = cursor
        path = api_path("trade-api", "v2", "markets")
        return await self._gateway.get(ApiHost.KALSHI, path, params, self._ttl, _PAGE)
