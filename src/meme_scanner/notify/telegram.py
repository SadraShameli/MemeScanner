lazy import logging
lazy from dataclasses import dataclass
lazy from enum import StrEnum
lazy from typing import override

lazy import httpx
lazy from pydantic import BaseModel, ConfigDict, Field, ValidationError

lazy from meme_scanner.notify.ports import Notifier, NotifierError

TELEGRAM_API = "https://api.telegram.org"
MESSAGE_LIMIT = 4096
REDACTED = "***"


class _Schema(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True)


class OutgoingMessage(_Schema):
    chat_id: str
    text: str
    disable_web_page_preview: bool = True


class TelegramReply(_Schema):
    ok: bool
    description: str | None = None


class TelegramChat(_Schema):
    chat_id: int = Field(alias="id")
    username: str | None = None
    title: str | None = None
    first_name: str | None = None

    @property
    def label(self) -> str:
        return self.title or self.username or self.first_name or str(self.chat_id)


class TelegramMessage(_Schema):
    chat: TelegramChat


class TelegramUpdate(_Schema):
    message: TelegramMessage | None = None


class TelegramUpdates(_Schema):
    ok: bool
    result: list[TelegramUpdate] = Field(default_factory=list)


class BotMethod(StrEnum):
    SEND_MESSAGE = "sendMessage"
    GET_UPDATES = "getUpdates"


@dataclass(frozen=True, slots=True)
class TelegramBot:
    bot_token: str

    def method_url(self, method: BotMethod) -> str:
        return f"{TELEGRAM_API}/bot{self.bot_token}/{method.value}"


@dataclass(frozen=True, slots=True)
class TelegramCredentials:
    bot: TelegramBot
    chat_id: str


class SecretRedactor(logging.Filter):
    def __init__(self, secrets: tuple[str, ...]) -> None:
        super().__init__()
        self._secrets = tuple(s for s in secrets if s)

    @override
    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        for secret in self._secrets:
            message = message.replace(secret, REDACTED)
        record.msg = message
        record.args = ()
        return True


class TelegramUnreachableError(NotifierError):
    def __init__(self, cause: httpx.TransportError) -> None:
        super().__init__(f"Telegram unreachable ({type(cause).__name__})")


class TelegramReplyError(NotifierError):
    def __init__(self, status: int) -> None:
        super().__init__(f"unexpected Telegram reply (HTTP {status})")


class TelegramRejectedError(NotifierError):
    def __init__(self, status: int, description: str | None) -> None:
        super().__init__(f"Telegram rejected the message (HTTP {status}): {description or 'no reason given'}")


class TelegramNotifier(Notifier):
    def __init__(self, client: httpx.AsyncClient, credentials: TelegramCredentials) -> None:
        self._client = client
        self._credentials = credentials

    @override
    async def send(self, text: str) -> None:
        body = OutgoingMessage(chat_id=self._credentials.chat_id, text=text[:MESSAGE_LIMIT])
        try:
            response = await self._client.post(
                self._credentials.bot.method_url(BotMethod.SEND_MESSAGE), json=body.model_dump()
            )
        except httpx.TransportError as error:
            raise TelegramUnreachableError(error) from error
        try:
            reply = TelegramReply.model_validate_json(response.content)
        except ValidationError as error:
            raise TelegramReplyError(response.status_code) from error
        if not reply.ok:
            raise TelegramRejectedError(response.status_code, reply.description)


class TelegramChats:
    def __init__(self, client: httpx.AsyncClient, bot: TelegramBot) -> None:
        self._client = client
        self._bot = bot

    async def recent(self) -> tuple[TelegramChat, ...]:
        try:
            response = await self._client.get(self._bot.method_url(BotMethod.GET_UPDATES))
        except httpx.TransportError as error:
            raise TelegramUnreachableError(error) from error
        try:
            updates = TelegramUpdates.model_validate_json(response.content)
        except ValidationError as error:
            raise TelegramReplyError(response.status_code) from error
        chats = {u.message.chat.chat_id: u.message.chat for u in updates.result if u.message is not None}
        return tuple(chats.values())
