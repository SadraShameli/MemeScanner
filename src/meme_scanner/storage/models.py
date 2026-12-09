lazy from datetime import UTC, datetime
lazy from enum import StrEnum
lazy from types import MappingProxyType
lazy from typing import Annotated, override

lazy from sqlalchemy import JSON, DateTime, Dialect, Enum, ForeignKey, Index, LargeBinary, String
lazy from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
lazy from sqlalchemy.types import TypeDecorator

lazy from meme_scanner.domain.alert import AlertKind, QueuedAlert
lazy from meme_scanner.domain.basket import BasketOrder, BasketRound, RoundOutcome
lazy from meme_scanner.domain.candles import HistoryEnd
lazy from meme_scanner.domain.chain import Chain
lazy from meme_scanner.domain.dataset import CoinProfile, CurveProfile, Graduation, ResolvedEvent
lazy from meme_scanner.domain.market import TokenIdentity, TokenRef
lazy from meme_scanner.domain.observation import TokenObservation, TokenSnapshot
lazy from meme_scanner.domain.position import Position
lazy from meme_scanner.domain.trading import (
    ExitReason,
    Holding,
    LaunchedCoin,
    Strategy,
    TradeFill,
    TradeSide,
    WatchedLaunch,
)
lazy from meme_scanner.domain.wallets import (
    EarlyBuy,
    EventPosition,
    EventRead,
    TracedCoin,
    WalletPosition,
    WalletWindow,
    WindowPosition,
)

ENUM_COLUMN_LENGTH = 16
WIDE_ENUM_COLUMN_LENGTH = 32


DIGEST_LENGTH = 64

KeyText = Annotated[str, mapped_column(primary_key=True)]
KeyInt = Annotated[int, mapped_column(primary_key=True)]
KeyBool = Annotated[bool, mapped_column(primary_key=True)]
KeyChain = Annotated[Chain, mapped_column(primary_key=True)]
KeyTime = Annotated[datetime, mapped_column(primary_key=True)]
DigestKey = Annotated[str, mapped_column(String(DIGEST_LENGTH), primary_key=True)]
BodyDigest = Annotated[str, mapped_column(ForeignKey("response_bodies.digest"))]
RunKey = Annotated[int, mapped_column(ForeignKey("runs.id"), primary_key=True)]
Blob = Annotated[bytes, mapped_column(LargeBinary)]
JsonList = Annotated[list[str], mapped_column(JSON)]
IndexedText = Annotated[str, mapped_column(index=True)]
IndexedTime = Annotated[datetime, mapped_column(index=True)]


class UtcDateTime(TypeDecorator[datetime]):
    impl = DateTime
    cache_ok = True

    @override
    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        return None if value is None else value.astimezone(UTC).replace(tzinfo=None)

    @override
    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        return None if value is None else value.replace(tzinfo=UTC)


def stored_by_value(kind: type[StrEnum], length: int = ENUM_COLUMN_LENGTH) -> Enum:
    return Enum(
        kind, native_enum=False, length=length, values_callable=lambda members: [m.value for m in members]
    )


class Base(DeclarativeBase):
    type_annotation_map = MappingProxyType(
        {
            datetime: UtcDateTime(),
            Chain: stored_by_value(Chain),
            HistoryEnd: stored_by_value(HistoryEnd),
            AlertKind: stored_by_value(AlertKind, WIDE_ENUM_COLUMN_LENGTH),
        }
    )


class ResponseBody(Base):
    __tablename__ = "response_bodies"

    digest: Mapped[DigestKey]
    body: Mapped[Blob]


class ResponseFetch(Base):
    __tablename__ = "response_fetches"
    __table_args__ = (Index("ix_response_fetches_url_fetched_at", "url", "fetched_at"),)

    id: Mapped[KeyInt]
    url: Mapped[str]
    host: Mapped[str]
    fetched_at: Mapped[datetime]
    digest: Mapped[BodyDigest]


class StoredCandle(Base):
    __tablename__ = "candles"

    network: Mapped[KeyText]
    pool: Mapped[KeyText]
    token: Mapped[KeyText]
    day: Mapped[KeyInt]
    close: Mapped[float]
    volume_usd: Mapped[float]


class PoolReachRecord(Base):
    __tablename__ = "pool_reach"

    network: Mapped[KeyText]
    pool: Mapped[KeyText]
    token: Mapped[KeyText]
    oldest_day: Mapped[int]
    end: Mapped[HistoryEnd]


class Run(Base):
    __tablename__ = "runs"

    id: Mapped[KeyInt]
    theme: Mapped[IndexedText]
    started_at: Mapped[datetime]


class TokenRecord(Base):
    __tablename__ = "tokens"

    chain: Mapped[KeyChain]
    address: Mapped[KeyText]
    symbol: Mapped[str]
    name: Mapped[str]

    def to_identity(self) -> TokenIdentity:
        return TokenIdentity(chain=self.chain, address=self.address, symbol=self.symbol, name=self.name)


class ThemeMember(Base):
    __tablename__ = "theme_members"

    theme: Mapped[KeyText]
    chain: Mapped[KeyChain]
    address: Mapped[KeyText]
    first_seen: Mapped[datetime]
    last_seen: Mapped[datetime]

    def to_ref(self) -> TokenRef:
        return TokenRef(chain=self.chain, address=self.address)


class TokenSnapshotRecord(Base):
    __tablename__ = "token_snapshots"
    __table_args__ = (Index("ix_token_snapshots_token", "chain", "address", "run_id"),)

    run_id: Mapped[RunKey]
    chain: Mapped[KeyChain]
    address: Mapped[KeyText]
    price_usd: Mapped[float | None]
    liquidity_usd: Mapped[float]
    market_cap_usd: Mapped[float | None]
    volume_24h_usd: Mapped[float]
    buys_6h: Mapped[int]
    sells_6h: Mapped[int]
    change_24h_pct: Mapped[float | None]
    pair_count: Mapped[int]
    holders: Mapped[int | None]
    top10_pct: Mapped[float | None]
    insider_share: Mapped[float | None]
    score: Mapped[float | None]
    rejected: Mapped[bool]
    findings: Mapped[JsonList]

    @classmethod
    def from_observation(cls, run_id: int, observation: TokenObservation) -> TokenSnapshotRecord:
        return cls(
            run_id=run_id,
            chain=observation.token.chain,
            address=observation.token.address,
            price_usd=observation.price_usd,
            liquidity_usd=observation.liquidity_usd,
            market_cap_usd=observation.market_cap_usd,
            volume_24h_usd=observation.volume_24h_usd,
            buys_6h=observation.buys_6h,
            sells_6h=observation.sells_6h,
            change_24h_pct=observation.change_24h_pct,
            pair_count=observation.pair_count,
            holders=observation.holders,
            top10_pct=observation.top10_pct,
            insider_share=observation.insider_share,
            score=observation.score,
            rejected=observation.rejected,
            findings=list(observation.findings),
        )

    def to_observation(self, identity: TokenIdentity) -> TokenObservation:
        return TokenObservation(
            token=identity,
            price_usd=self.price_usd,
            liquidity_usd=self.liquidity_usd,
            market_cap_usd=self.market_cap_usd,
            volume_24h_usd=self.volume_24h_usd,
            buys_6h=self.buys_6h,
            sells_6h=self.sells_6h,
            change_24h_pct=self.change_24h_pct,
            pair_count=self.pair_count,
            holders=self.holders,
            top10_pct=self.top10_pct,
            insider_share=self.insider_share,
            score=self.score,
            rejected=self.rejected,
            findings=tuple(self.findings),
        )

    def to_snapshot(self, captured_at: datetime) -> TokenSnapshot:
        return TokenSnapshot(
            captured_at=captured_at,
            liquidity_usd=self.liquidity_usd,
            market_cap_usd=self.market_cap_usd,
            volume_24h_usd=self.volume_24h_usd,
            change_24h_pct=self.change_24h_pct,
            holders=self.holders,
            top10_pct=self.top10_pct,
            insider_share=self.insider_share,
            score=self.score,
            rejected=self.rejected,
            findings=tuple(self.findings),
        )


class AlertRecord(Base):
    __tablename__ = "alerts"

    key: Mapped[KeyText]
    kind: Mapped[AlertKind]
    chain: Mapped[Chain | None]
    address: Mapped[str | None]
    queued_at: Mapped[IndexedTime]
    sent_at: Mapped[datetime | None]
    text: Mapped[str]

    def to_queued(self) -> QueuedAlert:
        return QueuedAlert(key=self.key, text=self.text)


class PositionRecord(Base):
    __tablename__ = "positions"

    chain: Mapped[KeyChain]
    address: Mapped[KeyText]
    entry_price_usd: Mapped[float]
    take_profit_multiple: Mapped[float]
    stop_multiple: Mapped[float]
    opened_at: Mapped[datetime]

    def to_position(self) -> Position:
        return Position(
            token=TokenRef(chain=self.chain, address=self.address),
            entry_price_usd=self.entry_price_usd,
            take_profit_multiple=self.take_profit_multiple,
            stop_multiple=self.stop_multiple,
        )


class GraduationRecord(Base):
    __tablename__ = "graduations"

    mint: Mapped[KeyText]
    graduated_at: Mapped[IndexedTime]

    @classmethod
    def of(cls, graduation: Graduation) -> GraduationRecord:
        return cls(mint=graduation.mint, graduated_at=graduation.graduated_at)

    def to_graduation(self) -> Graduation:
        return Graduation(mint=self.mint, graduated_at=self.graduated_at)


class CoinProfileRecord(Base):
    __tablename__ = "coin_profiles"

    mint: Mapped[KeyText]
    name: Mapped[str]
    symbol: Mapped[str]
    has_twitter: Mapped[bool]
    has_telegram: Mapped[bool]
    has_website: Mapped[bool]
    launchpad: Mapped[str | None]
    creator: Mapped[str | None]

    @classmethod
    def of(cls, profile: CoinProfile) -> CoinProfileRecord:
        return cls(
            mint=profile.mint,
            name=profile.name,
            symbol=profile.symbol,
            has_twitter=profile.has_twitter,
            has_telegram=profile.has_telegram,
            has_website=profile.has_website,
            launchpad=profile.launchpad,
            creator=profile.creator,
        )

    def to_profile(self) -> CoinProfile:
        return CoinProfile(
            mint=self.mint,
            name=self.name,
            symbol=self.symbol,
            has_twitter=self.has_twitter,
            has_telegram=self.has_telegram,
            has_website=self.has_website,
            launchpad=self.launchpad,
            creator=self.creator,
        )


class CurveProfileRecord(Base):
    __tablename__ = "curve_profiles"

    mint: Mapped[KeyText]
    curve_txs: Mapped[int]
    failed_share: Mapped[float]
    minutes_to_graduate: Mapped[float]
    txs_per_minute: Mapped[float]
    txs_first_slots: Mapped[int]
    distinct_slots_share: Mapped[float]
    sample_buyers: Mapped[int]
    sample_sellers: Mapped[int]
    creator_buy_share: Mapped[float | None]
    creator_sold: Mapped[bool]
    sniper_share: Mapped[float | None]
    top1_buyer_share: Mapped[float | None]
    top5_buyer_share: Mapped[float | None]
    max_buyers_in_one_slot: Mapped[int]
    sample_sol_spent: Mapped[float]
    creator: Mapped[str | None]

    @classmethod
    def of(cls, profile: CurveProfile) -> CurveProfileRecord:
        return cls(
            mint=profile.mint,
            curve_txs=profile.curve_txs,
            failed_share=profile.failed_share,
            minutes_to_graduate=profile.minutes_to_graduate,
            txs_per_minute=profile.txs_per_minute,
            txs_first_slots=profile.txs_first_slots,
            distinct_slots_share=profile.distinct_slots_share,
            sample_buyers=profile.sample_buyers,
            sample_sellers=profile.sample_sellers,
            creator_buy_share=profile.creator_buy_share,
            creator_sold=profile.creator_sold,
            sniper_share=profile.sniper_share,
            top1_buyer_share=profile.top1_buyer_share,
            top5_buyer_share=profile.top5_buyer_share,
            max_buyers_in_one_slot=profile.max_buyers_in_one_slot,
            sample_sol_spent=profile.sample_sol_spent,
            creator=profile.creator,
        )

    def to_profile(self) -> CurveProfile:
        return CurveProfile(
            mint=self.mint,
            curve_txs=self.curve_txs,
            failed_share=self.failed_share,
            minutes_to_graduate=self.minutes_to_graduate,
            txs_per_minute=self.txs_per_minute,
            txs_first_slots=self.txs_first_slots,
            distinct_slots_share=self.distinct_slots_share,
            sample_buyers=self.sample_buyers,
            sample_sellers=self.sample_sellers,
            creator_buy_share=self.creator_buy_share,
            creator_sold=self.creator_sold,
            sniper_share=self.sniper_share,
            top1_buyer_share=self.top1_buyer_share,
            top5_buyer_share=self.top5_buyer_share,
            max_buyers_in_one_slot=self.max_buyers_in_one_slot,
            sample_sol_spent=self.sample_sol_spent,
            creator=self.creator,
        )


class ResolvedEventRecord(Base):
    __tablename__ = "resolved_events"

    key: Mapped[KeyText]
    title: Mapped[str]
    resolved_at: Mapped[IndexedTime]
    volume_usd: Mapped[float]
    surprise: Mapped[float | None]

    @classmethod
    def of(cls, event: ResolvedEvent) -> ResolvedEventRecord:
        return cls(
            key=event.key,
            title=event.title,
            resolved_at=event.resolved_at,
            volume_usd=event.volume_usd,
            surprise=event.surprise,
        )

    def to_event(self) -> ResolvedEvent:
        return ResolvedEvent(
            key=self.key,
            title=self.title,
            resolved_at=self.resolved_at,
            volume_usd=self.volume_usd,
            surprise=self.surprise,
        )


class TracedCoinRecord(Base):
    __tablename__ = "traced_coins"

    mint: Mapped[KeyText]
    winner: Mapped[bool]
    peak_multiple: Mapped[float]

    @classmethod
    def of(cls, coin: TracedCoin) -> TracedCoinRecord:
        return cls(mint=coin.mint, winner=coin.winner, peak_multiple=coin.peak_multiple)

    def to_coin(self) -> TracedCoin:
        return TracedCoin(mint=self.mint, winner=self.winner, peak_multiple=self.peak_multiple)


class EarlyBuyRecord(Base):
    __tablename__ = "early_buys"

    mint: Mapped[KeyText]
    wallet: Mapped[KeyText]
    slot_offset: Mapped[int]
    tokens: Mapped[float]
    sol_spent: Mapped[float]
    sniper: Mapped[bool]
    creator: Mapped[bool]

    @classmethod
    def of(cls, buy: EarlyBuy) -> EarlyBuyRecord:
        return cls(
            mint=buy.mint,
            wallet=buy.wallet,
            slot_offset=buy.slot_offset,
            tokens=buy.tokens,
            sol_spent=buy.sol_spent,
            sniper=buy.sniper,
            creator=buy.creator,
        )

    def to_buy(self) -> EarlyBuy:
        return EarlyBuy(
            mint=self.mint,
            wallet=self.wallet,
            slot_offset=self.slot_offset,
            tokens=self.tokens,
            sol_spent=self.sol_spent,
            sniper=self.sniper,
            creator=self.creator,
        )


class WalletPositionRecord(Base):
    __tablename__ = "wallet_positions"

    wallet: Mapped[KeyText]
    mint: Mapped[KeyText]
    opened_at: Mapped[datetime | None]
    transactions: Mapped[int]
    sol_spent: Mapped[float]
    sol_received: Mapped[float]
    tokens_bought: Mapped[float]
    tokens_sold: Mapped[float]
    moved: Mapped[int]

    @classmethod
    def of(cls, position: WalletPosition) -> WalletPositionRecord:
        return cls(
            wallet=position.wallet,
            mint=position.mint,
            opened_at=position.opened_at,
            transactions=position.transactions,
            sol_spent=position.sol_spent,
            sol_received=position.sol_received,
            tokens_bought=position.tokens_bought,
            tokens_sold=position.tokens_sold,
            moved=position.moved,
        )

    def to_position(self) -> WalletPosition:
        return WalletPosition(
            wallet=self.wallet,
            mint=self.mint,
            opened_at=self.opened_at,
            transactions=self.transactions,
            sol_spent=self.sol_spent,
            sol_received=self.sol_received,
            tokens_bought=self.tokens_bought,
            tokens_sold=self.tokens_sold,
            moved=self.moved,
        )


class WalletWindowRecord(Base):
    __tablename__ = "wallet_windows"

    wallet: Mapped[KeyText]
    start: Mapped[datetime]
    end: Mapped[datetime]
    transactions: Mapped[int]
    capped: Mapped[bool]

    @classmethod
    def of(cls, window: WalletWindow) -> WalletWindowRecord:
        return cls(
            wallet=window.wallet,
            start=window.start,
            end=window.end,
            transactions=window.transactions,
            capped=window.capped,
        )

    def to_window(self, positions: tuple[WindowPosition, ...]) -> WalletWindow:
        return WalletWindow(
            wallet=self.wallet,
            start=self.start,
            end=self.end,
            transactions=self.transactions,
            capped=self.capped,
            positions=positions,
        )


class WindowPositionRecord(Base):
    __tablename__ = "window_positions"

    wallet: Mapped[KeyText]
    mint: Mapped[KeyText]
    first_trade_at: Mapped[datetime]
    trades: Mapped[int]
    sol_spent: Mapped[float]
    sol_received: Mapped[float]
    tokens_bought: Mapped[float]
    tokens_sold: Mapped[float]

    @classmethod
    def of(cls, position: WindowPosition) -> WindowPositionRecord:
        return cls(
            wallet=position.wallet,
            mint=position.mint,
            first_trade_at=position.first_trade_at,
            trades=position.trades,
            sol_spent=position.sol_spent,
            sol_received=position.sol_received,
            tokens_bought=position.tokens_bought,
            tokens_sold=position.tokens_sold,
        )

    def to_position(self) -> WindowPosition:
        return WindowPosition(
            wallet=self.wallet,
            mint=self.mint,
            first_trade_at=self.first_trade_at,
            trades=self.trades,
            sol_spent=self.sol_spent,
            sol_received=self.sol_received,
            tokens_bought=self.tokens_bought,
            tokens_sold=self.tokens_sold,
        )


class EventReadRecord(Base):
    __tablename__ = "event_reads"

    event: Mapped[KeyText]
    mint: Mapped[KeyText]
    start: Mapped[datetime]
    end: Mapped[datetime]
    transactions: Mapped[int]
    capped: Mapped[bool]
    last_price: Mapped[float]

    @classmethod
    def of(cls, read: EventRead) -> EventReadRecord:
        return cls(
            event=read.event,
            mint=read.mint,
            start=read.start,
            end=read.end,
            transactions=read.transactions,
            capped=read.capped,
            last_price=read.last_price,
        )

    def to_read(self, positions: tuple[EventPosition, ...]) -> EventRead:
        return EventRead(
            event=self.event,
            mint=self.mint,
            start=self.start,
            end=self.end,
            transactions=self.transactions,
            capped=self.capped,
            last_price=self.last_price,
            positions=positions,
        )


class EventPositionRecord(Base):
    __tablename__ = "event_positions"

    event: Mapped[KeyText]
    mint: Mapped[KeyText]
    wallet: Mapped[KeyText]
    first_trade_at: Mapped[datetime]
    trades: Mapped[int]
    sol_spent: Mapped[float]
    sol_received: Mapped[float]
    tokens_bought: Mapped[float]
    tokens_sold: Mapped[float]

    def to_position(self) -> EventPosition:
        return EventPosition(
            event=self.event,
            mint=self.mint,
            wallet=self.wallet,
            first_trade_at=self.first_trade_at,
            trades=self.trades,
            sol_spent=self.sol_spent,
            sol_received=self.sol_received,
            tokens_bought=self.tokens_bought,
            tokens_sold=self.tokens_sold,
        )


class TradeHoldingRecord(Base):
    __tablename__ = "trade_holdings"

    mint: Mapped[KeyText]
    live: Mapped[KeyBool]
    symbol: Mapped[str]
    decimals: Mapped[int]
    tokens: Mapped[int]
    sol_spent: Mapped[float]
    entry_price_usd: Mapped[float]
    opened_at: Mapped[datetime]
    took_profit: Mapped[bool]
    strategy: Mapped[str]
    peak_price_usd: Mapped[float | None]
    trail_checked_at: Mapped[datetime | None]

    @classmethod
    def of(cls, holding: Holding) -> TradeHoldingRecord:
        return cls(
            mint=holding.mint,
            live=holding.live,
            symbol=holding.symbol,
            decimals=holding.decimals,
            tokens=holding.tokens,
            sol_spent=holding.sol_spent,
            entry_price_usd=holding.entry_price_usd,
            opened_at=holding.opened_at,
            took_profit=holding.took_profit,
            strategy=holding.strategy.value,
            peak_price_usd=holding.peak_price_usd,
            trail_checked_at=holding.trail_checked_at,
        )

    def to_holding(self) -> Holding:
        return Holding(
            mint=self.mint,
            symbol=self.symbol,
            decimals=self.decimals,
            tokens=self.tokens,
            sol_spent=self.sol_spent,
            entry_price_usd=self.entry_price_usd,
            opened_at=self.opened_at,
            took_profit=self.took_profit,
            live=self.live,
            strategy=Strategy(self.strategy),
            peak_price_usd=self.peak_price_usd,
            trail_checked_at=self.trail_checked_at,
        )


class TradeFillRecord(Base):
    __tablename__ = "trade_fills"

    id: Mapped[KeyInt]
    at: Mapped[datetime]
    mint: Mapped[str]
    symbol: Mapped[str]
    side: Mapped[str]
    sol: Mapped[float]
    tokens: Mapped[int]
    reason: Mapped[str | None]
    signature: Mapped[str | None]
    live: Mapped[bool]

    @classmethod
    def of(cls, fill: TradeFill) -> TradeFillRecord:
        return cls(
            at=fill.at,
            mint=fill.mint,
            symbol=fill.symbol,
            side=fill.side.value,
            sol=fill.sol,
            tokens=fill.tokens,
            reason=fill.reason.value if fill.reason is not None else None,
            signature=fill.signature,
            live=fill.live,
        )

    def to_fill(self) -> TradeFill:
        return TradeFill(
            at=self.at,
            mint=self.mint,
            symbol=self.symbol,
            side=TradeSide(self.side),
            sol=self.sol,
            tokens=self.tokens,
            reason=ExitReason(self.reason) if self.reason is not None else None,
            signature=self.signature,
            live=self.live,
        )


class BasketRoundRecord(Base):
    __tablename__ = "basket_rounds"

    at: Mapped[KeyTime]
    live: Mapped[KeyBool]
    outcome: Mapped[str]
    funded_usd: Mapped[float]
    sol: Mapped[float]
    funded_at: Mapped[datetime | None]
    usdc_before: Mapped[int | None]

    @classmethod
    def of(cls, basket_round: BasketRound, *, live: bool) -> BasketRoundRecord:
        return cls(
            at=basket_round.at,
            live=live,
            outcome=basket_round.outcome.value,
            funded_usd=basket_round.funded_usd,
            sol=basket_round.sol,
            funded_at=basket_round.funded_at,
            usdc_before=basket_round.usdc_before,
        )

    def to_round(self, orders: tuple[BasketOrder, ...]) -> BasketRound:
        return BasketRound(
            at=self.at,
            outcome=RoundOutcome(self.outcome),
            funded_usd=self.funded_usd,
            sol=self.sol,
            funded_at=self.funded_at,
            orders=orders,
            usdc_before=self.usdc_before,
        )


class BasketOrderRecord(Base):
    __tablename__ = "basket_orders"

    at: Mapped[KeyTime]
    live: Mapped[KeyBool]
    position: Mapped[KeyInt]
    mint: Mapped[str]
    symbol: Mapped[str]
    sol: Mapped[float]

    @classmethod
    def of(cls, at: datetime, position: int, order: BasketOrder, *, live: bool) -> BasketOrderRecord:
        return cls(at=at, live=live, position=position, mint=order.mint, symbol=order.symbol, sol=order.sol)

    def to_order(self) -> BasketOrder:
        return BasketOrder(mint=self.mint, symbol=self.symbol, sol=self.sol)


class WatchedLaunchRecord(Base):
    __tablename__ = "watched_launches"

    mint: Mapped[KeyText]
    symbol: Mapped[str]
    name: Mapped[str]
    created_at: Mapped[datetime]
    authorities_revoked: Mapped[bool]
    launch_price_usd: Mapped[float]

    @classmethod
    def of(cls, launch: WatchedLaunch) -> WatchedLaunchRecord:
        coin = launch.coin
        return cls(
            mint=coin.mint,
            symbol=coin.symbol,
            name=coin.name,
            created_at=coin.created_at,
            authorities_revoked=coin.authorities_revoked,
            launch_price_usd=launch.launch_price_usd,
        )

    def to_launch(self) -> WatchedLaunch:
        coin = LaunchedCoin(self.mint, self.symbol, self.name, self.created_at, self.authorities_revoked)
        return WatchedLaunch(coin, self.launch_price_usd)
