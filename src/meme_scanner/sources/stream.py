lazy import asyncio
lazy import logging
lazy import time
lazy from abc import ABC, abstractmethod
lazy from collections.abc import AsyncGenerator
lazy from contextlib import asynccontextmanager
lazy from datetime import timedelta
lazy from typing import override

lazy from pydantic import BaseModel
lazy from websockets.asyncio.client import ClientConnection, connect
lazy from websockets.exceptions import ConnectionClosed, WebSocketException

lazy from meme_scanner.settings import StreamSettings
lazy from meme_scanner.sources.ports import StreamDialer, StreamSocket

logger = logging.getLogger(__name__)


class StreamInterruptedError(Exception):
    pass


class StreamDroppedError(StreamInterruptedError):
    def __init__(self, url: str, reason: str) -> None:
        super().__init__(f"{url} dropped: {reason}")


class StreamSilentError(StreamInterruptedError):
    def __init__(self, url: str, silence: timedelta) -> None:
        super().__init__(f"{url} sent nothing for {silence.total_seconds():.0f}s")


class WebsocketSocket(StreamSocket):
    def __init__(self, connection: ClientConnection, url: str) -> None:
        self._connection = connection
        self._url = url

    @override
    async def send(self, message: BaseModel) -> None:
        try:
            await self._connection.send(message.model_dump_json(by_alias=True))
        except ConnectionClosed as error:
            raise StreamDroppedError(self._url, str(error)) from error

    @override
    async def receive(self) -> str:
        try:
            return await self._connection.recv(decode=True)
        except ConnectionClosed as error:
            raise StreamDroppedError(self._url, str(error)) from error


class WebsocketDialer(StreamDialer):
    def __init__(self, settings: StreamSettings, user_agent: str) -> None:
        self._settings = settings
        self._user_agent = user_agent

    @override
    @asynccontextmanager
    async def dial(self, url: str) -> AsyncGenerator[StreamSocket]:
        settings = self._settings
        try:
            connection = await connect(
                url,
                user_agent_header=self._user_agent,
                open_timeout=settings.open_timeout.total_seconds(),
                ping_interval=settings.ping_interval.total_seconds(),
                ping_timeout=settings.ping_timeout.total_seconds(),
                close_timeout=settings.close_timeout.total_seconds(),
            )
        except (OSError, WebSocketException) as error:
            raise StreamDroppedError(url, str(error)) from error
        try:
            yield WebsocketSocket(connection, url)
        finally:
            await connection.close()


class StreamSession(ABC):
    @property
    @abstractmethod
    def url(self) -> str: ...

    @property
    @abstractmethod
    def silence(self) -> timedelta | None: ...

    @abstractmethod
    async def opened(self, socket: StreamSocket) -> None: ...

    @abstractmethod
    async def received(self, frame: str) -> None: ...

    @abstractmethod
    def closed(self) -> None: ...


class StreamKeeper:
    def __init__(self, dialer: StreamDialer, settings: StreamSettings) -> None:
        self._dialer = dialer
        self._settings = settings

    async def keep(self, session: StreamSession) -> None:
        failures = 0
        while True:
            opened_at: float | None = None
            try:
                async with self._dialer.dial(session.url) as socket:
                    try:
                        await session.opened(socket)
                        opened_at = time.monotonic()
                        logger.info("connected to %s", session.url)
                        while True:
                            await session.received(await self._next(socket, session))
                    finally:
                        session.closed()
            except StreamInterruptedError as error:
                stable = self._settings.stable_after.total_seconds()
                if opened_at is not None and time.monotonic() - opened_at >= stable:
                    failures = 0
                wait = self._settings.backoff(failures)
                failures += 1
                logger.info("%s; reconnecting in %.0fs", error, wait.total_seconds())
                await asyncio.sleep(wait.total_seconds())

    @staticmethod
    async def _next(socket: StreamSocket, session: StreamSession) -> str:
        silence = session.silence
        if silence is None:
            return await socket.receive()
        try:
            async with asyncio.timeout(silence.total_seconds()):
                return await socket.receive()
        except TimeoutError as error:
            raise StreamSilentError(session.url, silence) from error
