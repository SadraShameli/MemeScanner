lazy import base64
lazy import binascii
lazy import itertools
lazy import logging
lazy import struct
lazy from datetime import UTC, datetime, timedelta
lazy from enum import StrEnum
lazy from typing import Literal, override

lazy from pydantic import BaseModel, ConfigDict, JsonValue, TypeAdapter, ValidationError
lazy from solders.pubkey import Pubkey

lazy from meme_scanner.domain.trading import CurveTrade, TradeSide
lazy from meme_scanner.settings import StreamHost, StreamSettings
lazy from meme_scanner.sources.helius import RPC_VERSION, RpcMethod
lazy from meme_scanner.sources.ports import CurveTradeFeed, StreamSocket, TradeListener
lazy from meme_scanner.sources.stream import StreamDroppedError, StreamKeeper, StreamSession

logger = logging.getLogger(__name__)

PROGRAM_DATA = "Program data: "
WORD_SEPARATOR = " "
PUMP_PROGRAM = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
TRADE_EVENT = bytes.fromhex("bddb7fd34ee661ee")
TRADE_FIELDS = struct.Struct("<32sQQ?32sqQQ")
HEARTBEAT_REQUEST = 0


class Commitment(StrEnum):
    CONFIRMED = "confirmed"


class LogWord(StrEnum):
    PROGRAM = "Program"
    INVOKE = "invoke"
    SUCCESS = "success"
    FAILED = "failed:"


class _Schema(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True)


class LogsMentions(_Schema):
    mentions: tuple[str]


class LogsOptions(_Schema):
    commitment: Commitment


class LogsSubscribe(_Schema):
    jsonrpc: str = RPC_VERSION
    id: int
    method: RpcMethod = RpcMethod.LOGS_SUBSCRIBE
    params: tuple[LogsMentions, LogsOptions]


class LogsUnsubscribe(_Schema):
    jsonrpc: str = RPC_VERSION
    id: int
    method: RpcMethod = RpcMethod.LOGS_UNSUBSCRIBE
    params: tuple[int]


class SlotSubscribe(_Schema):
    jsonrpc: str = RPC_VERSION
    id: int = HEARTBEAT_REQUEST
    method: RpcMethod = RpcMethod.SLOT_SUBSCRIBE


class LogsValue(_Schema):
    err: JsonValue = None
    logs: tuple[str, ...] = ()

    def trades(self) -> tuple[CurveTrade, ...]:
        if self.err is not None:
            return ()
        running: list[str] = []
        found: list[CurveTrade] = []
        for line in self.logs:
            if line.startswith(PROGRAM_DATA):
                if running and running[-1] == PUMP_PROGRAM and (trade := self._trade_in(line)) is not None:
                    found.append(trade)
                continue
            match line.split(WORD_SEPARATOR):
                case [LogWord.PROGRAM, program, LogWord.INVOKE, _]:
                    running.append(program)
                case [LogWord.PROGRAM, _, LogWord.SUCCESS] | [LogWord.PROGRAM, _, LogWord.FAILED, *_]:
                    if running:
                        running.pop()
        return tuple(found)

    @staticmethod
    def _trade_in(line: str) -> CurveTrade | None:
        encoded = line.removeprefix(PROGRAM_DATA).split(WORD_SEPARATOR, 1)[0]
        try:
            data = base64.b64decode(encoded, validate=True)
        except binascii.Error:
            return None
        if not data.startswith(TRADE_EVENT) or len(data) < len(TRADE_EVENT) + TRADE_FIELDS.size:
            return None
        mint, lamports, _, buy, _, timestamp, virtual_sol, virtual_tokens = TRADE_FIELDS.unpack_from(
            data, len(TRADE_EVENT)
        )
        if not virtual_tokens:
            return None
        try:
            at = datetime.fromtimestamp(int(timestamp), UTC)
        except (OverflowError, OSError, ValueError) as error:
            logger.warning("pump.fun trade event with an impossible time %s skipped: %s", timestamp, error)
            return None
        return CurveTrade(
            mint=str(Pubkey.from_bytes(bytes(mint))),
            at=at,
            side=TradeSide.BUY if buy else TradeSide.SELL,
            lamports=int(lamports),
            virtual_sol=int(virtual_sol),
            virtual_tokens=int(virtual_tokens),
        )


class LogsResult(_Schema):
    value: LogsValue


class LogsParams(_Schema):
    result: LogsResult


class LogsNotification(_Schema):
    method: Literal[RpcMethod.LOGS_NOTIFICATION]
    params: LogsParams


class SlotNotification(_Schema):
    method: Literal[RpcMethod.SLOT_NOTIFICATION]


class RpcAnswer(_Schema):
    id: int
    result: int | bool


class RpcProblem(_Schema):
    message: str


class RpcRefusal(_Schema):
    id: int | None = None
    error: RpcProblem


_FRAME = TypeAdapter(SlotNotification | LogsNotification | RpcAnswer | RpcRefusal)


class CurveSubscriptions:
    def __init__(self) -> None:
        self._wanted: frozenset[str] = frozenset()
        self._socket: StreamSocket | None = None
        self._requests = itertools.count(HEARTBEAT_REQUEST + 1)
        self._pending: dict[int, str] = {}
        self._active: dict[str, int] = {}

    async def attach(self, socket: StreamSocket) -> None:
        self._socket = socket
        await socket.send(SlotSubscribe())
        await self._sync()

    def detach(self) -> None:
        self._socket = None
        self._pending.clear()
        self._active.clear()

    async def follow(self, mints: frozenset[str]) -> None:
        self._wanted = mints
        try:
            await self._sync()
        except StreamDroppedError as error:
            logger.info("%s; followed coins are subscribed again once it reconnects", error)

    async def answered(self, answer: RpcAnswer) -> None:
        mint = self._pending.pop(answer.id, None)
        if mint is None:
            return
        self._active[mint] = answer.result
        if mint not in self._wanted:
            await self._sync()

    def refused(self, refusal: RpcRefusal) -> None:
        mint = None if refusal.id is None else self._pending.pop(refusal.id, None)
        logger.warning("the Solana node refused %s: %s", mint or "a request", refusal.error.message)

    async def _sync(self) -> None:
        socket = self._socket
        if socket is None:
            return
        asked = set(self._pending.values())
        for mint in sorted(self._wanted - self._active.keys() - asked):
            request = next(self._requests)
            self._pending[request] = mint
            options = LogsOptions(commitment=Commitment.CONFIRMED)
            await socket.send(LogsSubscribe(id=request, params=(LogsMentions(mentions=(mint,)), options)))
        for mint in sorted(self._active.keys() - self._wanted):
            subscription = self._active.pop(mint)
            await socket.send(LogsUnsubscribe(id=next(self._requests), params=(subscription,)))


class _TradeSession(StreamSession):
    def __init__(
        self, subscriptions: CurveSubscriptions, listener: TradeListener, settings: StreamSettings
    ) -> None:
        self._subscriptions = subscriptions
        self._listener = listener
        self._settings = settings

    @property
    @override
    def url(self) -> str:
        return StreamHost.SOLANA_PUBLIC.url

    @property
    @override
    def silence(self) -> timedelta | None:
        return self._settings.trade_silence

    @override
    async def opened(self, socket: StreamSocket) -> None:
        await self._subscriptions.attach(socket)

    @override
    async def received(self, frame: str) -> None:
        try:
            parsed = _FRAME.validate_json(frame)
        except ValidationError as error:
            logger.warning("unreadable Solana node frame skipped: %s", error)
            return
        match parsed:
            case SlotNotification():
                return
            case LogsNotification(params=params):
                for trade in params.result.value.trades():
                    await self._listener.traded(trade)
            case RpcAnswer():
                await self._subscriptions.answered(parsed)
            case RpcRefusal():
                self._subscriptions.refused(parsed)

    @override
    def closed(self) -> None:
        self._subscriptions.detach()


class SolanaCurveTrades(CurveTradeFeed):
    def __init__(self, keeper: StreamKeeper, settings: StreamSettings) -> None:
        self._keeper = keeper
        self._settings = settings
        self._subscriptions = CurveSubscriptions()

    @override
    async def run(self, listener: TradeListener) -> None:
        await self._keeper.keep(_TradeSession(self._subscriptions, listener, self._settings))

    @override
    async def follow(self, mints: frozenset[str]) -> None:
        await self._subscriptions.follow(mints)
