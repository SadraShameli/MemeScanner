lazy import asyncio
lazy import base64
lazy import struct
lazy from datetime import timedelta
lazy from typing import override

lazy import pytest
lazy from pydantic import JsonValue, TypeAdapter

lazy from meme_scanner.domain.trading import CurveTrade
lazy from meme_scanner.settings import StreamSettings
lazy from meme_scanner.sources.ports import TradeListener
lazy from meme_scanner.sources.solana_logs import TRADE_EVENT, LogsValue, SolanaCurveTrades
lazy from meme_scanner.sources.stream import StreamKeeper
lazy from tests.builders import ScriptedDialer, ScriptedSocket, fixture_bytes, json_object, live_sell, running

FRAMES = TypeAdapter(dict[str, str]).validate_json(fixture_bytes("solana_logs_frames.json"))
SETTINGS = StreamSettings(backoff_base=timedelta(0))
HASTY = StreamSettings(backoff_base=timedelta(0), trade_silence=timedelta(milliseconds=20))
TRADED = "v15P7daBHde5CkMJHdCN2i8ieK8gCNv4ABEPqADMiNT"
OTHER = "F2oZcRFVMMZaLLSETPdVqQ4gpLZh8gfN8Ubcnz1Dpump"
ACKED_SUBSCRIPTION = 91098867
FAILED_TRADE = FRAMES["trade"].replace('"err":null', '"err":{"InstructionError":[2,{"Custom":6003}]}')
FIRST_ACK = FRAMES["ack"].replace('"id":0', '"id":1')
SLOT = (
    '{"jsonrpc":"2.0","method":"slotNotification","params":{"result":'
    '{"slot":468963422,"parent":468963421,"root":468963420},"subscription":136}}'
)
HEARTBEAT = {"jsonrpc": "2.0", "id": 0, "method": "slotSubscribe"}


class RecordingTrades(TradeListener):
    def __init__(self, expected: int) -> None:
        self._expected = expected
        self.trades: list[CurveTrade] = []
        self.done = asyncio.Event()

    @override
    async def traded(self, trade: CurveTrade) -> None:
        self.trades.append(trade)
        if len(self.trades) >= self._expected:
            self.done.set()


def subscribe(request: int, mint: str) -> dict[str, JsonValue]:
    return {
        "jsonrpc": "2.0",
        "id": request,
        "method": "logsSubscribe",
        "params": [{"mentions": [mint]}, {"commitment": "confirmed"}],
    }


def unsubscribe(request: int, subscription: int) -> dict[str, JsonValue]:
    return {"jsonrpc": "2.0", "id": request, "method": "logsUnsubscribe", "params": [subscription]}


def sent(socket: ScriptedSocket) -> list[dict[str, JsonValue]]:
    return [json_object(message) for message in socket.sent]


def feed_over(dialer: ScriptedDialer, settings: StreamSettings = SETTINGS) -> SolanaCurveTrades:
    return SolanaCurveTrades(StreamKeeper(dialer, settings), settings)


async def test_a_followed_coins_live_trade_is_decoded_and_a_failed_one_is_ignored() -> None:
    socket = ScriptedSocket((FIRST_ACK, SLOT, FRAMES["failed"], FAILED_TRADE, FRAMES["trade"]))
    listener = RecordingTrades(expected=1)
    feed = feed_over(ScriptedDialer((socket,)))
    await feed.follow(frozenset({TRADED}))

    async with running(feed.run(listener), socket.drained):
        pass

    assert sent(socket) == [HEARTBEAT, subscribe(1, TRADED)]
    assert listener.trades == [live_sell(TRADED)]
    assert listener.trades[0].price_sol == pytest.approx(3.7258e-8, rel=1e-4)


async def test_following_new_coins_subscribes_them_and_dropping_one_unsubscribes_its_subscription() -> None:
    socket = ScriptedSocket((FIRST_ACK,))
    feed = feed_over(ScriptedDialer((socket,)))
    await feed.follow(frozenset({TRADED}))

    async with running(feed.run(RecordingTrades(expected=1)), socket.drained):
        await feed.follow(frozenset({OTHER}))

    assert sent(socket) == [
        HEARTBEAT,
        subscribe(1, TRADED),
        subscribe(2, OTHER),
        unsubscribe(3, ACKED_SUBSCRIPTION),
    ]


async def test_a_node_gone_quiet_is_replaced_and_every_followed_coin_subscribed_again() -> None:
    first = ScriptedSocket((FIRST_ACK, SLOT))
    second = ScriptedSocket()
    feed = feed_over(ScriptedDialer((first, second)), HASTY)
    await feed.follow(frozenset({TRADED, OTHER}))

    async with running(feed.run(RecordingTrades(expected=1)), second.drained):
        pass

    low, high = sorted((OTHER, TRADED))
    assert first.closed
    assert sent(first) == [HEARTBEAT, subscribe(1, low), subscribe(2, high)]
    assert sent(second) == [HEARTBEAT, subscribe(3, low), subscribe(4, high)]


PUMP_PROGRAM = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
IMPOSTOR = "Imp0st0r1111111111111111111111111111111111"
BUY_FLAG = 1


async def test_a_trade_event_logged_by_any_program_but_pump_fun_is_ignored() -> None:
    forged = FRAMES["trade"].replace(PUMP_PROGRAM, IMPOSTOR)
    socket = ScriptedSocket((FIRST_ACK, forged))
    listener = RecordingTrades(expected=1)
    feed = feed_over(ScriptedDialer((socket,)))
    await feed.follow(frozenset({TRADED}))

    async with running(feed.run(listener), socket.drained):
        pass

    assert listener.trades == []


def test_a_pump_fun_event_with_an_impossible_time_is_skipped() -> None:
    fields = struct.pack(
        "<32sQQ?32sqQQ", bytes(32), 1, 1, BUY_FLAG, bytes(32), 2**62, 30_000_000_000, 1_073_000_000_000_000
    )
    data = "Program data: " + base64.b64encode(TRADE_EVENT + fields).decode()
    logs = (f"Program {PUMP_PROGRAM} invoke [1]", data, f"Program {PUMP_PROGRAM} success")

    assert LogsValue(logs=logs).trades() == ()
