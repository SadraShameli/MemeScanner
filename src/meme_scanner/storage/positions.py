lazy from datetime import datetime
lazy from typing import override

lazy from sqlalchemy import select
lazy from sqlalchemy.dialects.sqlite import insert

lazy from meme_scanner.domain.market import TokenRef
lazy from meme_scanner.domain.position import Position
lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.models import PositionRecord
lazy from meme_scanner.storage.ports import PositionBook


class StoredPositionBook(PositionBook):
    def __init__(self, database: Database) -> None:
        self._database = database

    @override
    async def open(self, position: Position, opened_at: datetime) -> None:
        row = insert(PositionRecord).values(
            {
                PositionRecord.chain: position.token.chain,
                PositionRecord.address: position.token.address,
                PositionRecord.entry_price_usd: position.entry_price_usd,
                PositionRecord.take_profit_multiple: position.take_profit_multiple,
                PositionRecord.stop_multiple: position.stop_multiple,
                PositionRecord.opened_at: opened_at,
            }
        )
        async with self._database.transaction() as session:
            await session.execute(
                row.on_conflict_do_update(
                    set_={
                        PositionRecord.entry_price_usd: row.excluded.entry_price_usd,
                        PositionRecord.take_profit_multiple: row.excluded.take_profit_multiple,
                        PositionRecord.stop_multiple: row.excluded.stop_multiple,
                        PositionRecord.opened_at: row.excluded.opened_at,
                    }
                )
            )

    @override
    async def close(self, token: TokenRef) -> bool:
        async with self._database.transaction() as session:
            record = await session.get(PositionRecord, (token.chain, token.address))
            if record is None:
                return False
            await session.delete(record)
            return True

    @override
    async def all(self) -> tuple[Position, ...]:
        async with self._database.transaction() as session:
            return tuple(r.to_position() for r in await session.scalars(select(PositionRecord)))
