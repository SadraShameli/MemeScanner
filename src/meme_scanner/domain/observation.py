lazy from dataclasses import dataclass
lazy from datetime import datetime

lazy from meme_scanner.domain.market import TokenIdentity


@dataclass(frozen=True, slots=True)
class TokenObservation:
    token: TokenIdentity
    price_usd: float | None
    liquidity_usd: float
    market_cap_usd: float | None
    volume_24h_usd: float
    buys_6h: int
    sells_6h: int
    change_24h_pct: float | None
    pair_count: int
    holders: int | None
    top10_pct: float | None
    insider_share: float | None
    score: float | None
    rejected: bool
    findings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class TokenSnapshot:
    captured_at: datetime
    liquidity_usd: float
    market_cap_usd: float | None
    volume_24h_usd: float
    change_24h_pct: float | None
    holders: int | None
    top10_pct: float | None
    insider_share: float | None
    score: float | None
    rejected: bool
    findings: tuple[str, ...]
