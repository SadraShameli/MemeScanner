lazy import asyncio
lazy import logging
lazy from collections.abc import Callable, Sequence
lazy from dataclasses import dataclass
lazy from datetime import datetime

lazy from meme_scanner.domain.candles import SECONDS_PER_DAY, StudySubject
lazy from meme_scanner.domain.chain import Chain
lazy from meme_scanner.domain.market import TokenRef
lazy from meme_scanner.model.features import CoinFacts, EventIndex, FeatureBuilder
lazy from meme_scanner.model.store import ModelStore, TrainedModel
lazy from meme_scanner.model.training import Evaluation, ModelTrainer, Panel, Target
lazy from meme_scanner.pipeline.history import CandleHistoryUnavailableError
lazy from meme_scanner.scoring.scorer import ScoredToken
lazy from meme_scanner.settings import ModelSettings
lazy from meme_scanner.sources.http import HttpGatewayError
lazy from meme_scanner.sources.ports import CandleArchive
lazy from meme_scanner.storage.ports import CandleRepository, DatasetRepository

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ModelScore:
    token: TokenRef
    probability: float


@dataclass(frozen=True, slots=True)
class ModelVerdicts:
    target: Target | None
    evaluation: Evaluation | None
    scores: tuple[ModelScore, ...]

    @classmethod
    def untrained(cls) -> ModelVerdicts:
        return cls(target=None, evaluation=None, scores=())

    def score(self, token: TokenRef) -> float | None:
        return next((s.probability for s in self.scores if s.token == token), None)


class LiveScorer:
    def __init__(
        self,
        archive: CandleArchive,
        model: TrainedModel | None,
        events: EventIndex | None,
        settings: ModelSettings,
    ) -> None:
        self._archive = archive
        self._model = model
        self._events = events
        self._settings = settings

    async def score(self, ranked: Sequence[ScoredToken], now: datetime) -> ModelVerdicts:
        model, events = self._model, self._events
        if model is None or events is None:
            return ModelVerdicts.untrained()
        builder = FeatureBuilder(events, self._settings)
        today = int(now.timestamp()) // SECONDS_PER_DAY
        found = await asyncio.gather(*(self._one(s, builder, model, today) for s in ranked))
        scores = tuple(ModelScore(token=ref, probability=p) for ref, p in found if p is not None)
        return ModelVerdicts(target=model.target, evaluation=model.evaluation, scores=scores)

    async def _one(
        self, scored: ScoredToken, builder: FeatureBuilder, model: TrainedModel, today: int
    ) -> tuple[TokenRef, float | None]:
        market = scored.token.market
        ref = market.token.ref
        subject = StudySubject(token=market.token, pools=market.history_pools)
        try:
            history = await self._archive.daily_history(subject, today - self._settings.history_lead_days)
        except (HttpGatewayError, CandleHistoryUnavailableError) as error:
            logger.warning("no model score for %s: %s", market.token.symbol, error)
            return ref, None
        if not history.candles:
            return ref, None
        created = market.created_at
        first = int(created.timestamp()) // SECONDS_PER_DAY if created is not None else history.candles[0].day
        rows = builder.rows(history.candles, CoinFacts(first_day=first, curve=None, profile=None))
        if not rows:
            return ref, None
        return ref, float(model.predict(rows[-1:])[0])


class EmptyDatasetError(Exception):
    def __init__(self) -> None:
        super().__init__("the dataset has no tradable coin-days yet; run meme-scanner dataset build first")


class ModelWorkshop:
    def __init__(
        self,
        dataset: DatasetRepository,
        candles: CandleRepository,
        series: str,
        store: ModelStore,
        settings: ModelSettings,
        now: Callable[[], datetime],
    ) -> None:
        self._dataset = dataset
        self._candles = candles
        self._series = series
        self._store = store
        self._settings = settings
        self._now = now

    async def events(self) -> EventIndex:
        return EventIndex.build(await self._dataset.resolved_events(), self._settings.big_event_volume_usd)

    async def panel(self) -> Panel:
        graduations = {g.mint: g for g in await self._dataset.graduations()}
        curves = {c.mint: c for c in await self._dataset.curve_profiles()}
        profiles = {p.mint: p for p in await self._dataset.coin_profiles()}
        histories = await self._candles.series(Chain.SOLANA.gecko_network, self._series)
        facts = {
            mint: CoinFacts(first_day=g.day, curve=curves.get(mint), profile=profiles.get(mint))
            for mint, g in graduations.items()
        }
        builder = FeatureBuilder(await self.events(), self._settings)
        today = int(self._now().timestamp()) // SECONDS_PER_DAY
        return await asyncio.to_thread(Panel.assemble, histories, facts, builder, self._settings, today)

    async def train(self, target: Target) -> TrainedModel:
        panel = await self.panel()
        if not len(panel.forward):
            raise EmptyDatasetError
        trainer = ModelTrainer(self._settings)
        evaluation = await asyncio.to_thread(trainer.evaluate, panel, target)
        booster = await asyncio.to_thread(trainer.fit, panel, target)
        model = TrainedModel(target=target, booster=booster, evaluation=evaluation)
        self._store.save(model)
        return model
