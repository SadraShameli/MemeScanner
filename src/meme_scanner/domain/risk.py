lazy import logging
lazy from dataclasses import dataclass
lazy from enum import StrEnum

logger = logging.getLogger(__name__)


class RiskLevel(StrEnum):
    DANGER = "danger"
    WARN = "warn"
    INFO = "info"

    @classmethod
    def parse(cls, raw: str) -> RiskLevel:
        try:
            return cls(raw.lower())
        except ValueError:
            logger.warning("unknown RugCheck risk level %r, treating it as a warning", raw)
            return RiskLevel.WARN


class RiskCheck(StrEnum):
    FOUND = "found"
    NOT_INDEXED = "not_indexed"
    UNAVAILABLE = "unavailable"
    NOT_SUPPORTED = "not_supported"


@dataclass(frozen=True, slots=True)
class ReportedRisk:
    name: str
    level: RiskLevel


@dataclass(frozen=True, slots=True)
class TokenRisk:
    mint_authority_active: bool
    freeze_authority_active: bool
    rugged: bool
    metadata_mutable: bool
    reported: tuple[ReportedRisk, ...]
    top_holders_pct: float | None
    insider_network_share: float
    holder_count: int | None

    def risks_at(self, level: RiskLevel) -> tuple[ReportedRisk, ...]:
        return tuple(r for r in self.reported if r.level is level)
