lazy import math
lazy from collections.abc import Mapping, Sequence
lazy from dataclasses import dataclass
lazy from datetime import date, timedelta
lazy from enum import StrEnum

lazy import lightgbm as lgb
lazy import numpy as np
lazy from pydantic import BaseModel, ConfigDict
lazy from scipy.stats import mannwhitneyu, spearmanr

lazy from meme_scanner.domain.candles import DailyCandle
lazy from meme_scanner.model.features import FEATURES, CoinFacts, FeatureBuilder
lazy from meme_scanner.settings import ModelSettings

EPOCH = date(1970, 1, 1)
STALE_DAYS = 2


class Target(StrEnum):
    BEAT_MEDIAN = "beat_median"
    BIG_WEEK = "big_week"

    @property
    def label(self) -> str:
        match self:
            case Target.BEAT_MEDIAN:
                return "beats the median coin over the next week"
            case Target.BIG_WEEK:
                return "gains 30% or more over the next week"

    def labels(self, forward: np.ndarray, days: np.ndarray, settings: ModelSettings) -> np.ndarray:
        match self:
            case Target.BEAT_MEDIAN:
                medians = {int(d): float(np.median(forward[days == d])) for d in np.unique(days)}
                return (forward > np.array([medians[int(d)] for d in days])).astype(int)
            case Target.BIG_WEEK:
                return (forward > math.log1p(settings.big_week_gain)).astype(int)


def month_of(day: int) -> tuple[int, int]:
    moment = EPOCH + timedelta(days=day)
    return moment.year, moment.month


@dataclass(frozen=True, slots=True)
class Panel:
    features: np.ndarray
    forward: np.ndarray
    days: np.ndarray
    coins: tuple[str, ...]
    volumes: np.ndarray

    @classmethod
    def assemble(
        cls,
        histories: Mapping[str, Sequence[DailyCandle]],
        facts: Mapping[str, CoinFacts],
        builder: FeatureBuilder,
        settings: ModelSettings,
        today: int,
    ) -> Panel:
        rows: list[tuple[float, ...]] = []
        forward: list[float] = []
        days: list[int] = []
        coins: list[str] = []
        volumes: list[float] = []
        for mint, candles in histories.items():
            fact = facts.get(mint)
            if fact is None or not candles:
                continue
            closes = {c.day: c.close for c in candles}
            last = candles[-1]
            for row in builder.rows(candles, fact):
                target_day = row.day + settings.horizon_days
                if target_day > today:
                    continue
                ahead = closes.get(target_day)
                if ahead is None:
                    if last.day >= target_day or last.day >= today - STALE_DAYS:
                        continue
                    ahead = last.close
                rows.append(row.values)
                forward.append(math.log(ahead / row.close))
                days.append(row.day)
                coins.append(mint)
                volumes.append(row.volume_usd)
        return cls(
            features=np.array(rows, dtype=float).reshape(len(rows), len(FEATURES)),
            forward=np.array(forward),
            days=np.array(days, dtype=int),
            coins=tuple(coins),
            volumes=np.array(volumes),
        )


class BasketResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    volume_floor: float
    weeks: int
    mean_net: float
    win_share: float
    median_net: float
    all_coins_net: float
    top_median: float
    bottom_median: float


class Evaluation(BaseModel):
    model_config = ConfigDict(frozen=True)

    target: Target
    coins: int
    rows: int
    first_day: int
    last_day: int
    tested_rows: int
    auc: float
    rank_correlation: float
    positive_days: float
    baskets: tuple[BasketResult, ...]
    importance: tuple[tuple[str, float], ...]


class ModelTrainer:
    def __init__(self, settings: ModelSettings) -> None:
        self._settings = settings

    def evaluate(self, panel: Panel, target: Target) -> Evaluation:
        labels = target.labels(panel.forward, panel.days, self._settings)
        predicted = np.full(len(labels), np.nan)
        months = sorted({month_of(int(d)) for d in panel.days})
        month_index = np.array([months.index(month_of(int(d))) for d in panel.days])
        for m in range(self._settings.warmup_months, len(months)):
            test = month_index == m
            train = panel.days + self._settings.horizon_days < panel.days[test].min()
            if (
                train.sum() < self._settings.min_training_rows
                or labels[train].sum() < self._settings.min_positive_rows
            ):
                continue
            predicted[test] = self._fit(panel.features[train], labels[train]).predict(panel.features[test])
        tested = ~np.isnan(predicted)
        correlations = np.array(self._daily_correlations(panel, predicted, tested))
        return Evaluation(
            target=target,
            coins=len(set(panel.coins)),
            rows=len(labels),
            first_day=int(panel.days.min()),
            last_day=int(panel.days.max()),
            tested_rows=int(tested.sum()),
            auc=self._auc(labels[tested], predicted[tested]),
            rank_correlation=float(np.nanmean(correlations)) if len(correlations) else math.nan,
            positive_days=float(np.mean(correlations > 0)) if len(correlations) else math.nan,
            baskets=tuple(
                self._basket(panel, predicted, tested, floor) for floor in self._settings.volume_floors
            ),
            importance=self._importance(self.fit(panel, target)),
        )

    def fit(self, panel: Panel, target: Target) -> lgb.Booster:
        return self._fit(panel.features, target.labels(panel.forward, panel.days, self._settings))

    def _fit(self, features: np.ndarray, labels: np.ndarray) -> lgb.Booster:
        s = self._settings
        params = {
            "objective": "binary",
            "learning_rate": s.learning_rate,
            "num_leaves": s.leaves,
            "min_data_in_leaf": s.min_leaf_rows,
            "feature_fraction": s.feature_fraction,
            "bagging_fraction": s.bagging_fraction,
            "bagging_freq": 1,
            "lambda_l2": s.l2,
            "verbose": -1,
            "seed": s.seed,
        }
        data = lgb.Dataset(features, labels, feature_name=[f.value for f in FEATURES])
        return lgb.train(params, data, num_boost_round=s.rounds)

    @staticmethod
    def _auc(labels: np.ndarray, predicted: np.ndarray) -> float:
        positive, negative = predicted[labels == 1], predicted[labels == 0]
        if not len(positive) or not len(negative):
            return math.nan
        return float(mannwhitneyu(positive, negative).statistic) / (len(positive) * len(negative))

    def _daily_correlations(self, panel: Panel, predicted: np.ndarray, tested: np.ndarray) -> list[float]:
        found: list[float] = []
        for day in np.unique(panel.days[tested]):
            m = tested & (panel.days == day)
            if m.sum() >= self._settings.min_coins_per_day:
                found.append(float(spearmanr(predicted[m], panel.forward[m]).statistic))
        return found

    def _basket(self, panel: Panel, predicted: np.ndarray, tested: np.ndarray, floor: float) -> BasketResult:
        s = self._settings
        cost = np.where(panel.volumes >= s.large_coin_volume_usd, s.large_coin_cost, s.small_coin_cost)
        weeks: list[tuple[float, float, float, float]] = []
        for day in np.unique(panel.days[tested])[:: s.horizon_days]:
            m = tested & (panel.days == day) & (panel.volumes >= floor)
            if m.sum() < s.min_coins_per_day:
                continue
            gains = np.minimum(np.expm1(panel.forward[m]), s.max_weekly_gain)
            order = np.argsort(-predicted[m])
            top, bottom = order[: s.basket_size], order[-s.basket_size :]
            weeks.append(
                (
                    float((gains[top] - cost[m][top]).mean()),
                    float((gains - cost[m]).mean()),
                    float(np.median(gains[top])),
                    float(np.median(gains[bottom])),
                )
            )
        found = np.array(weeks).reshape(len(weeks), 4)
        nan = math.nan
        return BasketResult(
            volume_floor=floor,
            weeks=len(weeks),
            mean_net=float(found[:, 0].mean()) if weeks else nan,
            win_share=float((found[:, 0] > 0).mean()) if weeks else nan,
            median_net=float(np.median(found[:, 0])) if weeks else nan,
            all_coins_net=float(found[:, 1].mean()) if weeks else nan,
            top_median=float(np.median(found[:, 2])) if weeks else nan,
            bottom_median=float(np.median(found[:, 3])) if weeks else nan,
        )

    @staticmethod
    def _importance(booster: lgb.Booster) -> tuple[tuple[str, float], ...]:
        gains = booster.feature_importance(importance_type="gain")
        total = float(gains.sum()) or 1.0
        ranked = sorted(zip((f.value for f in FEATURES), gains, strict=True), key=lambda kv: -kv[1])
        return tuple((name, float(gain) / total) for name, gain in ranked)
