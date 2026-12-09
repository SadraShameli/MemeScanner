lazy from typing import override

lazy from meme_scanner.domain.candles import SECONDS_PER_DAY
lazy from meme_scanner.domain.market import TradeWindow
lazy from meme_scanner.scoring.factor import PERCENT, FactorId, ScoreFactor, ScoringTask, log_scale, unit

MOMENTUM_NEUTRAL = 0.5


class LiquidityFactor(ScoreFactor):
    @property
    @override
    def factor_id(self) -> FactorId:
        return FactorId.LIQUIDITY

    @property
    @override
    def weight(self) -> float:
        return self._scoring.liquidity_weight

    @override
    def value(self, task: ScoringTask) -> float:
        floor = self._thresholds.min_liquidity_usd
        return log_scale(task.token.market.liquidity_usd, floor, self._scoring.liquidity_full_usd)


class ActivityFactor(ScoreFactor):
    @property
    @override
    def factor_id(self) -> FactorId:
        return FactorId.ACTIVITY

    @property
    @override
    def weight(self) -> float:
        return self._scoring.activity_weight

    @override
    def value(self, task: ScoringTask) -> float:
        volume = task.token.market.volume(TradeWindow.H24)
        return log_scale(volume, self._thresholds.min_volume_24h_usd, self._scoring.volume_full_usd)


class BuyPressureFactor(ScoreFactor):
    @property
    @override
    def factor_id(self) -> FactorId:
        return FactorId.BUY_PRESSURE

    @property
    @override
    def weight(self) -> float:
        return self._scoring.buy_pressure_weight

    @override
    def value(self, task: ScoringTask) -> float:
        share = task.token.market.trade_count(TradeWindow.H6).buy_share
        if share is None:
            return 0.0
        return unit((share - self._scoring.buy_share_floor) / self._scoring.buy_share_span)


class MomentumFactor(ScoreFactor):
    @property
    @override
    def factor_id(self) -> FactorId:
        return FactorId.MOMENTUM

    @property
    @override
    def weight(self) -> float:
        return self._scoring.momentum_weight

    @override
    def value(self, task: ScoringTask) -> float:
        change = task.token.market.price_change_pct(TradeWindow.H6)
        return 0.0 if change is None else unit(MOMENTUM_NEUTRAL + change / PERCENT)


class HoldersFactor(ScoreFactor):
    @property
    @override
    def factor_id(self) -> FactorId:
        return FactorId.HOLDERS

    @property
    @override
    def weight(self) -> float:
        return self._scoring.holders_weight

    @override
    def value(self, task: ScoringTask) -> float:
        risk = task.token.risk
        if risk is None or risk.holder_count is None:
            return 0.0
        return log_scale(float(risk.holder_count), self._thresholds.min_holders, self._scoring.holders_full)


class DistributionFactor(ScoreFactor):
    @property
    @override
    def factor_id(self) -> FactorId:
        return FactorId.DISTRIBUTION

    @property
    @override
    def weight(self) -> float:
        return self._scoring.distribution_weight

    @override
    def value(self, task: ScoringTask) -> float:
        risk = task.token.risk
        if risk is None or risk.top_holders_pct is None:
            return 0.0
        return unit(1 - risk.top_holders_pct / self._thresholds.top_holders_reject_pct)


class InsidersFactor(ScoreFactor):
    @property
    @override
    def factor_id(self) -> FactorId:
        return FactorId.INSIDERS

    @property
    @override
    def weight(self) -> float:
        return self._scoring.insiders_weight

    @override
    def value(self, task: ScoringTask) -> float:
        risk = task.token.risk
        if risk is None:
            return 0.0
        return unit(1 - risk.insider_network_share / self._scoring.insider_share_ceiling)


class MaturityFactor(ScoreFactor):
    @property
    @override
    def factor_id(self) -> FactorId:
        return FactorId.MATURITY

    @property
    @override
    def weight(self) -> float:
        return self._scoring.maturity_weight

    @override
    def value(self, task: ScoringTask) -> float:
        age = task.token.market.age(task.now)
        days = 0.0 if age is None else age.total_seconds() / SECONDS_PER_DAY
        return log_scale(max(days, 1.0), 1.0, self._scoring.maturity_full_days)


class OrganicFactor(ScoreFactor):
    @property
    @override
    def factor_id(self) -> FactorId:
        return FactorId.ORGANIC

    @property
    @override
    def weight(self) -> float:
        return self._scoring.organic_weight

    @override
    def value(self, task: ScoringTask) -> float:
        activity = task.token.activity
        if activity is None or activity.organic_score is None:
            return 0.0
        return unit(activity.organic_score / self._scoring.organic_score_full)


FACTOR_TYPES = ScoreFactor.concrete_types()
