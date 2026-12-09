lazy import asyncio
lazy import logging
lazy from collections.abc import Awaitable, Callable
lazy from datetime import datetime
lazy from typing import override

lazy from meme_scanner.domain.candles import (
    SECONDS_PER_DAY,
    CandleHistory,
    PoolFetch,
    PoolHistory,
    PoolKey,
    PoolReach,
    StudySubject,
)
lazy from meme_scanner.sources.http import HttpGatewayError
lazy from meme_scanner.sources.ports import CandleArchive, PoolCandleSource, TokenCandleSource
lazy from meme_scanner.storage.ports import CandleRepository

logger = logging.getLogger(__name__)

NOTHING_STORED = "nothing stored"


class CandleHistoryUnavailableError(Exception):
    def __init__(self, symbol: str, reasons: list[str]) -> None:
        super().__init__(f"no pool of {symbol} has candle history: {'; '.join(reasons)}")


type SeriesFetch = Callable[[int], Awaitable[PoolFetch]]


class StoredCandleArchive(CandleArchive):
    def __init__(
        self,
        token_source: TokenCandleSource,
        pool_source: PoolCandleSource,
        store: CandleRepository,
        clock: Callable[[], datetime],
        *,
        offline: bool,
    ) -> None:
        self._token_source = token_source
        self._pool_source = pool_source
        self._store = store
        self._clock = clock
        self._offline = offline

    @override
    async def daily_history(self, subject: StudySubject, since_day: int) -> CandleHistory:
        reasons: list[str] = []
        if self._token_source.supports(subject.token.chain):
            whole = await self._series(
                subject,
                PoolKey.token_series(subject, self._token_source.series),
                lambda stop_day: self._token_source.fetch(subject, stop_day),
                since_day,
            )
            if isinstance(whole, PoolHistory) and whole.candles:
                return CandleHistory.from_pools(subject, [whole])
            reasons.append(self._reason(whole))
        outcomes = await asyncio.gather(
            *(
                self._series(
                    subject,
                    PoolKey.of(subject, pool),
                    lambda stop_day, pool=pool: self._pool_source.fetch(subject, pool, stop_day),
                    since_day,
                )
                for pool in subject.pools
            )
        )
        histories = [o for o in outcomes if isinstance(o, PoolHistory)]
        if not any(h.candles for h in histories):
            reasons.extend(self._reason(o) for o in outcomes)
            raise CandleHistoryUnavailableError(subject.token.symbol, reasons)
        return CandleHistory.from_pools(subject, histories)

    @staticmethod
    def _reason(outcome: PoolHistory | HttpGatewayError) -> str:
        return str(outcome) if isinstance(outcome, HttpGatewayError) else NOTHING_STORED

    async def _series(
        self, subject: StudySubject, key: PoolKey, fetch: SeriesFetch, since_day: int
    ) -> PoolHistory | HttpGatewayError:
        stored = await self._store.load(key)
        truncated = stored.reach is not None and stored.reach.truncates(since_day)
        if self._offline:
            return PoolHistory(candles=stored.candles, truncated=truncated)
        known = stored.reach
        covered = known if known is not None and known.covers(since_day) else None
        last_day = stored.last_day
        stop_day = last_day if covered is not None and last_day is not None else since_day
        try:
            fetched = await fetch(stop_day)
        except HttpGatewayError as error:
            if stored.candles:
                logger.warning("using stored history for %s of %s: %s", key.pool, subject.token.symbol, error)
                return PoolHistory(candles=stored.candles, truncated=truncated)
            logger.warning("skipping %s of %s: %s", key.pool, subject.token.symbol, error)
            return error
        reach = (
            covered
            if covered is not None
            else PoolReach(
                oldest_day=min((c.day for c in fetched.candles), default=stop_day), end=fetched.end
            )
        )
        today = int(self._clock().timestamp()) // SECONDS_PER_DAY
        await self._store.save(key, tuple(c for c in fetched.candles if c.day < today), reach)
        merged = {c.day: c for c in stored.candles} | {c.day: c for c in fetched.candles}
        return PoolHistory(
            candles=tuple(merged[day] for day in sorted(merged)), truncated=reach.truncates(since_day)
        )
