lazy from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class TokenActivity:
    organic_score: float | None
    bot_holders_pct: float | None
    bundled_holding_pct: float | None
    dev_holding_pct: float | None
    dev_launches: int | None
    launchpad: str | None
