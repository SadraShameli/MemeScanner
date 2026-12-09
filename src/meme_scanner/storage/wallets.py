lazy from typing import override

lazy from sqlalchemy import delete, select
lazy from sqlalchemy.dialects.sqlite import insert

lazy from meme_scanner.domain.wallets import (
    EarlyBuy,
    EventPosition,
    EventRead,
    TracedCoin,
    WalletPosition,
    WalletWindow,
    WindowPosition,
)
lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.models import (
    EarlyBuyRecord,
    EventPositionRecord,
    EventReadRecord,
    TracedCoinRecord,
    WalletPositionRecord,
    WalletWindowRecord,
    WindowPositionRecord,
)
lazy from meme_scanner.storage.ports import WalletRepository

INSERT_CHUNK = 2_000


class StoredWallets(WalletRepository):
    def __init__(self, database: Database) -> None:
        self._database = database

    @override
    async def save_trace(self, coin: TracedCoin, buys: tuple[EarlyBuy, ...]) -> None:
        async with self._database.transaction() as session:
            await session.merge(TracedCoinRecord.of(coin))
            if buys:
                rows = insert(EarlyBuyRecord).values(
                    [
                        {
                            EarlyBuyRecord.mint: b.mint,
                            EarlyBuyRecord.wallet: b.wallet,
                            EarlyBuyRecord.slot_offset: b.slot_offset,
                            EarlyBuyRecord.tokens: b.tokens,
                            EarlyBuyRecord.sol_spent: b.sol_spent,
                            EarlyBuyRecord.sniper: b.sniper,
                            EarlyBuyRecord.creator: b.creator,
                        }
                        for b in buys
                    ]
                )
                await session.execute(rows.on_conflict_do_nothing())

    @override
    async def traced_coins(self) -> tuple[TracedCoin, ...]:
        async with self._database.transaction() as session:
            return tuple(r.to_coin() for r in await session.scalars(select(TracedCoinRecord)))

    @override
    async def early_buys(self) -> tuple[EarlyBuy, ...]:
        async with self._database.transaction() as session:
            return tuple(r.to_buy() for r in await session.scalars(select(EarlyBuyRecord)))

    @override
    async def save_positions(self, positions: tuple[WalletPosition, ...]) -> None:
        async with self._database.transaction() as session:
            for position in positions:
                await session.merge(WalletPositionRecord.of(position))

    @override
    async def positions(self) -> tuple[WalletPosition, ...]:
        async with self._database.transaction() as session:
            return tuple(r.to_position() for r in await session.scalars(select(WalletPositionRecord)))

    @override
    async def save_window(self, window: WalletWindow) -> None:
        async with self._database.transaction() as session:
            await session.merge(WalletWindowRecord.of(window))
            for position in window.positions:
                await session.merge(WindowPositionRecord.of(position))

    @override
    async def windows(self) -> tuple[WalletWindow, ...]:
        async with self._database.transaction() as session:
            held: dict[str, list[WindowPosition]] = {}
            for row in await session.scalars(select(WindowPositionRecord)):
                held.setdefault(row.wallet, []).append(row.to_position())
            return tuple(
                r.to_window(tuple(held.get(r.wallet, ())))
                for r in await session.scalars(select(WalletWindowRecord))
            )

    @override
    async def save_event_read(self, read: EventRead) -> None:
        async with self._database.transaction() as session:
            await session.execute(
                delete(EventPositionRecord).where(
                    EventPositionRecord.event == read.event, EventPositionRecord.mint == read.mint
                )
            )
            await session.merge(EventReadRecord.of(read))
            rows = [
                {
                    EventPositionRecord.event: p.event,
                    EventPositionRecord.mint: p.mint,
                    EventPositionRecord.wallet: p.wallet,
                    EventPositionRecord.first_trade_at: p.first_trade_at,
                    EventPositionRecord.trades: p.trades,
                    EventPositionRecord.sol_spent: p.sol_spent,
                    EventPositionRecord.sol_received: p.sol_received,
                    EventPositionRecord.tokens_bought: p.tokens_bought,
                    EventPositionRecord.tokens_sold: p.tokens_sold,
                }
                for p in read.positions
            ]
            for i in range(0, len(rows), INSERT_CHUNK):
                await session.execute(insert(EventPositionRecord).values(rows[i : i + INSERT_CHUNK]))

    @override
    async def event_reads(self) -> tuple[EventRead, ...]:
        async with self._database.transaction() as session:
            held: dict[tuple[str, str], list[EventPosition]] = {}
            for row in await session.scalars(select(EventPositionRecord)):
                held.setdefault((row.event, row.mint), []).append(row.to_position())
            return tuple(
                r.to_read(tuple(held.get((r.event, r.mint), ())))
                for r in await session.scalars(select(EventReadRecord))
            )
