lazy from datetime import datetime
lazy from typing import override

lazy from sqlalchemy import select

lazy from meme_scanner.domain.trading import WatchedLaunch
lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.models import WatchedLaunchRecord
lazy from meme_scanner.storage.ports import LaunchWatchBook


class StoredLaunchWatchBook(LaunchWatchBook):
    def __init__(self, database: Database) -> None:
        self._database = database

    @override
    async def watched(self, since: datetime) -> tuple[WatchedLaunch, ...]:
        query = (
            select(WatchedLaunchRecord)
            .where(WatchedLaunchRecord.created_at >= since)
            .order_by(WatchedLaunchRecord.created_at)
        )
        async with self._database.transaction() as session:
            return tuple(r.to_launch() for r in await session.scalars(query))

    @override
    async def watch(self, launch: WatchedLaunch) -> None:
        async with self._database.transaction() as session:
            await session.merge(WatchedLaunchRecord.of(launch))
