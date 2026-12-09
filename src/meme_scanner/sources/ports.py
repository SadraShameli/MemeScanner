lazy from abc import ABC, abstractmethod
lazy from collections.abc import Mapping, Sequence
lazy from contextlib import AbstractAsyncContextManager
lazy from dataclasses import dataclass
lazy from datetime import datetime, timedelta
lazy from types import MappingProxyType

lazy from pydantic import BaseModel, TypeAdapter

lazy from meme_scanner.domain.activity import TokenActivity
lazy from meme_scanner.domain.basket import BarSize, PriceBar
lazy from meme_scanner.domain.candles import CandleHistory, PoolFetch, StudySubject
lazy from meme_scanner.domain.chain import Chain
lazy from meme_scanner.domain.dataset import CoinProfile, CurveProfile, Graduation, ResolvedEvent
lazy from meme_scanner.domain.market import PairSnapshot, TokenIdentity, TokenRef
lazy from meme_scanner.domain.promotion import TokenPromotion
lazy from meme_scanner.domain.risk import TokenRisk
lazy from meme_scanner.domain.trading import (
    CurveLaunch,
    CurveTrade,
    LaunchedCoin,
    Quote,
    Settlement,
    TokenPrice,
)
lazy from meme_scanner.domain.upcoming import UpcomingEvent
lazy from meme_scanner.domain.wallets import EarlyBuy, EventRead, WalletBuy, WalletPosition, WalletWindow
lazy from meme_scanner.settings import ApiHost

NO_HEADERS: Mapping[str, str] = MappingProxyType({})


class JsonFetcher(ABC):
    @abstractmethod
    async def get[T](
        self,
        host: ApiHost,
        path: str,
        params: Mapping[str, str],
        ttl: timedelta,
        schema: TypeAdapter[T],
        *,
        headers: Mapping[str, str] = NO_HEADERS,
    ) -> T: ...

    @abstractmethod
    async def post[T](
        self, host: ApiHost, path: str, payload: BaseModel, ttl: timedelta, schema: TypeAdapter[T]
    ) -> T: ...


@dataclass(frozen=True, slots=True)
class FinderResult:
    refs: tuple[TokenRef, ...]
    failed_requests: int


class TokenFinder(ABC):
    @abstractmethod
    async def find(self, queries: Sequence[str]) -> FinderResult: ...


class PairDirectory(ABC):
    @abstractmethod
    async def search(self, query: str) -> tuple[PairSnapshot, ...]: ...

    @abstractmethod
    async def pairs_for_tokens(self, chain: Chain, addresses: Sequence[str]) -> tuple[PairSnapshot, ...]: ...


class RiskOracle(ABC):
    @abstractmethod
    async def assess(self, token: TokenIdentity) -> TokenRisk: ...


class PromotionOracle(ABC):
    @abstractmethod
    async def lookup(self, tokens: Sequence[TokenIdentity]) -> dict[TokenRef, TokenPromotion]: ...


class ActivityOracle(ABC):
    @abstractmethod
    def supports(self, chain: Chain) -> bool: ...

    @abstractmethod
    async def lookup(self, tokens: Sequence[TokenIdentity]) -> dict[TokenRef, TokenActivity]: ...


class PoolCandleSource(ABC):
    @abstractmethod
    async def fetch(self, subject: StudySubject, pool: str, stop_day: int) -> PoolFetch: ...


class TokenCandleSource(ABC):
    @property
    @abstractmethod
    def series(self) -> str: ...

    @abstractmethod
    def supports(self, chain: Chain) -> bool: ...

    @abstractmethod
    async def fetch(self, subject: StudySubject, stop_day: int) -> PoolFetch: ...


class EventCalendar(ABC):
    @abstractmethod
    async def upcoming(self, now: datetime, until: datetime) -> tuple[UpcomingEvent, ...]: ...


class CandleArchive(ABC):
    @abstractmethod
    async def daily_history(self, subject: StudySubject, since_day: int) -> CandleHistory: ...


class GraduationSource(ABC):
    @abstractmethod
    async def sample(self, day: int) -> tuple[Graduation, ...]: ...


class ProfileSource(ABC):
    @abstractmethod
    async def lookup(self, mints: Sequence[str]) -> tuple[CoinProfile, ...]: ...


class CurveSource(ABC):
    @abstractmethod
    async def profile(self, graduation: Graduation) -> CurveProfile | None: ...


class ResolvedEventSource(ABC):
    @abstractmethod
    async def resolved(self) -> tuple[ResolvedEvent, ...]: ...


class EarlyBuyerSource(ABC):
    @abstractmethod
    async def read(self, graduation: Graduation) -> tuple[EarlyBuy, ...] | None: ...


class PositionSource(ABC):
    @abstractmethod
    async def token_programs(self, mints: Sequence[str]) -> dict[str, str]: ...

    @abstractmethod
    async def read(self, wallet: str, mint: str, token_program: str) -> WalletPosition: ...


class WalletHistorySource(ABC):
    @abstractmethod
    async def read(self, wallet: str, start: datetime, end: datetime) -> WalletWindow: ...


class EventTradeSource(ABC):
    @abstractmethod
    async def read(self, event: str, mint: str, start: datetime, end: datetime) -> EventRead: ...


class WalletActivitySource(ABC):
    @abstractmethod
    async def buys(self, wallet: str, since: datetime, until: datetime) -> tuple[WalletBuy, ...]: ...


class SwapVenue(ABC):
    @abstractmethod
    async def quote(self, input_mint: str, output_mint: str, amount: int, *, slippage_bps: int) -> Quote: ...

    @abstractmethod
    async def transaction(self, quote: Quote, owner: str) -> bytes: ...

    @abstractmethod
    async def prices(self, mints: Sequence[str]) -> dict[str, TokenPrice]: ...


class TradeWallet(ABC):
    @property
    @abstractmethod
    def address(self) -> str: ...

    @property
    @abstractmethod
    def live(self) -> bool: ...

    @abstractmethod
    async def settle(self, quote: Quote) -> Settlement: ...

    @abstractmethod
    async def available(self, mint: str, recorded: int) -> int: ...

    @abstractmethod
    async def lamports(self) -> int | None: ...

    @abstractmethod
    async def token_balance(self, mint: str) -> int | None: ...


class LaunchSource(ABC):
    @abstractmethod
    async def search(self, queries: Sequence[str]) -> tuple[LaunchedCoin, ...]: ...

    @abstractmethod
    async def launch_price(self, coin: LaunchedCoin) -> float | None: ...


class DailyChangeSource(ABC):
    @abstractmethod
    async def changes(self, mints: Sequence[str]) -> dict[str, float]: ...


class PriceBarSource(ABC):
    @abstractmethod
    async def bars(self, mint: str, size: BarSize, count: int) -> tuple[PriceBar, ...]: ...


class SpotPriceSource(ABC):
    @abstractmethod
    async def prices(self, mints: Sequence[str]) -> dict[str, float]: ...


class StreamSocket(ABC):
    @abstractmethod
    async def send(self, message: BaseModel) -> None: ...

    @abstractmethod
    async def receive(self) -> str: ...


class StreamDialer(ABC):
    @abstractmethod
    def dial(self, url: str) -> AbstractAsyncContextManager[StreamSocket]: ...


class LaunchListener(ABC):
    @abstractmethod
    async def launched(self, launch: CurveLaunch) -> None: ...


class TradeListener(ABC):
    @abstractmethod
    async def traded(self, trade: CurveTrade) -> None: ...


class LaunchFeed(ABC):
    @abstractmethod
    async def run(self, listener: LaunchListener) -> None: ...


class CurveTradeFeed(ABC):
    @abstractmethod
    async def run(self, listener: TradeListener) -> None: ...

    @abstractmethod
    async def follow(self, mints: frozenset[str]) -> None: ...
