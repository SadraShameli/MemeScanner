lazy import asyncio
lazy from datetime import timedelta
lazy from typing import override

lazy import pytest
lazy from pydantic import BaseModel
lazy from websockets.asyncio.server import Server, ServerConnection, serve

lazy from meme_scanner.settings import StreamSettings
lazy from meme_scanner.sources.ports import StreamSocket
lazy from meme_scanner.sources.stream import StreamDroppedError, StreamKeeper, StreamSession, WebsocketDialer
lazy from tests.builders import ScriptedDialer, ScriptedSocket, running

LOCALHOST = "127.0.0.1"
ANY_PORT = 0
GREETING = '{"hello":"world"}'
QUICK = StreamSettings(backoff_base=timedelta(0))
LOCAL = "ws://local.test"


class Probe(BaseModel):
    method: str


def local_url(server: Server) -> str:
    port = server.sockets[0].getsockname()[1]
    assert isinstance(port, int)
    return f"ws://{LOCALHOST}:{port}"


async def test_the_websocket_dialer_sends_models_reads_text_and_reports_a_closed_socket() -> None:
    received: list[str] = []

    async def answer(connection: ServerConnection) -> None:
        received.append(await connection.recv(decode=True))
        await connection.send(GREETING)
        await connection.close()

    async with (
        serve(answer, LOCALHOST, ANY_PORT) as server,
        WebsocketDialer(QUICK, "meme-scanner-test").dial(local_url(server)) as socket,
    ):
        await socket.send(Probe(method="ping"))
        greeting = await socket.receive()
        with pytest.raises(StreamDroppedError):
            await socket.receive()

    assert received == ['{"method":"ping"}']
    assert greeting == GREETING


async def test_a_refused_connection_is_reported_as_a_dropped_stream() -> None:
    async def ignore(connection: ServerConnection) -> None:
        await connection.close()

    async with serve(ignore, LOCALHOST, ANY_PORT) as server:
        closed = local_url(server)

    with pytest.raises(StreamDroppedError):
        async with WebsocketDialer(QUICK, "meme-scanner-test").dial(closed):
            pass


class CountingSession(StreamSession):
    def __init__(self, frames_wanted: int, silence: timedelta | None) -> None:
        self._silence = silence
        self._wanted = frames_wanted
        self.opened_sockets: list[StreamSocket] = []
        self.frames: list[str] = []
        self.closings = 0
        self.done = asyncio.Event()

    @property
    @override
    def url(self) -> str:
        return LOCAL

    @property
    @override
    def silence(self) -> timedelta | None:
        return self._silence

    @override
    async def opened(self, socket: StreamSocket) -> None:
        self.opened_sockets.append(socket)

    @override
    async def received(self, frame: str) -> None:
        self.frames.append(frame)
        if len(self.frames) >= self._wanted:
            self.done.set()

    @override
    def closed(self) -> None:
        self.closings += 1


async def test_the_keeper_reconnects_after_a_drop_and_after_a_silent_socket() -> None:
    dropped = ScriptedSocket(("one",), then_drop=True)
    silent = ScriptedSocket(("two",))
    lively = ScriptedSocket(("three",))
    session = CountingSession(frames_wanted=3, silence=timedelta(milliseconds=20))
    dialer = ScriptedDialer((dropped, silent, lively))

    async with running(StreamKeeper(dialer, QUICK).keep(session), session.done):
        pass

    assert session.frames == ["one", "two", "three"]
    assert session.opened_sockets == [dropped, silent, lively]
    assert session.closings == len(session.opened_sockets)
    assert dropped.closed
    assert silent.closed
    assert dialer.dialed == [LOCAL] * 3


async def test_the_keeper_keeps_dialing_while_the_server_refuses() -> None:
    session = CountingSession(frames_wanted=1, silence=None)
    dialer = ScriptedDialer((None, None, ScriptedSocket(("late",))))

    async with running(StreamKeeper(dialer, QUICK).keep(session), session.done):
        pass

    assert session.frames == ["late"]
    assert dialer.dialed == [LOCAL] * 3
    assert session.closings == 1
