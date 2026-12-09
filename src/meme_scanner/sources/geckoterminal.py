lazy import logging
lazy from collections.abc import Awaitable, Sequence
lazy from dataclasses import dataclass
lazy from datetime import timedelta
lazy from enum import StrEnum
lazy from http import HTTPStatus
lazy from typing import override

lazy from pydantic import BaseModel, ConfigDict, TypeAdapter

lazy from meme_scanner.domain.candles import SECONDS_PER_DAY, DailyCandle, HistoryEnd, PoolFetch, StudySubject
lazy from meme_scanner.domain.chain import Chain
lazy from meme_scanner.domain.market import TokenRef
lazy from meme_scanner.settings import ApiHost
lazy from meme_scanner.sources.finding import LookupFinder
lazy from meme_scanner.sources.http import UpstreamStatusError, api_path
lazy from meme_scanner.sources.ports import JsonFetcher, PoolCandleSource

type OhlcvRow = tuple[float, float, float, float, float, float]

logger = logging.getLogger(__name__)


class _Schema(BaseModel):
    model_config = ConfigDict(frozen=True)


class GeckoOhlcvAttributes(_Schema):
    ohlcv_list: list[OhlcvRow]


class GeckoOhlcvData(_Schema):
    attributes: GeckoOhlcvAttributes


class GeckoOhlcvResponse(_Schema):
    data: GeckoOhlcvData

    def candles(self) -> tuple[DailyCandle, ...]:
        return tuple(
            DailyCandle(day=int(ts) // SECONDS_PER_DAY, close=close, volume_usd=volume)
            for ts, _open, _high, _low, close, volume in self.data.attributes.ohlcv_list
        )


_OHLCV = TypeAdapter(GeckoOhlcvResponse)
DAILY_AGGREGATE = "1"
USD = "usd"


class GeckoParam(StrEnum):
    AGGREGATE = "aggregate"
    LIMIT = "limit"
    CURRENCY = "currency"
    PRICE_SUBJECT = "token"
    BEFORE = "before_timestamp"


@dataclass(frozen=True, slots=True)
class OhlcvQuery:
    token: str
    limit: int
    before: int | None

    def params(self) -> dict[str, str]:
        params = {
            GeckoParam.AGGREGATE.value: DAILY_AGGREGATE,
            GeckoParam.LIMIT.value: str(self.limit),
            GeckoParam.CURRENCY.value: USD,
            GeckoParam.PRICE_SUBJECT.value: self.token,
        }
        if self.before is not None:
            params[GeckoParam.BEFORE.value] = str(self.before)
        return params


class GeckoTerminalPools(PoolCandleSource):
    def __init__(self, gateway: JsonFetcher, ttl: timedelta, page_size: int) -> None:
        self._gateway = gateway
        self._ttl = ttl
        self._page_size = page_size

    @override
    async def fetch(self, subject: StudySubject, pool: str, stop_day: int) -> PoolFetch:
        collected: dict[int, DailyCandle] = {}
        before: int | None = None
        while True:
            try:
                page = await self._page(subject, pool, before)
            except UpstreamStatusError as error:
                if before is None or error.status != HTTPStatus.UNAUTHORIZED:
                    raise
                logger.info("history horizon reached for pool %s of %s", pool, subject.token.symbol)
                return self._result(collected, HistoryEnd.HORIZON)
            if not page:
                return self._result(collected, HistoryEnd.NO_OLDER_DATA)
            collected.update({c.day: c for c in page})
            oldest = min(c.day for c in page)
            if oldest <= stop_day:
                return self._result(collected, HistoryEnd.REACHED_START)
            if before is not None and oldest * SECONDS_PER_DAY >= before:
                return self._result(collected, HistoryEnd.NO_OLDER_DATA)
            before = oldest * SECONDS_PER_DAY

    async def _page(self, subject: StudySubject, pool: str, before: int | None) -> tuple[DailyCandle, ...]:
        params = OhlcvQuery(token=subject.token.address, limit=self._page_size, before=before).params()
        network = subject.token.chain.gecko_network
        path = api_path("api", "v2", "networks", network, "pools", pool, "ohlcv", "day")
        response = await self._gateway.get(ApiHost.GECKOTERMINAL, path, params, self._ttl, _OHLCV)
        return response.candles()

    @staticmethod
    def _result(collected: dict[int, DailyCandle], end: HistoryEnd) -> PoolFetch:
        return PoolFetch(candles=tuple(collected[day] for day in sorted(collected)), end=end)


class GeckoRelation(_Schema):
    id: str


class GeckoRelationship(_Schema):
    data: GeckoRelation


class GeckoPoolRelationships(_Schema):
    base_token: GeckoRelationship


class GeckoPool(_Schema):
    relationships: GeckoPoolRelationships

    def base_token(self) -> TokenRef | None:
        network, separator, address = self.relationships.base_token.data.id.partition(GECKO_ID_SEPARATOR)
        chain = Chain.from_gecko_network(network)
        if not separator or chain is None:
            return None
        return TokenRef(chain=chain, address=address)


class GeckoPoolSearch(_Schema):
    data: list[GeckoPool]


_POOL_SEARCH = TypeAdapter(GeckoPoolSearch)
GECKO_ID_SEPARATOR = "_"


class GeckoSearchParam(StrEnum):
    QUERY = "query"
    PAGE = "page"


class GeckoTerminalSearch(LookupFinder):
    def __init__(self, gateway: JsonFetcher, ttl: timedelta, pages: int, chains: frozenset[Chain]) -> None:
        self._gateway = gateway
        self._ttl = ttl
        self._pages = pages
        self._chains = chains

    @override
    def _lookups(self, queries: Sequence[str]) -> Sequence[Awaitable[tuple[TokenRef, ...]]]:
        return [self._page(query, page) for query in queries for page in range(1, self._pages + 1)]

    async def _page(self, query: str, page: int) -> tuple[TokenRef, ...]:
        params = {GeckoSearchParam.QUERY.value: query, GeckoSearchParam.PAGE.value: str(page)}
        path = api_path("api", "v2", "search", "pools")
        found = await self._gateway.get(ApiHost.GECKOTERMINAL, path, params, self._ttl, _POOL_SEARCH)
        refs = (pool.base_token() for pool in found.data)
        return tuple(ref for ref in refs if ref is not None and ref.chain in self._chains)
