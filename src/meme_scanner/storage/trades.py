lazy from typing import override

lazy from sqlalchemy import delete, select, update

lazy from meme_scanner.domain.trading import Holding, TradeFill
lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.models import TradeFillRecord, TradeHoldingRecord
lazy from meme_scanner.storage.ports import TradeBook


class StoredTradeBook(TradeBook):
    def __init__(self, database: Database, *, live: bool) -> None:
        self._database = database
        self._live = live

    @override
    async def holdings(self) -> tuple[Holding, ...]:
        query = select(TradeHoldingRecord).where(TradeHoldingRecord.live == self._live)
        async with self._database.transaction() as session:
            return tuple(r.to_holding() for r in await session.scalars(query))

    @override
    async def record(self, fill: TradeFill, holding: Holding | None) -> None:
        async with self._database.transaction() as session:
            session.add(TradeFillRecord.of(fill))
            if holding is None:
                await session.execute(
                    delete(TradeHoldingRecord).where(
                        TradeHoldingRecord.mint == fill.mint, TradeHoldingRecord.live == self._live
                    )
                )
            else:
                await session.merge(TradeHoldingRecord.of(holding))

    @override
    async def track(self, holding: Holding) -> None:
        tracked = (
            update(TradeHoldingRecord)
            .where(TradeHoldingRecord.mint == holding.mint, TradeHoldingRecord.live == self._live)
            .values(peak_price_usd=holding.peak_price_usd, trail_checked_at=holding.trail_checked_at)
        )
        async with self._database.transaction() as session:
            await session.execute(tracked)

    @override
    async def fills(self) -> tuple[TradeFill, ...]:
        query = select(TradeFillRecord).where(TradeFillRecord.live == self._live).order_by(TradeFillRecord.id)
        async with self._database.transaction() as session:
            return tuple(r.to_fill() for r in await session.scalars(query))
