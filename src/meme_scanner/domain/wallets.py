lazy from dataclasses import dataclass
lazy from datetime import datetime


@dataclass(frozen=True, slots=True)
class EarlyBuy:
    mint: str
    wallet: str
    slot_offset: int
    tokens: float
    sol_spent: float
    sniper: bool
    creator: bool


@dataclass(frozen=True, slots=True)
class TracedCoin:
    mint: str
    winner: bool
    peak_multiple: float


@dataclass(frozen=True, slots=True)
class WalletScore:
    wallet: str
    coins: int
    winners: int
    hit_rate: float
    lift: float
    chance_of_luck: float
    median_entry_slot: float
    median_sol: float


@dataclass(frozen=True, slots=True)
class WalletPosition:
    wallet: str
    mint: str
    opened_at: datetime | None
    transactions: int
    sol_spent: float
    sol_received: float
    tokens_bought: float
    tokens_sold: float
    moved: int

    def is_closed(self, sold_share: float) -> bool:
        return (
            self.moved == 0
            and self.tokens_bought > 0
            and self.sol_spent > 0
            and self.tokens_sold >= self.tokens_bought * sold_share
        )

    @property
    def profit(self) -> float:
        return self.sol_received - self.sol_spent

    @property
    def roi(self) -> float:
        return self.sol_received / self.sol_spent - 1 if self.sol_spent > 0 else 0.0


@dataclass(frozen=True, slots=True)
class WindowPosition:
    wallet: str
    mint: str
    first_trade_at: datetime
    trades: int
    sol_spent: float
    sol_received: float
    tokens_bought: float
    tokens_sold: float

    @property
    def profit(self) -> float:
        return self.sol_received - self.sol_spent


@dataclass(frozen=True, slots=True)
class WalletWindow:
    wallet: str
    start: datetime
    end: datetime
    transactions: int
    capped: bool
    positions: tuple[WindowPosition, ...]


@dataclass(frozen=True, slots=True)
class EventPosition:
    event: str
    mint: str
    wallet: str
    first_trade_at: datetime
    trades: int
    sol_spent: float
    sol_received: float
    tokens_bought: float
    tokens_sold: float

    def profit(self, price: float) -> float:
        kept = max(self.tokens_bought - self.tokens_sold, 0.0)
        sold_share = min(1.0, self.tokens_bought / self.tokens_sold) if self.tokens_sold > 0 else 0.0
        return self.sol_received * sold_share + kept * price - self.sol_spent

    @property
    def taken_profit(self) -> float:
        return self.profit(0.0)


@dataclass(frozen=True, slots=True)
class EventRead:
    event: str
    mint: str
    start: datetime
    end: datetime
    transactions: int
    capped: bool
    last_price: float
    positions: tuple[EventPosition, ...]


@dataclass(frozen=True, slots=True)
class WalletBuy:
    wallet: str
    mint: str
    sol: float
    at: datetime


@dataclass(frozen=True, slots=True)
class FollowedBuy:
    buy: WalletBuy
    record: str
