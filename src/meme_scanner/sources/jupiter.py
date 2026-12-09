lazy import asyncio
lazy import logging
lazy from collections.abc import Awaitable, Callable, Sequence
lazy from datetime import date, datetime, timedelta
lazy from enum import StrEnum
lazy from typing import override

lazy from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

lazy from meme_scanner.domain.activity import TokenActivity
lazy from meme_scanner.domain.basket import BarSize, PriceBar
lazy from meme_scanner.domain.candles import SECONDS_PER_DAY, DailyCandle, HistoryEnd, PoolFetch, StudySubject
lazy from meme_scanner.domain.chain import Chain
lazy from meme_scanner.domain.dataset import CoinProfile
lazy from meme_scanner.domain.market import TokenIdentity, TokenRef
lazy from meme_scanner.domain.trading import LaunchedCoin
lazy from meme_scanner.settings import ApiHost
lazy from meme_scanner.sources.finding import LookupFinder
lazy from meme_scanner.sources.http import HttpGatewayError, api_path
lazy from meme_scanner.sources.ports import (
    ActivityOracle,
    DailyChangeSource,
    JsonFetcher,
    LaunchSource,
    PriceBarSource,
    ProfileSource,
    SpotPriceSource,
    TokenCandleSource,
)

logger = logging.getLogger(__name__)

MILLISECONDS = 1000
DAILY_INTERVAL = "1_DAY"
PRICE_CHART = "price"
SERIES = "jupiter"
USD = "usd"


class _Schema(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True)


class JupiterCandle(_Schema):
    time: int
    close: float
    volume: float

    def daily(self) -> DailyCandle:
        return DailyCandle(day=self.time // SECONDS_PER_DAY, close=self.close, volume_usd=self.volume)

    def bar(self) -> PriceBar:
        return PriceBar(close=self.close, volume=self.volume)


class JupiterChart(_Schema):
    candles: list[JupiterCandle]

    def daily(self) -> tuple[DailyCandle, ...]:
        return tuple(c.daily() for c in self.candles)

    def bars(self) -> tuple[PriceBar, ...]:
        return tuple(c.bar() for c in sorted(self.candles, key=lambda c: c.time))


_CHART = TypeAdapter(JupiterChart)


class ChartParam(StrEnum):
    INTERVAL = "interval"
    UNTIL = "to"
    COUNT = "candles"
    KIND = "type"
    QUOTE = "quote"


def day_number(moment: date) -> int:
    return (moment - date(1970, 1, 1)).days


class JupiterCharts(TokenCandleSource):
    def __init__(
        self,
        gateway: JsonFetcher,
        ttl: timedelta,
        page_size: int,
        horizon: date,
        clock: Callable[[], datetime],
    ) -> None:
        self._gateway = gateway
        self._ttl = ttl
        self._page_size = page_size
        self._horizon_day = day_number(horizon)
        self._clock = clock

    @property
    @override
    def series(self) -> str:
        return SERIES

    @override
    def supports(self, chain: Chain) -> bool:
        return chain.has_jupiter_charts

    @override
    async def fetch(self, subject: StudySubject, stop_day: int) -> PoolFetch:
        collected: dict[int, DailyCandle] = {}
        until_day = int(self._clock().timestamp()) // SECONDS_PER_DAY + 1
        while True:
            page = await self._page(subject.token.address, until_day)
            if not page:
                return self._result(collected, self._end_of(collected))
            collected.update({c.day: c for c in page})
            oldest = min(c.day for c in page)
            if oldest <= stop_day:
                return self._result(collected, HistoryEnd.REACHED_START)
            if len(page) < self._page_size or oldest >= until_day:
                return self._result(collected, self._end_of(collected))
            until_day = oldest

    def _end_of(self, collected: dict[int, DailyCandle]) -> HistoryEnd:
        oldest = min(collected, default=None)
        if oldest is not None and oldest <= self._horizon_day:
            return HistoryEnd.HORIZON
        return HistoryEnd.NO_OLDER_DATA

    async def _page(self, address: str, until_day: int) -> tuple[DailyCandle, ...]:
        params = {
            ChartParam.INTERVAL.value: DAILY_INTERVAL,
            ChartParam.UNTIL.value: str(until_day * SECONDS_PER_DAY * MILLISECONDS),
            ChartParam.COUNT.value: str(self._page_size),
            ChartParam.KIND.value: PRICE_CHART,
            ChartParam.QUOTE.value: USD,
        }
        chart = await self._gateway.get(
            ApiHost.JUPITER, api_path("v2", "charts", address), params, self._ttl, _CHART
        )
        return chart.daily()

    @staticmethod
    def _result(collected: dict[int, DailyCandle], end: HistoryEnd) -> PoolFetch:
        return PoolFetch(candles=tuple(collected[day] for day in sorted(collected)), end=end)


class JupiterAsset(_Schema):
    id: str


class JupiterBundlers(_Schema):
    holding_pct: float | None = Field(default=None, alias="holdingPct")


class JupiterAudit(_Schema):
    bot_holders_pct: float | None = Field(default=None, alias="botHoldersPercentage")
    dev_balance_pct: float | None = Field(default=None, alias="devBalancePercentage")
    dev_mints: int | None = Field(default=None, alias="devMints")
    bundlers: JupiterBundlers | None = Field(default=None, alias="bundlerStats")


class JupiterStats(_Schema):
    price_change_pct: float | None = Field(default=None, alias="priceChange")


class JupiterAssetDetail(_Schema):
    id: str
    name: str = ""
    symbol: str = ""
    twitter: str | None = None
    telegram: str | None = None
    website: str | None = None
    dev: str | None = None
    organic_score: float | None = Field(default=None, alias="organicScore")
    launchpad: str | None = None
    audit: JupiterAudit | None = None
    stats_24h: JupiterStats | None = Field(default=None, alias="stats24h")
    usd_price: float | None = Field(default=None, alias="usdPrice")

    @property
    def change_24h_pct(self) -> float | None:
        return None if self.stats_24h is None else self.stats_24h.price_change_pct

    def profile(self) -> CoinProfile:
        return CoinProfile(
            mint=self.id,
            name=self.name,
            symbol=self.symbol,
            has_twitter=self.twitter is not None,
            has_telegram=self.telegram is not None,
            has_website=self.website is not None,
            launchpad=self.launchpad,
            creator=self.dev,
        )

    def activity(self) -> TokenActivity:
        audit = self.audit or JupiterAudit()
        return TokenActivity(
            organic_score=self.organic_score,
            bot_holders_pct=audit.bot_holders_pct,
            bundled_holding_pct=None if audit.bundlers is None else audit.bundlers.holding_pct,
            dev_holding_pct=audit.dev_balance_pct,
            dev_launches=audit.dev_mints,
            launchpad=self.launchpad,
        )


_ASSET_DETAILS = TypeAdapter(list[JupiterAssetDetail])
MINT_SEPARATOR = ","


_ASSETS = TypeAdapter(list[JupiterAsset])


class SearchParam(StrEnum):
    QUERY = "query"


class JupiterTokenSearch(LookupFinder):
    def __init__(self, gateway: JsonFetcher, ttl: timedelta) -> None:
        self._gateway = gateway
        self._ttl = ttl

    @override
    def _lookups(self, queries: Sequence[str]) -> Sequence[Awaitable[tuple[TokenRef, ...]]]:
        return [self._search(query) for query in queries]

    async def _search(self, query: str) -> tuple[TokenRef, ...]:
        path = api_path("v1", "assets", "search")
        assets = await self._gateway.get(
            ApiHost.JUPITER, path, {SearchParam.QUERY.value: query}, self._ttl, _ASSETS
        )
        return tuple(TokenRef(chain=Chain.SOLANA, address=asset.id) for asset in assets)


class JupiterActivity(ActivityOracle):
    def __init__(self, gateway: JsonFetcher, ttl: timedelta, batch_size: int) -> None:
        self._gateway = gateway
        self._ttl = ttl
        self._batch_size = batch_size

    @override
    def supports(self, chain: Chain) -> bool:
        return chain.has_jupiter_assets

    @override
    async def lookup(self, tokens: Sequence[TokenIdentity]) -> dict[TokenRef, TokenActivity]:
        mints = list(dict.fromkeys(t.address for t in tokens if self.supports(t.chain)))
        size = self._batch_size
        batches = await asyncio.gather(
            *(self._batch(mints[i : i + size]) for i in range(0, len(mints), size))
        )
        wanted = frozenset(mints)
        return {
            TokenRef(chain=Chain.SOLANA, address=asset.id): asset.activity()
            for batch in batches
            for asset in batch
            if asset.id in wanted
        }

    async def _batch(self, mints: Sequence[str]) -> list[JupiterAssetDetail]:
        path = api_path("v1", "assets", "search")
        params = {SearchParam.QUERY.value: MINT_SEPARATOR.join(mints)}
        try:
            return await self._gateway.get(ApiHost.JUPITER, path, params, self._ttl, _ASSET_DETAILS)
        except HttpGatewayError as error:
            logger.warning("Jupiter signals unavailable for %d tokens: %s", len(mints), error)
            return []


class JupiterProfiles(ProfileSource):
    def __init__(self, gateway: JsonFetcher, ttl: timedelta, batch_size: int) -> None:
        self._gateway = gateway
        self._ttl = ttl
        self._batch_size = batch_size

    @override
    async def lookup(self, mints: Sequence[str]) -> tuple[CoinProfile, ...]:
        size = self._batch_size
        batches = await asyncio.gather(
            *(self._batch(mints[i : i + size]) for i in range(0, len(mints), size))
        )
        wanted = frozenset(mints)
        return tuple(asset.profile() for batch in batches for asset in batch if asset.id in wanted)

    async def _batch(self, mints: Sequence[str]) -> list[JupiterAssetDetail]:
        params = {SearchParam.QUERY.value: MINT_SEPARATOR.join(mints)}
        try:
            return await self._gateway.get(
                ApiHost.JUPITER, api_path("v1", "assets", "search"), params, self._ttl, _ASSET_DETAILS
            )
        except HttpGatewayError as error:
            logger.warning("Jupiter profiles unavailable for %d coins: %s", len(mints), error)
            return []


class LaunchAudit(_Schema):
    mint_disabled: bool = Field(default=False, alias="mintAuthorityDisabled")
    freeze_disabled: bool = Field(default=False, alias="freezeAuthorityDisabled")


class LaunchAsset(_Schema):
    id: str
    name: str = ""
    symbol: str = ""
    created_at: datetime | None = Field(default=None, alias="createdAt")
    audit: LaunchAudit | None = None

    def coin(self) -> LaunchedCoin | None:
        if self.created_at is None:
            return None
        audit = self.audit or LaunchAudit()
        return LaunchedCoin(
            mint=self.id,
            symbol=self.symbol,
            name=self.name,
            created_at=self.created_at,
            authorities_revoked=audit.mint_disabled and audit.freeze_disabled,
        )


_LAUNCHES = TypeAdapter(list[LaunchAsset])


class MinuteCandle(_Schema):
    time: int
    open: float


class MinuteChart(_Schema):
    candles: list[MinuteCandle] = Field(default_factory=list)

    def first_open(self) -> float | None:
        first = min(self.candles, key=lambda c: c.time, default=None)
        return None if first is None else first.open


_MINUTES = TypeAdapter(MinuteChart)
MINUTE_INTERVAL = "1_MINUTE"
SECONDS_PER_MINUTE = 60
LAUNCH_WINDOW_MINUTES = 60
UNCACHED = timedelta(0)


class JupiterLaunches(LaunchSource):
    def __init__(self, gateway: JsonFetcher) -> None:
        self._gateway = gateway

    @override
    async def search(self, queries: Sequence[str]) -> tuple[LaunchedCoin, ...]:
        found = await asyncio.gather(*(self._query(q) for q in queries))
        unique = {c.mint: c for batch in found for c in batch}
        return tuple(unique.values())

    @override
    async def launch_price(self, coin: LaunchedCoin) -> float | None:
        start = int(coin.created_at.timestamp())
        params = {
            ChartParam.INTERVAL.value: MINUTE_INTERVAL,
            ChartParam.UNTIL.value: str((start + LAUNCH_WINDOW_MINUTES * SECONDS_PER_MINUTE) * MILLISECONDS),
            ChartParam.COUNT.value: str(LAUNCH_WINDOW_MINUTES + 1),
            ChartParam.KIND.value: PRICE_CHART,
            ChartParam.QUOTE.value: USD,
        }
        chart = await self._gateway.get(
            ApiHost.JUPITER, api_path("v2", "charts", coin.mint), params, UNCACHED, _MINUTES
        )
        return chart.first_open()

    async def _query(self, query: str) -> tuple[LaunchedCoin, ...]:
        params = {SearchParam.QUERY.value: query}
        try:
            assets = await self._gateway.get(
                ApiHost.JUPITER, api_path("v1", "assets", "search"), params, UNCACHED, _LAUNCHES
            )
        except HttpGatewayError as error:
            logger.warning("launch search for %s failed this cycle: %s", query, error)
            return ()
        return tuple(c for a in assets if (c := a.coin()) is not None)


class JupiterAssetStats(DailyChangeSource, SpotPriceSource):
    def __init__(self, gateway: JsonFetcher, batch_size: int) -> None:
        self._gateway = gateway
        self._batch_size = batch_size

    @override
    async def changes(self, mints: Sequence[str]) -> dict[str, float]:
        return {
            asset.id: change
            for asset in await self._details(mints)
            if (change := asset.change_24h_pct) is not None
        }

    @override
    async def prices(self, mints: Sequence[str]) -> dict[str, float]:
        return {
            asset.id: price for asset in await self._details(mints) if (price := asset.usd_price) is not None
        }

    async def _details(self, mints: Sequence[str]) -> list[JupiterAssetDetail]:
        size = self._batch_size
        batches = await asyncio.gather(
            *(self._batch(mints[i : i + size]) for i in range(0, len(mints), size))
        )
        wanted = frozenset(mints)
        return [asset for batch in batches for asset in batch if asset.id in wanted]

    async def _batch(self, mints: Sequence[str]) -> list[JupiterAssetDetail]:
        params = {SearchParam.QUERY.value: MINT_SEPARATOR.join(mints)}
        return await self._gateway.get(
            ApiHost.JUPITER, api_path("v1", "assets", "search"), params, UNCACHED, _ASSET_DETAILS
        )


def chart_interval(size: BarSize) -> str:
    match size:
        case BarSize.MINUTE:
            return MINUTE_INTERVAL
        case BarSize.QUARTER_HOUR:
            return "15_MINUTE"
        case BarSize.HOUR:
            return "1_HOUR"


class JupiterPriceBars(PriceBarSource):
    def __init__(self, gateway: JsonFetcher, clock: Callable[[], datetime]) -> None:
        self._gateway = gateway
        self._clock = clock

    @override
    async def bars(self, mint: str, size: BarSize, count: int) -> tuple[PriceBar, ...]:
        params = {
            ChartParam.INTERVAL.value: chart_interval(size),
            ChartParam.UNTIL.value: str(int(self._clock().timestamp() * MILLISECONDS)),
            ChartParam.COUNT.value: str(count),
            ChartParam.KIND.value: PRICE_CHART,
            ChartParam.QUOTE.value: USD,
        }
        chart = await self._gateway.get(
            ApiHost.JUPITER, api_path("v2", "charts", mint), params, UNCACHED, _CHART
        )
        return chart.bars()
