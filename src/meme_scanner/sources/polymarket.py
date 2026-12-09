lazy import asyncio
lazy import logging
lazy from datetime import datetime, timedelta
lazy from enum import StrEnum
lazy from typing import Annotated, override

lazy from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, Json, TypeAdapter

lazy from meme_scanner.domain.dataset import ResolvedEvent
lazy from meme_scanner.domain.upcoming import EventSource, UpcomingEvent
lazy from meme_scanner.settings import ApiHost, DatasetSettings, EventSettings
lazy from meme_scanner.sources.http import HttpGatewayError, api_path
lazy from meme_scanner.sources.ports import EventCalendar, JsonFetcher, ResolvedEventSource

logger = logging.getLogger(__name__)

BY_VOLUME = "volume"
NO = "false"
YES_FLAG = "true"


class _Schema(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True)


class PolymarketEvent(_Schema):
    title: str
    end_date: datetime | None = Field(default=None, alias="endDate")
    volume: float | None = None

    def upcoming(self, now: datetime, until: datetime) -> UpcomingEvent | None:
        if self.end_date is None or not now < self.end_date <= until:
            return None
        return UpcomingEvent(
            source=EventSource.POLYMARKET, title=self.title, closes_at=self.end_date, volume_usd=self.volume
        )


_EVENTS = TypeAdapter(list[PolymarketEvent])


class PolymarketParam(StrEnum):
    CLOSED = "closed"
    ACTIVE = "active"
    ORDER = "order"
    ASCENDING = "ascending"
    LIMIT = "limit"
    OFFSET = "offset"


class PolymarketCalendar(EventCalendar):
    def __init__(self, gateway: JsonFetcher, settings: EventSettings, ttl: timedelta) -> None:
        self._gateway = gateway
        self._settings = settings
        self._ttl = ttl

    @override
    async def upcoming(self, now: datetime, until: datetime) -> tuple[UpcomingEvent, ...]:
        found: list[UpcomingEvent] = []
        for page in range(self._settings.polymarket_pages):
            events = await self._page(page)
            found += [e for event in events if (e := event.upcoming(now, until)) is not None]
            smallest = min((event.volume or 0.0 for event in events), default=0.0)
            if len(events) < self._settings.page_size or smallest < self._settings.min_volume_usd:
                break
        return tuple(found)

    async def _page(self, page: int) -> list[PolymarketEvent]:
        params = {
            PolymarketParam.CLOSED.value: NO,
            PolymarketParam.ACTIVE.value: YES_FLAG,
            PolymarketParam.ORDER.value: BY_VOLUME,
            PolymarketParam.ASCENDING.value: NO,
            PolymarketParam.LIMIT.value: str(self._settings.page_size),
            PolymarketParam.OFFSET.value: str(page * self._settings.page_size),
        }
        return await self._gateway.get(ApiHost.POLYMARKET, api_path("events"), params, self._ttl, _EVENTS)


def iso_time(value: object) -> object:
    return datetime.fromisoformat(value) if isinstance(value, str) else value


IsoTime = Annotated[datetime, BeforeValidator(iso_time)]
SETTLED_PRICE = 0.99
BINARY_OUTCOMES = 2
YES = "Yes"
HOURLY = "60"


class PolymarketMarket(_Schema):
    volume: float | None = None
    outcomes: Json[list[str]] | None = None
    prices: Json[list[float]] | None = Field(default=None, alias="outcomePrices")
    tokens: Json[list[str]] | None = Field(default=None, alias="clobTokenIds")

    def winning_token(self) -> str | None:
        if self.outcomes is None or self.prices is None or self.tokens is None:
            return None
        binary = len(self.outcomes) == BINARY_OUTCOMES
        for outcome, price, token in zip(self.outcomes, self.prices, self.tokens, strict=False):
            if price >= SETTLED_PRICE and (outcome == YES or binary):
                return token
        return None


class PolymarketResolved(_Schema):
    id: str
    title: str
    closed_time: IsoTime | None = Field(default=None, alias="closedTime")
    end_date: IsoTime | None = Field(default=None, alias="endDate")
    volume: float | None = None
    markets: list[PolymarketMarket] = Field(default_factory=list)

    @property
    def resolved_at(self) -> datetime | None:
        return self.closed_time or self.end_date

    def winning_token(self) -> str | None:
        ranked = sorted(self.markets, key=lambda m: m.volume or 0.0, reverse=True)
        return next((t for m in ranked if (t := m.winning_token()) is not None), None)


class PricePoint(_Schema):
    p: float


class PriceHistory(_Schema):
    history: list[PricePoint] = Field(default_factory=list)


_RESOLVED = TypeAdapter(list[PolymarketResolved])
_PRICES = TypeAdapter(PriceHistory)


class PriceParam(StrEnum):
    MARKET = "market"
    START = "startTs"
    END = "endTs"
    FIDELITY = "fidelity"


class PolymarketHistory(ResolvedEventSource):
    def __init__(
        self, gateway: JsonFetcher, settings: DatasetSettings, page_size: int, since: datetime
    ) -> None:
        self._gateway = gateway
        self._settings = settings
        self._page_size = page_size
        self._since = since

    @override
    async def resolved(self) -> tuple[ResolvedEvent, ...]:
        found: list[PolymarketResolved] = []
        for page in range(self._settings.resolved_event_pages):
            events = await self._page(page)
            found += [
                e
                for e in events
                if (e.volume or 0.0) >= self._settings.min_resolved_volume_usd
                and e.resolved_at is not None
                and e.resolved_at >= self._since
            ]
            if (
                len(events) < self._page_size
                or min((e.volume or 0.0 for e in events), default=0.0)
                < self._settings.min_resolved_volume_usd
            ):
                break
        surprises = await asyncio.gather(*(self._surprise(e) for e in found))
        return tuple(
            ResolvedEvent(
                key=e.id, title=e.title, resolved_at=resolved, volume_usd=e.volume or 0.0, surprise=surprise
            )
            for e, surprise in zip(found, surprises, strict=True)
            if (resolved := e.resolved_at) is not None
        )

    async def _page(self, page: int) -> list[PolymarketResolved]:
        params = {
            PolymarketParam.CLOSED.value: YES_FLAG,
            PolymarketParam.ORDER.value: BY_VOLUME,
            PolymarketParam.ASCENDING.value: NO,
            PolymarketParam.LIMIT.value: str(self._page_size),
            PolymarketParam.OFFSET.value: str(page * self._page_size),
        }
        return await self._gateway.get(
            ApiHost.POLYMARKET, api_path("events"), params, self._settings.immutable_ttl, _RESOLVED
        )

    async def _surprise(self, event: PolymarketResolved) -> float | None:
        token, resolved = event.winning_token(), event.resolved_at
        if token is None or resolved is None:
            return None
        end = int((resolved - self._settings.surprise_hours_before).timestamp())
        params = {
            PriceParam.MARKET.value: token,
            PriceParam.START.value: str(int((resolved - self._settings.surprise_lookback).timestamp())),
            PriceParam.END.value: str(end),
            PriceParam.FIDELITY.value: HOURLY,
        }
        try:
            prices = await self._gateway.get(
                ApiHost.POLYMARKET_PRICES,
                api_path("prices-history"),
                params,
                self._settings.immutable_ttl,
                _PRICES,
            )
        except HttpGatewayError as error:
            logger.warning(
                "no pre-resolution price for %s, its surprise stays unknown: %s", event.title, error
            )
            return None
        return 1.0 - prices.history[-1].p if prices.history else None
