lazy import asyncio
lazy import logging
lazy from collections import Counter, defaultdict
lazy from collections.abc import Callable
lazy from dataclasses import dataclass
lazy from datetime import datetime
lazy from enum import StrEnum

lazy import numpy as np

lazy from meme_scanner.domain.candles import SECONDS_PER_DAY, PoolKey, PoolReach, StudySubject
lazy from meme_scanner.domain.chain import Chain
lazy from meme_scanner.domain.dataset import CoinProfile, CurveProfile, Graduation
lazy from meme_scanner.domain.market import TokenIdentity
lazy from meme_scanner.settings import DatasetSettings
lazy from meme_scanner.sources.http import HttpGatewayError
lazy from meme_scanner.sources.jupiter import day_number
lazy from meme_scanner.sources.ports import (
    CurveSource,
    GraduationSource,
    ProfileSource,
    ResolvedEventSource,
    TokenCandleSource,
)
lazy from meme_scanner.storage.ports import CandleRepository, DatasetRepository

logger = logging.getLogger(__name__)


class DatasetStep(StrEnum):
    GRADUATIONS = "graduations"
    PROFILES = "profiles"
    CHARTS = "charts"
    ONCHAIN = "onchain"
    EVENTS = "events"

    @property
    def needs_helius(self) -> bool:
        return self in {DatasetStep.GRADUATIONS, DatasetStep.ONCHAIN}


@dataclass(frozen=True, slots=True)
class DatasetStatus:
    graduations: int
    days_sampled: int
    days_thin: int
    profiles: int
    charts: int
    curve_profiles: int
    resolved_events: int

    def lines(self) -> tuple[str, ...]:
        return (
            (
                f"Graduations sampled {self.graduations} over {self.days_sampled} days "
                f"({self.days_thin} days thin)"
            ),
            (
                f"Coin profiles {self.profiles}, price histories {self.charts}, "
                f"on-chain profiles {self.curve_profiles}"
            ),
            f"Resolved Polymarket events {self.resolved_events}",
        )


def subject_of(profile: CoinProfile) -> StudySubject:
    token = TokenIdentity(chain=Chain.SOLANA, address=profile.mint, symbol=profile.symbol, name=profile.name)
    return StudySubject(token=token, pools=())


@dataclass(frozen=True, slots=True)
class DatasetSources:
    sampler: GraduationSource
    profiles: ProfileSource
    charts: TokenCandleSource
    curves: CurveSource
    history: ResolvedEventSource


class DatasetBuilder:
    def __init__(
        self,
        sources: DatasetSources,
        dataset: DatasetRepository,
        candles: CandleRepository,
        settings: DatasetSettings,
        now: Callable[[], datetime],
    ) -> None:
        self._sources = sources
        self._dataset = dataset
        self._candles = candles
        self._settings = settings
        self._now = now

    @property
    def network(self) -> str:
        return Chain.SOLANA.gecko_network

    async def build(self, step: DatasetStep) -> None:
        match step:
            case DatasetStep.GRADUATIONS:
                await self._graduations()
            case DatasetStep.PROFILES:
                await self._profiles()
            case DatasetStep.CHARTS:
                await self._charts()
            case DatasetStep.ONCHAIN:
                await self._onchain()
            case DatasetStep.EVENTS:
                await self._dataset.save_resolved_events(await self._sources.history.resolved())

    async def status(self) -> DatasetStatus:
        graduations = await self._dataset.graduations()
        per_day = Counter(g.day for g in graduations)
        return DatasetStatus(
            graduations=len(graduations),
            days_sampled=len(per_day),
            days_thin=sum(1 for n in per_day.values() if n < self._settings.full_day_coins),
            profiles=len(await self._dataset.coin_profiles()),
            charts=len(await self._candles.reached(self.network, self._sources.charts.series)),
            curve_profiles=len(await self._dataset.curve_profiles()),
            resolved_events=len(await self._dataset.resolved_events()),
        )

    async def _graduations(self) -> None:
        start = day_number(self._settings.start)
        today = int(self._now().timestamp()) // SECONDS_PER_DAY
        per_day = Counter(g.day for g in await self._dataset.graduations())
        todo = [d for d in range(start, today) if per_day[d] < self._settings.full_day_coins]
        size = self._settings.days_per_batch
        for i in range(0, len(todo), size):
            batch = await asyncio.gather(*(self._day(d) for d in todo[i : i + size]))
            await self._dataset.add_graduations(tuple(g for day in batch for g in day))
            logger.info("sampled %d of %d days", min(i + size, len(todo)), len(todo))

    async def _day(self, day: int) -> tuple[Graduation, ...]:
        try:
            return await self._sources.sampler.sample(day)
        except HttpGatewayError as error:
            logger.warning("day %d not sampled this run, it will be retried: %s", day, error)
            return ()

    async def _profiles(self) -> None:
        known = {p.mint for p in await self._dataset.coin_profiles()}
        todo = [g.mint for g in await self._dataset.graduations() if g.mint not in known]
        size = self._settings.profile_batch * self._settings.days_per_batch
        for i in range(0, len(todo), size):
            await self._dataset.save_coin_profiles(await self._sources.profiles.lookup(todo[i : i + size]))
            logger.info("profiled %d of %d coins", min(i + size, len(todo)), len(todo))

    async def _charts(self) -> None:
        series = self._sources.charts.series
        done = await self._candles.reached(self.network, series)
        graduated = {g.mint: g for g in await self._dataset.graduations()}
        todo = [p for p in await self._dataset.coin_profiles() if p.mint not in done and p.mint in graduated]
        size = self._settings.chart_batch
        for i in range(0, len(todo), size):
            await asyncio.gather(*(self._chart(p, graduated[p.mint], series) for p in todo[i : i + size]))
            logger.info("charted %d of %d coins", min(i + size, len(todo)), len(todo))

    async def _chart(self, profile: CoinProfile, graduation: Graduation, series: str) -> None:
        subject = subject_of(profile)
        try:
            fetched = await self._sources.charts.fetch(subject, graduation.day)
        except HttpGatewayError as error:
            logger.warning("no chart for %s this run: %s", profile.mint, error)
            return
        today = int(self._now().timestamp()) // SECONDS_PER_DAY
        oldest = min((c.day for c in fetched.candles), default=graduation.day)
        await self._candles.save(
            PoolKey.token_series(subject, series),
            tuple(c for c in fetched.candles if c.day < today),
            PoolReach(oldest_day=oldest, end=fetched.end),
        )

    async def _onchain(self) -> None:
        charted = await self._candles.series(self.network, self._sources.charts.series)
        profiled = {p.mint for p in await self._dataset.curve_profiles()}
        by_day: dict[int, list[Graduation]] = defaultdict(list)
        for g in await self._dataset.graduations():
            if len(charted.get(g.mint, ())) >= self._settings.min_candles:
                by_day[g.day].append(g)
        todo: list[Graduation] = []
        for day in sorted(by_day):
            rng = np.random.default_rng([self._settings.seed, day])
            coins = sorted(by_day[day], key=lambda g: g.mint)
            chosen = rng.choice(
                len(coins), size=min(self._settings.curve_coins_per_day, len(coins)), replace=False
            )
            todo += [coins[int(i)] for i in sorted(chosen) if coins[int(i)].mint not in profiled]
        size = self._settings.chart_batch
        for i in range(0, len(todo), size):
            found = await asyncio.gather(*(self._curve(g) for g in todo[i : i + size]))
            await self._dataset.save_curve_profiles(tuple(p for p in found if p is not None))
            logger.info("profiled the curves of %d of %d coins", min(i + size, len(todo)), len(todo))

    async def _curve(self, graduation: Graduation) -> CurveProfile | None:
        try:
            return await self._sources.curves.profile(graduation)
        except HttpGatewayError as error:
            logger.warning("no curve profile for %s this run: %s", graduation.mint, error)
            return None
