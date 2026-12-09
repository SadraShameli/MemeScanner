lazy import math
lazy from abc import ABC, abstractmethod
lazy from dataclasses import dataclass
lazy from datetime import datetime
lazy from enum import StrEnum

lazy from meme_scanner.registry import Discoverable
lazy from meme_scanner.screening.screener import ScreenedToken
lazy from meme_scanner.settings import ScoringSettings, ScreeningThresholds

PERCENT = 100.0


class FactorId(StrEnum):
    LIQUIDITY = "liquidity"
    ACTIVITY = "activity"
    BUY_PRESSURE = "buy_pressure"
    MOMENTUM = "momentum"
    HOLDERS = "holders"
    DISTRIBUTION = "distribution"
    INSIDERS = "insiders"
    MATURITY = "maturity"
    ORGANIC = "organic"


@dataclass(frozen=True, slots=True)
class ScoringContext:
    scoring: ScoringSettings
    thresholds: ScreeningThresholds


@dataclass(frozen=True, slots=True)
class ScoringTask:
    token: ScreenedToken
    now: datetime


def unit(value: float) -> float:
    return min(max(value, 0.0), 1.0)


def log_scale(value: float, low: float, high: float) -> float:
    if value <= 0:
        return 0.0
    return unit((math.log10(value) - math.log10(low)) / (math.log10(high) - math.log10(low)))


class ScoreFactor(ABC, Discoverable):
    def __init__(self, context: ScoringContext) -> None:
        self._scoring = context.scoring
        self._thresholds = context.thresholds

    @property
    @abstractmethod
    def factor_id(self) -> FactorId: ...

    @property
    @abstractmethod
    def weight(self) -> float: ...

    @abstractmethod
    def value(self, task: ScoringTask) -> float: ...
