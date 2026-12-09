lazy from collections.abc import Sequence
lazy from typing import override

lazy from sqlalchemy import select

lazy from meme_scanner.domain.dataset import CoinProfile, CurveProfile, Graduation, ResolvedEvent
lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.models import (
    Base,
    CoinProfileRecord,
    CurveProfileRecord,
    GraduationRecord,
    ResolvedEventRecord,
)
lazy from meme_scanner.storage.ports import DatasetRepository


class StoredDataset(DatasetRepository):
    def __init__(self, database: Database) -> None:
        self._database = database

    async def _merge(self, records: Sequence[Base]) -> None:
        async with self._database.transaction() as session:
            for record in records:
                await session.merge(record)

    @override
    async def add_graduations(self, graduations: tuple[Graduation, ...]) -> None:
        await self._merge([GraduationRecord.of(g) for g in graduations])

    @override
    async def graduations(self) -> tuple[Graduation, ...]:
        async with self._database.transaction() as session:
            rows = await session.scalars(select(GraduationRecord).order_by(GraduationRecord.graduated_at))
            return tuple(r.to_graduation() for r in rows)

    @override
    async def save_coin_profiles(self, profiles: tuple[CoinProfile, ...]) -> None:
        await self._merge([CoinProfileRecord.of(p) for p in profiles])

    @override
    async def coin_profiles(self) -> tuple[CoinProfile, ...]:
        async with self._database.transaction() as session:
            return tuple(r.to_profile() for r in await session.scalars(select(CoinProfileRecord)))

    @override
    async def save_curve_profiles(self, profiles: tuple[CurveProfile, ...]) -> None:
        await self._merge([CurveProfileRecord.of(p) for p in profiles])

    @override
    async def curve_profiles(self) -> tuple[CurveProfile, ...]:
        async with self._database.transaction() as session:
            return tuple(r.to_profile() for r in await session.scalars(select(CurveProfileRecord)))

    @override
    async def save_resolved_events(self, events: tuple[ResolvedEvent, ...]) -> None:
        await self._merge([ResolvedEventRecord.of(e) for e in events])

    @override
    async def resolved_events(self) -> tuple[ResolvedEvent, ...]:
        async with self._database.transaction() as session:
            rows = await session.scalars(
                select(ResolvedEventRecord).order_by(ResolvedEventRecord.resolved_at)
            )
            return tuple(r.to_event() for r in rows)
