lazy from dataclasses import dataclass, replace
lazy from datetime import datetime

lazy from meme_scanner.domain.activity import TokenActivity
lazy from meme_scanner.domain.market import TokenMarket, TradeWindow
lazy from meme_scanner.domain.observation import TokenObservation
lazy from meme_scanner.domain.promotion import TokenPromotion
lazy from meme_scanner.domain.risk import RiskCheck, TokenRisk
lazy from meme_scanner.screening.registry import RuleSet
lazy from meme_scanner.screening.rule import Finding, RuleStage, ScreeningSubject, Severity


@dataclass(frozen=True, slots=True)
class ScreenedToken:
    market: TokenMarket
    risk: TokenRisk | None
    risk_check: RiskCheck
    activity: TokenActivity | None
    promotion: TokenPromotion | None
    findings: tuple[Finding, ...]

    @classmethod
    def unscreened(cls, market: TokenMarket) -> ScreenedToken:
        return cls(
            market=market,
            risk=None,
            risk_check=RiskCheck.NOT_SUPPORTED,
            activity=None,
            promotion=None,
            findings=(),
        )

    @property
    def rejected(self) -> bool:
        return any(f.severity is Severity.REJECT for f in self.findings)

    @property
    def rejections(self) -> tuple[Finding, ...]:
        return tuple(f for f in self.findings if f.severity is Severity.REJECT)

    @property
    def warnings(self) -> tuple[Finding, ...]:
        return tuple(f for f in self.findings if f.severity is Severity.WARN)

    def observe(self, score: float | None) -> TokenObservation:
        market = self.market
        trades = market.trade_count(TradeWindow.H6)
        risk = self.risk
        return TokenObservation(
            token=market.token,
            price_usd=market.primary.price_usd,
            liquidity_usd=market.liquidity_usd,
            market_cap_usd=market.market_cap_usd,
            volume_24h_usd=market.volume(TradeWindow.H24),
            buys_6h=trades.buys,
            sells_6h=trades.sells,
            change_24h_pct=market.price_change_pct(TradeWindow.H24),
            pair_count=len(market.pairs),
            holders=None if risk is None else risk.holder_count,
            top10_pct=None if risk is None else risk.top_holders_pct,
            insider_share=None if risk is None else risk.insider_network_share,
            score=score,
            rejected=self.rejected,
            findings=tuple(f"{f.severity.value}: {f.message}" for f in self.findings),
        )

    def with_risk(self, risk: TokenRisk | None, check: RiskCheck) -> ScreenedToken:
        return replace(self, risk=risk, risk_check=check)

    def with_activity(self, activity: TokenActivity | None) -> ScreenedToken:
        return replace(self, activity=activity)

    def with_promotion(self, promotion: TokenPromotion | None) -> ScreenedToken:
        return replace(self, promotion=promotion)

    def extended(self, findings: tuple[Finding, ...]) -> ScreenedToken:
        return replace(self, findings=self.findings + findings)


class Screener:
    def __init__(self, rules: RuleSet) -> None:
        self._rules = rules

    def screen(self, token: ScreenedToken, stage: RuleStage, now: datetime) -> ScreenedToken:
        subject = ScreeningSubject(
            market=token.market,
            risk=token.risk,
            risk_check=token.risk_check,
            activity=token.activity,
            promotion=token.promotion,
            now=now,
        )
        found = tuple(f for rule in self._rules.at(stage) if (f := rule.evaluate(subject)) is not None)
        return token.extended(found)
