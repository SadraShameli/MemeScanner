lazy from abc import ABC, abstractmethod
lazy from datetime import datetime

lazy from meme_scanner.domain.alert import Alert, QueuedAlert
lazy from meme_scanner.domain.basket import BasketRound
lazy from meme_scanner.domain.candles import DailyCandle, PoolKey, PoolReach, StoredPool
lazy from meme_scanner.domain.dataset import CoinProfile, CurveProfile, Graduation, ResolvedEvent
lazy from meme_scanner.domain.market import TokenIdentity, TokenRef
lazy from meme_scanner.domain.observation import TokenObservation, TokenSnapshot
lazy from meme_scanner.domain.position import Position
lazy from meme_scanner.domain.trading import Holding, TradeFill, WatchedLaunch
lazy from meme_scanner.domain.wallets import EarlyBuy, EventRead, TracedCoin, WalletPosition, WalletWindow


class CandleRepository(ABC):
    @abstractmethod
    async def load(self, key: PoolKey) -> StoredPool: ...

    @abstractmethod
    async def save(self, key: PoolKey, candles: tuple[DailyCandle, ...], reach: PoolReach) -> None: ...

    @abstractmethod
    async def series(self, network: str, pool: str) -> dict[str, tuple[DailyCandle, ...]]: ...

    @abstractmethod
    async def reached(self, network: str, pool: str) -> frozenset[str]: ...

    @abstractmethod
    async def volumes(
        self, network: str, tokens: frozenset[str], first_day: int, last_day: int
    ) -> dict[str, float]: ...


class SnapshotRepository(ABC):
    @abstractmethod
    async def remembered(self, theme_key: str) -> tuple[TokenRef, ...]: ...

    @abstractmethod
    async def record(
        self,
        theme_key: str,
        captured_at: datetime,
        seen: tuple[TokenIdentity, ...],
        observations: tuple[TokenObservation, ...],
    ) -> int: ...

    @abstractmethod
    async def identity(self, ref: TokenRef) -> TokenIdentity | None: ...

    @abstractmethod
    async def timeline(self, token: TokenIdentity) -> tuple[TokenSnapshot, ...]: ...

    @abstractmethod
    async def previous_run(self, theme_key: str, before_run: int) -> int | None: ...

    @abstractmethod
    async def observations(self, run_id: int) -> tuple[TokenObservation, ...]: ...


class AlertLog(ABC):
    @abstractmethod
    async def enqueue(self, alerts: tuple[Alert, ...], queued_at: datetime) -> None: ...

    @abstractmethod
    async def pending(self) -> tuple[QueuedAlert, ...]: ...

    @abstractmethod
    async def mark_sent(self, key: str, sent_at: datetime) -> None: ...


class PositionBook(ABC):
    @abstractmethod
    async def open(self, position: Position, opened_at: datetime) -> None: ...

    @abstractmethod
    async def close(self, token: TokenRef) -> bool: ...

    @abstractmethod
    async def all(self) -> tuple[Position, ...]: ...


class DatasetRepository(ABC):
    @abstractmethod
    async def add_graduations(self, graduations: tuple[Graduation, ...]) -> None: ...

    @abstractmethod
    async def graduations(self) -> tuple[Graduation, ...]: ...

    @abstractmethod
    async def save_coin_profiles(self, profiles: tuple[CoinProfile, ...]) -> None: ...

    @abstractmethod
    async def coin_profiles(self) -> tuple[CoinProfile, ...]: ...

    @abstractmethod
    async def save_curve_profiles(self, profiles: tuple[CurveProfile, ...]) -> None: ...

    @abstractmethod
    async def curve_profiles(self) -> tuple[CurveProfile, ...]: ...

    @abstractmethod
    async def save_resolved_events(self, events: tuple[ResolvedEvent, ...]) -> None: ...

    @abstractmethod
    async def resolved_events(self) -> tuple[ResolvedEvent, ...]: ...


class WalletRepository(ABC):
    @abstractmethod
    async def save_trace(self, coin: TracedCoin, buys: tuple[EarlyBuy, ...]) -> None: ...

    @abstractmethod
    async def traced_coins(self) -> tuple[TracedCoin, ...]: ...

    @abstractmethod
    async def early_buys(self) -> tuple[EarlyBuy, ...]: ...

    @abstractmethod
    async def save_positions(self, positions: tuple[WalletPosition, ...]) -> None: ...

    @abstractmethod
    async def positions(self) -> tuple[WalletPosition, ...]: ...

    @abstractmethod
    async def save_window(self, window: WalletWindow) -> None: ...

    @abstractmethod
    async def windows(self) -> tuple[WalletWindow, ...]: ...

    @abstractmethod
    async def save_event_read(self, read: EventRead) -> None: ...

    @abstractmethod
    async def event_reads(self) -> tuple[EventRead, ...]: ...


class TradeBook(ABC):
    @abstractmethod
    async def holdings(self) -> tuple[Holding, ...]: ...

    @abstractmethod
    async def record(self, fill: TradeFill, holding: Holding | None) -> None: ...

    @abstractmethod
    async def track(self, holding: Holding) -> None: ...

    @abstractmethod
    async def fills(self) -> tuple[TradeFill, ...]: ...


class LaunchWatchBook(ABC):
    @abstractmethod
    async def watched(self, since: datetime) -> tuple[WatchedLaunch, ...]: ...

    @abstractmethod
    async def watch(self, launch: WatchedLaunch) -> None: ...


class BasketBook(ABC):
    @abstractmethod
    async def rounds(self) -> tuple[BasketRound, ...]: ...

    @abstractmethod
    async def save(self, basket_round: BasketRound) -> None: ...
