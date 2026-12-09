lazy from collections.abc import Mapping
lazy from dataclasses import dataclass
lazy from datetime import UTC, datetime, timedelta
lazy from enum import StrEnum

lazy from meme_scanner.domain.chain import Chain


class TradeWindow(StrEnum):
    M5 = "m5"
    H1 = "h1"
    H6 = "h6"
    H24 = "h24"


class PairSide(StrEnum):
    BASE = "base"
    QUOTE = "quote"


@dataclass(frozen=True, slots=True)
class TradeCount:
    buys: int
    sells: int

    def mirrored(self) -> TradeCount:
        return TradeCount(buys=self.sells, sells=self.buys)

    @property
    def total(self) -> int:
        return self.buys + self.sells

    @property
    def buy_share(self) -> float | None:
        if self.total == 0:
            return None
        return self.buys / self.total

    def __add__(self, other: TradeCount) -> TradeCount:
        return TradeCount(buys=self.buys + other.buys, sells=self.sells + other.sells)


EMPTY_TRADES = TradeCount(buys=0, sells=0)


@dataclass(frozen=True, slots=True)
class TokenRef:
    chain: Chain
    address: str


@dataclass(frozen=True, slots=True)
class TokenIdentity:
    chain: Chain
    address: str
    symbol: str
    name: str

    @property
    def ref(self) -> TokenRef:
        return TokenRef(chain=self.chain, address=self.address)


@dataclass(frozen=True, slots=True)
class PairSnapshot:
    token: TokenIdentity
    side: PairSide
    pair_address: str
    price_usd: float | None
    liquidity_usd: float
    market_cap_usd: float | None
    fdv_usd: float | None
    volume_usd: Mapping[TradeWindow, float]
    trades: Mapping[TradeWindow, TradeCount]
    price_change_pct: Mapping[TradeWindow, float]
    created_at: datetime | None
    links: tuple[str, ...]

    def volume(self, window: TradeWindow) -> float:
        return self.volume_usd.get(window, 0.0)

    def trade_count(self, window: TradeWindow) -> TradeCount:
        return self.trades.get(window, EMPTY_TRADES)


@dataclass(frozen=True, slots=True)
class TokenMarket:
    token: TokenIdentity
    pairs: tuple[PairSnapshot, ...]

    @property
    def primary(self) -> PairSnapshot:
        priced = [p for p in self.pairs if p.side is PairSide.BASE] or list(self.pairs)
        return max(priced, key=lambda p: p.liquidity_usd)

    @property
    def liquidity_usd(self) -> float:
        return sum(p.liquidity_usd for p in self.pairs)

    def volume(self, window: TradeWindow) -> float:
        return sum(p.volume(window) for p in self.pairs)

    def trade_count(self, window: TradeWindow) -> TradeCount:
        total = EMPTY_TRADES
        for pair in self.pairs:
            total += pair.trade_count(window)
        return total

    def price_change_pct(self, window: TradeWindow) -> float | None:
        return self.primary.price_change_pct.get(window)

    @property
    def market_cap_usd(self) -> float | None:
        primary = self.primary
        return primary.market_cap_usd if primary.market_cap_usd is not None else primary.fdv_usd

    @property
    def created_at(self) -> datetime | None:
        stamps = [p.created_at for p in self.pairs if p.created_at is not None]
        return min(stamps) if stamps else None

    def age(self, now: datetime) -> timedelta | None:
        created = self.created_at
        return None if created is None else now - created

    @property
    def links(self) -> tuple[str, ...]:
        return tuple(sorted({link for pair in self.pairs for link in pair.links}))

    @property
    def history_pools(self) -> tuple[str, ...]:
        pools = [self.primary.pair_address]
        launched = self.created_at
        launch = next((p.pair_address for p in self.pairs if launched and p.created_at == launched), None)
        if launch is not None and launch not in pools:
            pools.append(launch)
        return tuple(pools)

    @property
    def url(self) -> str:
        return self.token.chain.dexscreener_url(self.primary.pair_address)


def utc_from_millis(millis: int) -> datetime:
    return datetime.fromtimestamp(millis / 1000, tz=UTC)
