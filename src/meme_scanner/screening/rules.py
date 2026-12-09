lazy from abc import abstractmethod
lazy from typing import override

lazy from meme_scanner.domain.activity import TokenActivity
lazy from meme_scanner.domain.market import TradeWindow
lazy from meme_scanner.domain.risk import RiskCheck, RiskLevel, TokenRisk
lazy from meme_scanner.screening.rule import Finding, RuleId, RuleStage, ScreeningRule, ScreeningSubject


class MarketRule(ScreeningRule):
    @property
    @override
    def stage(self) -> RuleStage:
        return RuleStage.MARKET


class RiskRule(ScreeningRule):
    @property
    @override
    def stage(self) -> RuleStage:
        return RuleStage.RISK

    @override
    def evaluate(self, subject: ScreeningSubject) -> Finding | None:
        if subject.risk is None:
            return None
        return self._evaluate_risk(subject.risk)

    @abstractmethod
    def _evaluate_risk(self, risk: TokenRisk) -> Finding | None: ...


class MinLiquidityRule(MarketRule):
    @property
    @override
    def rule_id(self) -> RuleId:
        return RuleId.MIN_LIQUIDITY

    @override
    def evaluate(self, subject: ScreeningSubject) -> Finding | None:
        liquidity = subject.market.liquidity_usd
        floor = self._thresholds.min_liquidity_usd
        if liquidity < floor:
            return self._reject(f"liquidity ${liquidity:,.0f} below ${floor:,.0f}")
        return None


class PlausibleValuationRule(MarketRule):
    @property
    @override
    def rule_id(self) -> RuleId:
        return RuleId.PLAUSIBLE_VALUATION

    @override
    def evaluate(self, subject: ScreeningSubject) -> Finding | None:
        market_cap = subject.market.market_cap_usd
        liquidity = subject.market.primary.liquidity_usd
        if market_cap is None or market_cap <= 0:
            return self._reject("no market cap reported")
        if market_cap > self._thresholds.max_plausible_market_cap_usd:
            return self._reject(f"implausible market cap ${market_cap:,.0f} (fake pool)")
        if liquidity > market_cap * self._thresholds.max_liquidity_to_market_cap:
            return self._reject(
                f"pool liquidity ${liquidity:,.0f} vs market cap ${market_cap:,.0f} (fake pool)"
            )
        return None


class MinVolumeRule(MarketRule):
    @property
    @override
    def rule_id(self) -> RuleId:
        return RuleId.MIN_VOLUME

    @override
    def evaluate(self, subject: ScreeningSubject) -> Finding | None:
        volume = subject.market.volume(TradeWindow.H24)
        floor = self._thresholds.min_volume_24h_usd
        if volume < floor:
            return self._reject(f"24h volume ${volume:,.0f} below ${floor:,.0f}")
        return None


class MinAgeRule(MarketRule):
    @property
    @override
    def rule_id(self) -> RuleId:
        return RuleId.MIN_AGE

    @override
    def evaluate(self, subject: ScreeningSubject) -> Finding | None:
        age = subject.market.age(subject.now)
        if age is None:
            return self._warn("pair age unknown")
        if age < self._thresholds.min_age:
            return self._warn(f"only {age.total_seconds() / 3600:.0f}h old")
        return None


class RecentPumpRule(MarketRule):
    @property
    @override
    def rule_id(self) -> RuleId:
        return RuleId.RECENT_PUMP

    @override
    def evaluate(self, subject: ScreeningSubject) -> Finding | None:
        change = subject.market.price_change_pct(TradeWindow.H24)
        day_volume = subject.market.volume(TradeWindow.H24)
        if change is None or day_volume <= 0:
            return None
        recent_share = subject.market.volume(TradeWindow.H6) / day_volume
        if change >= self._thresholds.pump_alone_change_24h_pct:
            return self._warn(f"up {change:.0f}% in 24h")
        if (
            change >= self._thresholds.pump_change_24h_pct
            and recent_share >= self._thresholds.pump_volume_share_6h
        ):
            return self._warn(
                f"up {change:.0f}% in 24h with {recent_share:.0%} of the day's volume in the last 6h"
            )
        return None


class OfficialImpersonationRule(MarketRule):
    @property
    @override
    def rule_id(self) -> RuleId:
        return RuleId.OFFICIAL_IMPERSONATION

    @override
    def evaluate(self, subject: ScreeningSubject) -> Finding | None:
        borrowed = [link for link in subject.market.links if self._context.official.owns(link)]
        if borrowed:
            return self._warn(f"links to official pages it does not own: {', '.join(borrowed)}")
        return None


class RiskReportRule(ScreeningRule):
    @property
    @override
    def rule_id(self) -> RuleId:
        return RuleId.RISK_REPORT

    @property
    @override
    def stage(self) -> RuleStage:
        return RuleStage.RISK

    @override
    def evaluate(self, subject: ScreeningSubject) -> Finding | None:
        match subject.risk_check:
            case RiskCheck.FOUND:
                return None
            case RiskCheck.NOT_SUPPORTED:
                return self._warn("chain has no automated contract audit: safety unverified")
            case RiskCheck.NOT_INDEXED:
                return self._reject("RugCheck has no report for this token: contract safety unverified")
            case RiskCheck.UNAVAILABLE:
                return self._reject("RugCheck could not be reached this run: safety not checked")


class RuggedRule(RiskRule):
    @property
    @override
    def rule_id(self) -> RuleId:
        return RuleId.RUGGED

    @override
    def _evaluate_risk(self, risk: TokenRisk) -> Finding | None:
        return self._reject("RugCheck marks this token as rugged") if risk.rugged else None


class MintAuthorityRule(RiskRule):
    @property
    @override
    def rule_id(self) -> RuleId:
        return RuleId.MINT_AUTHORITY

    @override
    def _evaluate_risk(self, risk: TokenRisk) -> Finding | None:
        return (
            self._reject("mint authority active: supply can be inflated")
            if risk.mint_authority_active
            else None
        )


class FreezeAuthorityRule(RiskRule):
    @property
    @override
    def rule_id(self) -> RuleId:
        return RuleId.FREEZE_AUTHORITY

    @override
    def _evaluate_risk(self, risk: TokenRisk) -> Finding | None:
        if risk.freeze_authority_active:
            return self._reject("freeze authority active: your tokens can be frozen")
        return None


class DangerRisksRule(RiskRule):
    @property
    @override
    def rule_id(self) -> RuleId:
        return RuleId.DANGER_RISKS

    @override
    def _evaluate_risk(self, risk: TokenRisk) -> Finding | None:
        danger = risk.risks_at(RiskLevel.DANGER)
        if danger:
            return self._reject("RugCheck danger: " + "; ".join(r.name for r in danger))
        return None


class WarnRisksRule(RiskRule):
    @property
    @override
    def rule_id(self) -> RuleId:
        return RuleId.WARN_RISKS

    @override
    def _evaluate_risk(self, risk: TokenRisk) -> Finding | None:
        warnings = risk.risks_at(RiskLevel.WARN)
        if warnings:
            return self._warn("RugCheck warning: " + "; ".join(r.name for r in warnings))
        return None


class InsiderNetworkRule(RiskRule):
    @property
    @override
    def rule_id(self) -> RuleId:
        return RuleId.INSIDER_NETWORK

    @override
    def _evaluate_risk(self, risk: TokenRisk) -> Finding | None:
        share = risk.insider_network_share
        if share >= self._thresholds.insider_warn_share:
            return self._warn(f"small linked wallet clusters hold {share:.0%} of supply")
        return None


class TopHoldersRule(RiskRule):
    @property
    @override
    def rule_id(self) -> RuleId:
        return RuleId.TOP_HOLDERS

    @override
    def _evaluate_risk(self, risk: TokenRisk) -> Finding | None:
        pct = risk.top_holders_pct
        if pct is None:
            return self._warn("top holder data unavailable")
        message = f"top {self._thresholds.top_holder_count} wallets (excluding pools) hold {pct:.1f}%"
        if pct >= self._thresholds.top_holders_reject_pct:
            return self._reject(message)
        if pct >= self._thresholds.top_holders_warn_pct:
            return self._warn(message)
        return None


class HolderCountRule(RiskRule):
    @property
    @override
    def rule_id(self) -> RuleId:
        return RuleId.HOLDER_COUNT

    @override
    def _evaluate_risk(self, risk: TokenRisk) -> Finding | None:
        if risk.holder_count is None:
            return self._warn("holder count unavailable")
        if risk.holder_count < self._thresholds.min_holders:
            return self._warn(f"only {risk.holder_count} holders")
        return None


class MutableMetadataRule(RiskRule):
    @property
    @override
    def rule_id(self) -> RuleId:
        return RuleId.MUTABLE_METADATA

    @override
    def _evaluate_risk(self, risk: TokenRisk) -> Finding | None:
        return self._warn("token metadata is still mutable") if risk.metadata_mutable else None


class PaidAttentionRule(ScreeningRule):
    @property
    @override
    def rule_id(self) -> RuleId:
        return RuleId.PAID_ATTENTION

    @property
    @override
    def stage(self) -> RuleStage:
        return RuleStage.RISK

    @override
    def evaluate(self, subject: ScreeningSubject) -> Finding | None:
        if subject.promotion is None:
            return None
        window = self._thresholds.paid_attention_window
        bought = subject.promotion.attention_bought_since(subject.now - window)
        if not bought:
            return None
        return self._warn(f"{len(bought)} paid DEX Screener boosts or ads in the last {window.days} days")


class ActivityRule(ScreeningRule):
    @property
    @override
    def stage(self) -> RuleStage:
        return RuleStage.RISK

    @override
    def evaluate(self, subject: ScreeningSubject) -> Finding | None:
        if subject.activity is None:
            return None
        return self._evaluate_activity(subject.activity)

    @abstractmethod
    def _evaluate_activity(self, activity: TokenActivity) -> Finding | None: ...


class SerialDeployerRule(ActivityRule):
    @property
    @override
    def rule_id(self) -> RuleId:
        return RuleId.SERIAL_DEPLOYER

    @override
    def _evaluate_activity(self, activity: TokenActivity) -> Finding | None:
        launches = activity.dev_launches
        if launches is not None and launches >= self._thresholds.serial_deployer_launches:
            return self._warn(f"deployer has launched {launches:,} tokens")
        return None


class BotHoldersRule(ActivityRule):
    @property
    @override
    def rule_id(self) -> RuleId:
        return RuleId.BOT_HOLDERS

    @override
    def _evaluate_activity(self, activity: TokenActivity) -> Finding | None:
        share = activity.bot_holders_pct
        if share is not None and share >= self._thresholds.bot_holders_warn_pct:
            return self._warn(f"bots hold {share:.1f}% of supply")
        return None


class BundledSupplyRule(ActivityRule):
    @property
    @override
    def rule_id(self) -> RuleId:
        return RuleId.BUNDLED_SUPPLY

    @override
    def _evaluate_activity(self, activity: TokenActivity) -> Finding | None:
        share = activity.bundled_holding_pct
        if share is None:
            return None
        if share >= self._thresholds.bundled_reject_pct:
            return self._reject(f"launch bundlers still hold {share:.1f}% of supply")
        if share >= self._thresholds.bundled_warn_pct:
            return self._warn(f"launch bundlers still hold {share:.1f}% of supply")
        return None


class DevHoldingRule(ActivityRule):
    @property
    @override
    def rule_id(self) -> RuleId:
        return RuleId.DEV_HOLDING

    @override
    def _evaluate_activity(self, activity: TokenActivity) -> Finding | None:
        share = activity.dev_holding_pct
        if share is not None and share >= self._thresholds.dev_holding_warn_pct:
            return self._warn(f"deployer still holds {share:.1f}% of supply")
        return None


class OrganicActivityRule(ActivityRule):
    @property
    @override
    def rule_id(self) -> RuleId:
        return RuleId.ORGANIC_ACTIVITY

    @override
    def _evaluate_activity(self, activity: TokenActivity) -> Finding | None:
        score = activity.organic_score
        if score is not None and score < self._thresholds.min_organic_score:
            return self._warn(f"organic score {score:.0f}/100: trading looks mostly automated")
        return None


RULE_TYPES = ScreeningRule.concrete_types()
