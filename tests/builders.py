lazy import asyncio
lazy from collections import deque
lazy from collections.abc import AsyncGenerator, Coroutine, Mapping, Sequence
lazy from contextlib import asynccontextmanager, suppress
lazy from dataclasses import dataclass, field, replace
lazy from datetime import UTC, datetime, timedelta
lazy from pathlib import Path
lazy from typing import TypedDict, Unpack, override

lazy from pydantic import BaseModel, JsonValue, TypeAdapter

lazy from meme_scanner.domain.activity import TokenActivity
lazy from meme_scanner.domain.candles import CandleHistory, DailyCandle, StudySubject
lazy from meme_scanner.domain.catalyst import Catalyst
lazy from meme_scanner.domain.chain import Chain
lazy from meme_scanner.domain.market import (
    PairSide,
    PairSnapshot,
    TokenIdentity,
    TokenMarket,
    TokenRef,
    TradeCount,
    TradeWindow,
)
lazy from meme_scanner.domain.promotion import TokenPromotion
lazy from meme_scanner.domain.risk import ReportedRisk, RiskCheck, TokenRisk
lazy from meme_scanner.domain.trading import Currency, CurveTrade, Quote, TokenPrice, TradeSide
lazy from meme_scanner.notify.ports import Notifier
lazy from meme_scanner.screening.screener import ScreenedToken
lazy from meme_scanner.sources.http import HttpGatewayError
lazy from meme_scanner.sources.ports import (
    ActivityOracle,
    PromotionOracle,
    StreamDialer,
    StreamSocket,
    SwapVenue,
)
lazy from meme_scanner.sources.stream import StreamDroppedError
lazy from meme_scanner.theme_file import load_theme, locate_theme

NOW = datetime(2026, 11, 11, 12, 0, tzinfo=UTC)
FIXTURES = Path(__file__).parent / "fixtures"
GTA_THEME = load_theme(locate_theme("gta6"))


def catalyst(key: str) -> Catalyst:
    return next(c for c in GTA_THEME.timeline() if c.key == key)


def fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def identity(symbol: str = "GTA6", name: str = "GTA VI", chain: Chain = Chain.SOLANA) -> TokenIdentity:
    return TokenIdentity(chain=chain, address=f"{symbol}Mint", symbol=symbol, name=name)


DEFAULT_TRADES_6H = TradeCount(buys=600, sells=400)


@dataclass(frozen=True, slots=True)
class PairSpec:
    token: TokenIdentity = field(default_factory=identity)
    liquidity: float = 150_000.0
    market_cap: float | None = 1_500_000.0
    fdv: float | None = None
    volume_24h: float = 400_000.0
    trades_6h: TradeCount = DEFAULT_TRADES_6H
    age: timedelta = timedelta(days=30)
    links: tuple[str, ...] = ()
    change_24h_pct: float = 12.0
    volume_6h_share: float = 0.25


def pair(spec: PairSpec | None = None) -> PairSnapshot:
    chosen = spec or PairSpec()
    return PairSnapshot(
        token=chosen.token,
        side=PairSide.BASE,
        pair_address="PairAddress",
        price_usd=0.0015,
        liquidity_usd=chosen.liquidity,
        market_cap_usd=chosen.market_cap,
        fdv_usd=chosen.fdv,
        volume_usd={
            TradeWindow.H24: chosen.volume_24h,
            TradeWindow.H6: chosen.volume_24h * chosen.volume_6h_share,
        },
        trades={TradeWindow.H6: chosen.trades_6h},
        price_change_pct={TradeWindow.H6: 5.0, TradeWindow.H24: chosen.change_24h_pct},
        created_at=NOW - chosen.age,
        links=chosen.links,
    )


def market(snapshot: PairSnapshot | None = None) -> TokenMarket:
    chosen = snapshot or pair()
    return TokenMarket(token=chosen.token, pairs=(chosen,))


SAFE_RISK = TokenRisk(
    mint_authority_active=False,
    freeze_authority_active=False,
    rugged=False,
    metadata_mutable=False,
    reported=(),
    top_holders_pct=12.0,
    insider_network_share=0.02,
    holder_count=8_000,
)


class RiskChanges(TypedDict, total=False):
    mint_authority_active: bool
    freeze_authority_active: bool
    rugged: bool
    metadata_mutable: bool
    reported: tuple[ReportedRisk, ...]
    top_holders_pct: float | None
    insider_network_share: float
    holder_count: int | None


def risk(**changes: Unpack[RiskChanges]) -> TokenRisk:
    return replace(SAFE_RISK, **changes)


def history(closes_by_day: dict[int, float], volume: float = 50_000.0) -> CandleHistory:
    return CandleHistory(
        subject=StudySubject(token=identity(), pools=("PairAddress",)),
        candles=tuple(
            DailyCandle(day=day, close=close, volume_usd=volume)
            for day, close in sorted(closes_by_day.items())
        ),
        truncated=False,
    )


def screened(subject: TokenMarket | None = None, subject_risk: TokenRisk | None = SAFE_RISK) -> ScreenedToken:
    check = RiskCheck.NOT_SUPPORTED if subject_risk is None else RiskCheck.FOUND
    return ScreenedToken(
        market=subject or market(),
        risk=subject_risk,
        risk_check=check,
        activity=None,
        promotion=None,
        findings=(),
    )


HEALTHY_ACTIVITY = TokenActivity(
    organic_score=80.0,
    bot_holders_pct=1.0,
    bundled_holding_pct=0.1,
    dev_holding_pct=0.0,
    dev_launches=1,
    launchpad=None,
)


class ScriptedPromotions(PromotionOracle):
    def __init__(self, known: Mapping[TokenRef, TokenPromotion] | None = None) -> None:
        self._known = dict(known or {})

    @override
    async def lookup(self, tokens: Sequence[TokenIdentity]) -> dict[TokenRef, TokenPromotion]:
        return {t.ref: self._known[t.ref] for t in tokens if t.ref in self._known}


class ScriptedActivity(ActivityOracle):
    def __init__(self, known: Mapping[TokenRef, TokenActivity] | None = None) -> None:
        self._known = dict(known or {})
        self.asked: list[TokenRef] = []

    @override
    def supports(self, chain: Chain) -> bool:
        return chain is Chain.SOLANA

    @override
    async def lookup(self, tokens: Sequence[TokenIdentity]) -> dict[TokenRef, TokenActivity]:
        self.asked.extend(t.ref for t in tokens)
        return {t.ref: self._known[t.ref] for t in tokens if t.ref in self._known}


SOL_USD = 100.0
COIN_DECIMALS = 6
DEFAULT_COIN_USD = 0.01


class NoRouteError(HttpGatewayError):
    pass


class TradeMarket(SwapVenue):
    def __init__(self) -> None:
        self.usd: dict[str, float] = {}
        self.impact = 0.001
        self.depth_usd: dict[str, float] = {}
        self.dead: set[str] = set()
        self.no_bids: set[str] = set()
        self.quotes: list[tuple[str, str]] = []
        self.slippage_caps: list[int] = []

    def price(self, mint: str) -> float:
        if mint == Currency.SOL:
            return SOL_USD
        if mint == Currency.USDC:
            return 1.0
        return self.usd.get(mint, DEFAULT_COIN_USD)

    @staticmethod
    def decimals(mint: str) -> int:
        if mint in set(Currency):
            return Currency(mint).decimals
        return COIN_DECIMALS

    @override
    async def quote(self, input_mint: str, output_mint: str, amount: int, *, slippage_bps: int) -> Quote:
        if input_mint in self.dead:
            raise NoRouteError(input_mint)
        self.quotes.append((input_mint, output_mint))
        self.slippage_caps.append(slippage_bps)
        value = amount / 10 ** self.decimals(input_mint) * self.price(input_mint)
        depth = self.depth_usd.get(input_mint)
        if depth is not None:
            value *= depth / (depth + value)
        out = (
            0
            if input_mint in self.no_bids
            else int(value / self.price(output_mint) * 10 ** self.decimals(output_mint))
        )
        return Quote(input_mint, output_mint, amount, out, self.impact, b"{}")

    @override
    async def transaction(self, quote: Quote, owner: str) -> bytes:
        return b""

    @override
    async def prices(self, mints: Sequence[str]) -> dict[str, TokenPrice]:
        return {m: TokenPrice(self.price(m), self.decimals(m)) for m in mints if m not in self.dead}


class Inbox(Notifier):
    def __init__(self) -> None:
        self.messages: list[str] = []

    @override
    async def send(self, text: str) -> None:
        self.messages.append(text)


TEST_TIMEOUT = 5.0
SCRIPT_ENDED = "the scripted socket has no more frames"
NO_SOCKET_LEFT = "no scripted socket left to connect to"
_JSON_OBJECT = TypeAdapter(dict[str, JsonValue])


def json_object(text: str) -> dict[str, JsonValue]:
    return _JSON_OBJECT.validate_json(text)


async def forever() -> None:
    await asyncio.get_running_loop().create_future()


class ScriptedSocket(StreamSocket):
    def __init__(self, frames: Sequence[str] = (), *, then_drop: bool = False) -> None:
        self._frames = deque(frames)
        self._then_drop = then_drop
        self.sent: list[str] = []
        self.drained = asyncio.Event()
        self.closed = False

    @override
    async def send(self, message: BaseModel) -> None:
        self.sent.append(message.model_dump_json(by_alias=True))

    @override
    async def receive(self) -> str:
        if self._frames:
            return self._frames.popleft()
        self.drained.set()
        if self._then_drop:
            raise StreamDroppedError(SCRIPT_ENDED, SCRIPT_ENDED)
        return await asyncio.Future[str]()


class ScriptedDialer(StreamDialer):
    def __init__(self, sockets: Sequence[ScriptedSocket | None] = ()) -> None:
        self._sockets = deque(sockets)
        self.dialed: list[str] = []

    @override
    @asynccontextmanager
    async def dial(self, url: str) -> AsyncGenerator[StreamSocket]:
        self.dialed.append(url)
        socket = self._sockets.popleft() if self._sockets else None
        if socket is None:
            raise StreamDroppedError(url, NO_SOCKET_LEFT)
        try:
            yield socket
        finally:
            socket.closed = True


async def _all_set(events: Sequence[asyncio.Event]) -> None:
    await asyncio.gather(*(event.wait() for event in events))


async def settled(task: asyncio.Task[None], *events: asyncio.Event) -> None:
    waiter = asyncio.create_task(_all_set(events))
    done, _ = await asyncio.wait({task, waiter}, timeout=TEST_TIMEOUT, return_when=asyncio.FIRST_COMPLETED)
    waiter.cancel()
    if task in done:
        task.result()
    if waiter not in done:
        raise TimeoutError


@asynccontextmanager
async def running(work: Coroutine[object, object, None], ready: asyncio.Event) -> AsyncGenerator[None]:
    task = asyncio.create_task(work)
    try:
        await settled(task, ready)
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


LIVE_SELL_AT = datetime.fromtimestamp(1_794_579_972, UTC)


def live_sell(mint: str) -> CurveTrade:
    return CurveTrade(mint, LIVE_SELL_AT, TradeSide.SELL, 1_011_457_127, 34_631_630_334, 929_497_101_182_043)
