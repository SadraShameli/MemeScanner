lazy from typing import override

lazy from sqlalchemy import case, func, select
lazy from sqlalchemy.dialects.sqlite import insert

lazy from meme_scanner.domain.candles import DailyCandle, PoolKey, PoolReach, StoredPool
lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.models import PoolReachRecord, StoredCandle
lazy from meme_scanner.storage.ports import CandleRepository


class CandleStore(CandleRepository):
    def __init__(self, database: Database) -> None:
        self._database = database

    @override
    async def load(self, key: PoolKey) -> StoredPool:
        candles = (
            select(StoredCandle)
            .where(
                StoredCandle.network == key.network,
                StoredCandle.pool == key.pool,
                StoredCandle.token == key.token,
            )
            .order_by(StoredCandle.day)
        )
        async with self._database.transaction() as session:
            rows = (await session.scalars(candles)).all()
            reach = await session.get(PoolReachRecord, (key.network, key.pool, key.token))
            return StoredPool(
                candles=tuple(DailyCandle(day=r.day, close=r.close, volume_usd=r.volume_usd) for r in rows),
                reach=None if reach is None else PoolReach(oldest_day=reach.oldest_day, end=reach.end),
            )

    @override
    async def series(self, network: str, pool: str) -> dict[str, tuple[DailyCandle, ...]]:
        query = (
            select(StoredCandle)
            .where(StoredCandle.network == network, StoredCandle.pool == pool)
            .order_by(StoredCandle.token, StoredCandle.day)
        )
        found: dict[str, list[DailyCandle]] = {}
        async with self._database.transaction() as session:
            for row in await session.scalars(query):
                found.setdefault(row.token, []).append(
                    DailyCandle(day=row.day, close=row.close, volume_usd=row.volume_usd)
                )
        return {token: tuple(candles) for token, candles in found.items()}

    @override
    async def reached(self, network: str, pool: str) -> frozenset[str]:
        query = select(PoolReachRecord.token).where(
            PoolReachRecord.network == network, PoolReachRecord.pool == pool
        )
        async with self._database.transaction() as session:
            return frozenset(await session.scalars(query))

    @override
    async def volumes(
        self, network: str, tokens: frozenset[str], first_day: int, last_day: int
    ) -> dict[str, float]:
        per_pool = (
            select(StoredCandle.token, func.sum(StoredCandle.volume_usd).label("volume"))
            .where(
                StoredCandle.network == network,
                StoredCandle.token.in_(tokens),
                StoredCandle.day >= first_day,
                StoredCandle.day <= last_day,
            )
            .group_by(StoredCandle.token, StoredCandle.pool)
        )
        found: dict[str, float] = {}
        async with self._database.transaction() as session:
            for token, volume in await session.execute(per_pool):
                found[token] = max(found.get(token, 0.0), volume)
        return found

    @override
    async def save(self, key: PoolKey, candles: tuple[DailyCandle, ...], reach: PoolReach) -> None:
        async with self._database.transaction() as session:
            if candles:
                upsert = insert(StoredCandle).values(
                    [
                        {
                            StoredCandle.network: key.network,
                            StoredCandle.pool: key.pool,
                            StoredCandle.token: key.token,
                            StoredCandle.day: c.day,
                            StoredCandle.close: c.close,
                            StoredCandle.volume_usd: c.volume_usd,
                        }
                        for c in candles
                    ]
                )
                await session.execute(
                    upsert.on_conflict_do_update(
                        set_={
                            StoredCandle.close: upsert.excluded.close,
                            StoredCandle.volume_usd: upsert.excluded.volume_usd,
                        }
                    )
                )
            widen = insert(PoolReachRecord).values(
                {
                    PoolReachRecord.network: key.network,
                    PoolReachRecord.pool: key.pool,
                    PoolReachRecord.token: key.token,
                    PoolReachRecord.oldest_day: reach.oldest_day,
                    PoolReachRecord.end: reach.end,
                }
            )
            await session.execute(
                widen.on_conflict_do_update(
                    set_={
                        PoolReachRecord.oldest_day: func.min(
                            PoolReachRecord.oldest_day, widen.excluded.oldest_day
                        ),
                        PoolReachRecord.end: case(
                            (widen.excluded.oldest_day <= PoolReachRecord.oldest_day, widen.excluded.end),
                            else_=PoolReachRecord.end,
                        ),
                    }
                )
            )
