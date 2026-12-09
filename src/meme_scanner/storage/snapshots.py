lazy from datetime import datetime
lazy from typing import override

lazy from sqlalchemy import func, select
lazy from sqlalchemy.dialects.sqlite import insert

lazy from meme_scanner.domain.market import TokenIdentity, TokenRef
lazy from meme_scanner.domain.observation import TokenObservation, TokenSnapshot
lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.models import Run, ThemeMember, TokenRecord, TokenSnapshotRecord
lazy from meme_scanner.storage.ports import SnapshotRepository


class SnapshotArchive(SnapshotRepository):
    def __init__(self, database: Database) -> None:
        self._database = database

    @override
    async def remembered(self, theme_key: str) -> tuple[TokenRef, ...]:
        query = (
            select(ThemeMember)
            .where(ThemeMember.theme == theme_key)
            .order_by(ThemeMember.first_seen, ThemeMember.address)
        )
        async with self._database.transaction() as session:
            return tuple(member.to_ref() for member in await session.scalars(query))

    @override
    async def record(
        self,
        theme_key: str,
        captured_at: datetime,
        seen: tuple[TokenIdentity, ...],
        observations: tuple[TokenObservation, ...],
    ) -> int:
        async with self._database.transaction() as session:
            run = Run(theme=theme_key, started_at=captured_at)
            session.add(run)
            if seen:
                identities = insert(TokenRecord).values(
                    [
                        {
                            TokenRecord.chain: t.chain,
                            TokenRecord.address: t.address,
                            TokenRecord.symbol: t.symbol,
                            TokenRecord.name: t.name,
                        }
                        for t in seen
                    ]
                )
                await session.execute(
                    identities.on_conflict_do_update(
                        set_={
                            TokenRecord.symbol: identities.excluded.symbol,
                            TokenRecord.name: identities.excluded.name,
                        }
                    )
                )
                members = insert(ThemeMember).values(
                    [
                        {
                            ThemeMember.theme: theme_key,
                            ThemeMember.chain: t.chain,
                            ThemeMember.address: t.address,
                            ThemeMember.first_seen: captured_at,
                            ThemeMember.last_seen: captured_at,
                        }
                        for t in seen
                    ]
                )
                await session.execute(
                    members.on_conflict_do_update(set_={ThemeMember.last_seen: members.excluded.last_seen})
                )
            await session.flush()
            session.add_all(TokenSnapshotRecord.from_observation(run.id, o) for o in observations)
            return run.id

    @override
    async def identity(self, ref: TokenRef) -> TokenIdentity | None:
        async with self._database.transaction() as session:
            record = await session.get(TokenRecord, (ref.chain, ref.address))
            return None if record is None else record.to_identity()

    @override
    async def timeline(self, token: TokenIdentity) -> tuple[TokenSnapshot, ...]:
        query = (
            select(TokenSnapshotRecord, Run.started_at)
            .join(Run, Run.id == TokenSnapshotRecord.run_id)
            .where(TokenSnapshotRecord.chain == token.chain, TokenSnapshotRecord.address == token.address)
            .order_by(Run.started_at)
        )
        async with self._database.transaction() as session:
            rows = (await session.execute(query)).all()
            return tuple(record.to_snapshot(started) for record, started in rows)

    @override
    async def previous_run(self, theme_key: str, before_run: int) -> int | None:
        query = select(func.max(Run.id)).where(Run.theme == theme_key, Run.id < before_run)
        async with self._database.transaction() as session:
            return await session.scalar(query)

    @override
    async def observations(self, run_id: int) -> tuple[TokenObservation, ...]:
        query = (
            select(TokenSnapshotRecord, TokenRecord)
            .join(
                TokenRecord,
                (TokenRecord.chain == TokenSnapshotRecord.chain)
                & (TokenRecord.address == TokenSnapshotRecord.address),
            )
            .where(TokenSnapshotRecord.run_id == run_id)
        )
        async with self._database.transaction() as session:
            rows = (await session.execute(query)).all()
            return tuple(snapshot.to_observation(token.to_identity()) for snapshot, token in rows)
