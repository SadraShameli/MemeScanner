lazy from datetime import datetime
lazy from typing import override

lazy from sqlalchemy import select, update
lazy from sqlalchemy.dialects.sqlite import insert

lazy from meme_scanner.domain.alert import Alert, QueuedAlert
lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.models import AlertRecord
lazy from meme_scanner.storage.ports import AlertLog


class StoredAlertLog(AlertLog):
    def __init__(self, database: Database) -> None:
        self._database = database

    @override
    async def enqueue(self, alerts: tuple[Alert, ...], queued_at: datetime) -> None:
        if not alerts:
            return
        rows = insert(AlertRecord).values(
            [
                {
                    AlertRecord.key: a.key,
                    AlertRecord.kind: a.kind,
                    AlertRecord.chain: None if a.token is None else a.token.chain,
                    AlertRecord.address: None if a.token is None else a.token.address,
                    AlertRecord.queued_at: queued_at,
                    AlertRecord.sent_at: None,
                    AlertRecord.text: a.text(),
                }
                for a in {a.key: a for a in alerts}.values()
            ]
        )
        async with self._database.transaction() as session:
            await session.execute(rows.on_conflict_do_nothing(index_elements=[AlertRecord.key]))

    @override
    async def pending(self) -> tuple[QueuedAlert, ...]:
        query = select(AlertRecord).where(AlertRecord.sent_at.is_(None)).order_by(AlertRecord.queued_at)
        async with self._database.transaction() as session:
            return tuple(record.to_queued() for record in await session.scalars(query))

    @override
    async def mark_sent(self, key: str, sent_at: datetime) -> None:
        async with self._database.transaction() as session:
            await session.execute(
                update(AlertRecord).where(AlertRecord.key == key).values({AlertRecord.sent_at: sent_at})
            )
