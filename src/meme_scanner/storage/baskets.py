lazy from datetime import datetime
lazy from typing import override

lazy from sqlalchemy import delete, select

lazy from meme_scanner.domain.basket import BasketOrder, BasketRound
lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.models import BasketOrderRecord, BasketRoundRecord
lazy from meme_scanner.storage.ports import BasketBook


class StoredBasketBook(BasketBook):
    def __init__(self, database: Database, *, live: bool) -> None:
        self._database = database
        self._live = live

    @override
    async def rounds(self) -> tuple[BasketRound, ...]:
        orders_query = (
            select(BasketOrderRecord)
            .where(BasketOrderRecord.live == self._live)
            .order_by(BasketOrderRecord.at, BasketOrderRecord.position)
        )
        rounds_query = (
            select(BasketRoundRecord)
            .where(BasketRoundRecord.live == self._live)
            .order_by(BasketRoundRecord.at)
        )
        async with self._database.transaction() as session:
            orders: dict[datetime, list[BasketOrder]] = {}
            for row in await session.scalars(orders_query):
                orders.setdefault(row.at, []).append(row.to_order())
            return tuple(r.to_round(tuple(orders.get(r.at, ()))) for r in await session.scalars(rounds_query))

    @override
    async def save(self, basket_round: BasketRound) -> None:
        async with self._database.transaction() as session:
            await session.merge(BasketRoundRecord.of(basket_round, live=self._live))
            await session.execute(
                delete(BasketOrderRecord).where(
                    BasketOrderRecord.at == basket_round.at, BasketOrderRecord.live == self._live
                )
            )
            session.add_all(
                BasketOrderRecord.of(basket_round.at, position, order, live=self._live)
                for position, order in enumerate(basket_round.orders)
            )
