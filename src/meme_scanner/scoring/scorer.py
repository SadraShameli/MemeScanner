lazy from collections.abc import Mapping
lazy from dataclasses import dataclass

lazy from meme_scanner.scoring.factor import PERCENT, FactorId, ScoreFactor, ScoringContext, ScoringTask
lazy from meme_scanner.scoring.factors import FACTOR_TYPES
lazy from meme_scanner.screening.screener import ScreenedToken


@dataclass(frozen=True, slots=True)
class ScoredToken:
    token: ScreenedToken
    factors: Mapping[FactorId, float]
    score: float


class Scorer:
    def __init__(self, factors: tuple[ScoreFactor, ...], warning_penalty: float) -> None:
        self._factors = factors
        self._warning_penalty = warning_penalty

    @classmethod
    def build(cls, context: ScoringContext) -> Scorer:
        return cls(tuple(kind(context) for kind in FACTOR_TYPES), context.scoring.warning_penalty_points)

    @property
    def factors(self) -> tuple[ScoreFactor, ...]:
        return self._factors

    def score(self, task: ScoringTask) -> ScoredToken:
        values = {factor.factor_id: factor.value(task) for factor in self._factors}
        weighted = sum(factor.weight * values[factor.factor_id] for factor in self._factors) * PERCENT
        penalty = self._warning_penalty * len(task.token.warnings)
        return ScoredToken(token=task.token, factors=values, score=max(weighted - penalty, 0.0))
