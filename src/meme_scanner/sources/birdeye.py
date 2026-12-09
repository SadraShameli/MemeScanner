lazy import logging
lazy from collections.abc import Callable
lazy from datetime import datetime, timedelta
lazy from enum import StrEnum
lazy from typing import override

lazy from pydantic import BaseModel, ConfigDict, TypeAdapter

lazy from meme_scanner.domain.candles import SECONDS_PER_DAY, DailyCandle, HistoryEnd, PoolFetch, StudySubject
lazy from meme_scanner.domain.chain import Chain
lazy from meme_scanner.settings import ApiHost
lazy from meme_scanner.sources.http import api_path
lazy from meme_scanner.sources.ports import JsonFetcher, TokenCandleSource

logger = logging.getLogger(__name__)

API_KEY_HEADER = "X-API-KEY"
CHAIN_HEADER = "x-chain"
DAILY = "1D"


class _Schema(BaseModel):
    model_config = ConfigDict(frozen=True)


class BirdeyeCandle(_Schema):
    unix_time: int
    c: float
    v_usd: float

    def daily(self) -> DailyCandle:
        return DailyCandle(day=self.unix_time // SECONDS_PER_DAY, close=self.c, volume_usd=self.v_usd)


class BirdeyeCandles(_Schema):
    items: list[BirdeyeCandle]


class BirdeyeOhlcv(_Schema):
    data: BirdeyeCandles


_OHLCV = TypeAdapter(BirdeyeOhlcv)


class OhlcvParam(StrEnum):
    ADDRESS = "address"
    INTERVAL = "type"
    FROM = "time_from"
    UNTIL = "time_to"


SERIES = "birdeye"


MISSING_KEY_WARNING = (
    "MEME_SCANNER_BIRDEYE_API_KEY is not set: price history before 14 June 2024, and EVM history "
    "older than 180 days, is skipped"
)


def birdeye_credentials(api_key: str) -> dict[ApiHost, dict[str, str]]:
    return {ApiHost.BIRDEYE: {API_KEY_HEADER: api_key}} if api_key else {}


def birdeye_layers(
    gateway: JsonFetcher, api_key: str, ttl: timedelta, clock: Callable[[], datetime]
) -> tuple[TokenCandleSource, ...]:
    if not api_key:
        logger.warning(MISSING_KEY_WARNING)
        return ()
    return (BirdeyeCharts(gateway, ttl, clock),)


class BirdeyeCharts(TokenCandleSource):
    def __init__(self, gateway: JsonFetcher, ttl: timedelta, clock: Callable[[], datetime]) -> None:
        self._gateway = gateway
        self._ttl = ttl
        self._clock = clock

    @property
    @override
    def series(self) -> str:
        return SERIES

    @override
    def supports(self, chain: Chain) -> bool:
        return True

    @override
    async def fetch(self, subject: StudySubject, stop_day: int) -> PoolFetch:
        until_day = int(self._clock().timestamp()) // SECONDS_PER_DAY + 1
        params = {
            OhlcvParam.ADDRESS.value: subject.token.address,
            OhlcvParam.INTERVAL.value: DAILY,
            OhlcvParam.FROM.value: str(stop_day * SECONDS_PER_DAY),
            OhlcvParam.UNTIL.value: str(until_day * SECONDS_PER_DAY),
        }
        response = await self._gateway.get(
            ApiHost.BIRDEYE,
            api_path("defi", "v3", "ohlcv"),
            params,
            self._ttl,
            _OHLCV,
            headers={CHAIN_HEADER: subject.token.chain.birdeye_chain},
        )
        by_day = {c.day: c for c in (item.daily() for item in response.data.items)}
        candles = tuple(by_day[day] for day in sorted(by_day))
        reached = bool(candles) and candles[0].day <= stop_day
        return PoolFetch(
            candles=candles, end=HistoryEnd.REACHED_START if reached else HistoryEnd.NO_OLDER_DATA
        )
