lazy import asyncio
lazy import logging
lazy from collections.abc import Sequence
lazy from dataclasses import dataclass
lazy from datetime import datetime

lazy import numpy as np
lazy from joblib.externals.loky.process_executor import TerminatedWorkerError
lazy from sqlalchemy.exc import SQLAlchemyError

lazy from meme_scanner.domain.candles import SECONDS_PER_DAY, CandleHistory, StudySubject
lazy from meme_scanner.domain.catalyst import Catalyst, CatalystKind
lazy from meme_scanner.domain.chain import Chain
lazy from meme_scanner.domain.market import TokenMarket, TradeWindow
lazy from meme_scanner.domain.theme import Theme
lazy from meme_scanner.eventstudy.reaction import (
    HISTORY_LEAD_DAYS,
    SETTLE_DAYS,
    EventReaction,
    ReactionTask,
    measure_reactions,
)
lazy from meme_scanner.eventstudy.summary import GroupSummary, SummaryTask, summarise_group
lazy from meme_scanner.parallel import CpuPool, Workload
lazy from meme_scanner.pipeline.history import CandleHistoryUnavailableError
lazy from meme_scanner.settings import StudySettings
lazy from meme_scanner.sources.http import HttpGatewayError
lazy from meme_scanner.sources.ports import CandleArchive

logger = logging.getLogger(__name__)


class StudyFailedError(Exception):
    def __init__(self, cause: Exception) -> None:
        super().__init__(f"event study failed: {type(cause).__name__}: {cause}")


@dataclass(frozen=True, slots=True)
class StudyResult:
    by_catalyst: tuple[GroupSummary, ...]
    by_kind: tuple[GroupSummary, ...]
    analogs_by_kind: tuple[GroupSummary, ...]
    reactions: tuple[EventReaction, ...]
    subjects_studied: int
    subjects_truncated: int
    subjects_failed: int


@dataclass(frozen=True, slots=True)
class _Plan:
    subject: StudySubject
    catalysts: tuple[Catalyst, ...]


class EventStudy:
    def __init__(
        self,
        archive: CandleArchive,
        cpu: CpuPool,
        settings: StudySettings,
        chains: frozenset[Chain],
        theme: Theme,
    ) -> None:
        self._theme = theme
        self._archive = archive
        self._cpu = cpu
        self._settings = settings
        self._chains = chains

    async def run(self, markets: tuple[TokenMarket, ...], now: datetime) -> StudyResult:
        try:
            return await self._run(markets, now)
        except (SQLAlchemyError, TerminatedWorkerError) as error:
            raise StudyFailedError(error) from error

    async def _run(self, markets: tuple[TokenMarket, ...], now: datetime) -> StudyResult:
        catalysts = self._theme.settled(now, SETTLE_DAYS)
        plans = self._plans(markets, catalysts)
        fetched = await asyncio.gather(*(self._history(plan) for plan in plans))
        as_of_day = int(now.timestamp()) // SECONDS_PER_DAY - 1
        tasks = [
            ReactionTask(
                history=history,
                catalysts=plan.catalysts,
                as_of_day=as_of_day,
                min_event_volume_usd=self._settings.min_event_volume_usd,
            )
            for plan, history in zip(plans, fetched, strict=True)
            if history is not None
        ]
        measured = await self._cpu.map_async(measure_reactions, tasks, Workload.HEAVY)
        reactions = tuple(r for batch in measured for r in batch)
        by_catalyst, by_kind, analogs_by_kind = self._group_tasks(reactions, catalysts)
        summaries = await self._cpu.map_async(
            summarise_group, [*by_catalyst, *by_kind, *analogs_by_kind], Workload.HEAVY
        )
        kinds_start = len(by_catalyst)
        analogs_start = kinds_start + len(by_kind)
        return StudyResult(
            by_catalyst=tuple(summaries[:kinds_start]),
            by_kind=tuple(summaries[kinds_start:analogs_start]),
            analogs_by_kind=tuple(summaries[analogs_start:]),
            reactions=reactions,
            subjects_studied=sum(1 for t in tasks if t.history.candles),
            subjects_truncated=sum(1 for t in tasks if t.history.truncated),
            subjects_failed=sum(1 for h in fetched if h is None),
        )

    def _plans(self, markets: Sequence[TokenMarket], catalysts: tuple[Catalyst, ...]) -> list[_Plan]:
        themed = tuple(c for c in catalysts if not c.is_analog)
        plans: list[_Plan] = []
        if themed:
            latest = max(c.instant for c in themed)
            eligible = [
                m
                for m in markets
                if m.token.chain in self._chains and (m.created_at is not None and m.created_at < latest)
            ]
            eligible.sort(key=lambda m: m.volume(TradeWindow.H24) + m.liquidity_usd, reverse=True)
            plans.extend(
                _Plan(
                    subject=StudySubject(token=m.token, pools=m.history_pools),
                    catalysts=themed,
                )
                for m in eligible[: self._settings.max_subjects]
            )
        for catalyst in catalysts:
            plans.extend(_Plan(subject=s, catalysts=(catalyst,)) for s in catalyst.subjects)
        return plans

    async def _history(self, plan: _Plan) -> CandleHistory | None:
        since = min(c.day_index for c in plan.catalysts) - HISTORY_LEAD_DAYS
        try:
            return await self._archive.daily_history(plan.subject, since)
        except (HttpGatewayError, CandleHistoryUnavailableError) as error:
            logger.warning("no candle history for %s: %s", plan.subject.token.symbol, error)
            return None

    def _group_tasks(
        self, reactions: tuple[EventReaction, ...], catalysts: tuple[Catalyst, ...]
    ) -> tuple[list[SummaryTask], list[SummaryTask], list[SummaryTask]]:
        samples = self._settings.bootstrap_samples
        seeds = iter(
            np.random.SeedSequence(self._settings.bootstrap_seed).generate_state(
                len(catalysts) + 2 * len(CatalystKind)
            )
        )
        by_catalyst = [
            SummaryTask(
                title=c.title,
                kind=c.kind,
                catalysts=(c,),
                reactions=tuple(r for r in reactions if r.catalyst == c),
                bootstrap_samples=samples,
                seed=int(next(seeds)),
            )
            for c in catalysts
        ]
        pooled = [
            [
                SummaryTask(
                    title=kind.label,
                    kind=kind,
                    catalysts=tuple(c for c in catalysts if c.kind is kind and c.is_analog is analog),
                    reactions=tuple(
                        r for r in reactions if r.catalyst.kind is kind and r.catalyst.is_analog is analog
                    ),
                    bootstrap_samples=samples,
                    seed=int(next(seeds)),
                )
                for kind in CatalystKind
                if any(c.kind is kind and c.is_analog is analog for c in catalysts)
            ]
            for analog in (False, True)
        ]
        return by_catalyst, pooled[0], pooled[1]
