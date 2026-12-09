lazy from dataclasses import dataclass
lazy from datetime import datetime

lazy from meme_scanner.domain.candles import SECONDS_PER_DAY


@dataclass(frozen=True, slots=True)
class Graduation:
    mint: str
    graduated_at: datetime

    @property
    def day(self) -> int:
        return int(self.graduated_at.timestamp()) // SECONDS_PER_DAY


@dataclass(frozen=True, slots=True)
class CoinProfile:
    mint: str
    name: str
    symbol: str
    has_twitter: bool
    has_telegram: bool
    has_website: bool
    launchpad: str | None
    creator: str | None


@dataclass(frozen=True, slots=True)
class CurveProfile:
    mint: str
    curve_txs: int
    failed_share: float
    minutes_to_graduate: float
    txs_per_minute: float
    txs_first_slots: int
    distinct_slots_share: float
    sample_buyers: int
    sample_sellers: int
    creator_buy_share: float | None
    creator_sold: bool
    sniper_share: float | None
    top1_buyer_share: float | None
    top5_buyer_share: float | None
    max_buyers_in_one_slot: int
    sample_sol_spent: float
    creator: str | None


@dataclass(frozen=True, slots=True)
class ResolvedEvent:
    key: str
    title: str
    resolved_at: datetime
    volume_usd: float
    surprise: float | None

    @property
    def day(self) -> int:
        return int(self.resolved_at.timestamp()) // SECONDS_PER_DAY
