lazy from abc import ABC, abstractmethod
lazy from dataclasses import dataclass
lazy from datetime import datetime
lazy from enum import StrEnum

lazy from meme_scanner.domain.activity import TokenActivity
lazy from meme_scanner.domain.market import TokenMarket
lazy from meme_scanner.domain.official import OfficialPresence
lazy from meme_scanner.domain.promotion import TokenPromotion
lazy from meme_scanner.domain.risk import RiskCheck, TokenRisk
lazy from meme_scanner.registry import Discoverable
lazy from meme_scanner.settings import ScreeningThresholds


class Severity(StrEnum):
    REJECT = "reject"
    WARN = "warn"


class RuleStage(StrEnum):
    MARKET = "market"
    RISK = "risk"


class RuleId(StrEnum):
    MIN_LIQUIDITY = "min_liquidity"
    PLAUSIBLE_VALUATION = "plausible_valuation"
    MIN_VOLUME = "min_volume"
    MIN_AGE = "min_age"
    OFFICIAL_IMPERSONATION = "official_impersonation"
    RISK_REPORT = "risk_report"
    RUGGED = "rugged"
    MINT_AUTHORITY = "mint_authority"
    FREEZE_AUTHORITY = "freeze_authority"
    DANGER_RISKS = "danger_risks"
    WARN_RISKS = "warn_risks"
    INSIDER_NETWORK = "insider_network"
    TOP_HOLDERS = "top_holders"
    HOLDER_COUNT = "holder_count"
    MUTABLE_METADATA = "mutable_metadata"
    SERIAL_DEPLOYER = "serial_deployer"
    BOT_HOLDERS = "bot_holders"
    BUNDLED_SUPPLY = "bundled_supply"
    DEV_HOLDING = "dev_holding"
    ORGANIC_ACTIVITY = "organic_activity"
    RECENT_PUMP = "recent_pump"
    PAID_ATTENTION = "paid_attention"


@dataclass(frozen=True, slots=True)
class Finding:
    rule: RuleId
    severity: Severity
    message: str


@dataclass(frozen=True, slots=True)
class RuleContext:
    thresholds: ScreeningThresholds
    official: OfficialPresence


@dataclass(frozen=True, slots=True)
class ScreeningSubject:
    market: TokenMarket
    risk: TokenRisk | None
    risk_check: RiskCheck
    activity: TokenActivity | None
    promotion: TokenPromotion | None
    now: datetime


class ScreeningRule(ABC, Discoverable):
    def __init__(self, context: RuleContext) -> None:
        self._context = context
        self._thresholds = context.thresholds

    @property
    @abstractmethod
    def rule_id(self) -> RuleId: ...

    @property
    @abstractmethod
    def stage(self) -> RuleStage: ...

    @abstractmethod
    def evaluate(self, subject: ScreeningSubject) -> Finding | None: ...

    def _reject(self, message: str) -> Finding:
        return Finding(rule=self.rule_id, severity=Severity.REJECT, message=message)

    def _warn(self, message: str) -> Finding:
        return Finding(rule=self.rule_id, severity=Severity.WARN, message=message)
