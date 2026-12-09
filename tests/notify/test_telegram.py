lazy import json
lazy import logging

lazy import httpx
lazy import pytest

lazy from meme_scanner.notify.telegram import (
    BotMethod,
    SecretRedactor,
    TelegramBot,
    TelegramChats,
    TelegramCredentials,
    TelegramNotifier,
    TelegramRejectedError,
    TelegramUnreachableError,
)

BOT = TelegramBot("123:SECRETVALUE")
CREDENTIALS = TelegramCredentials(bot=BOT, chat_id="42")
SLOW_REPLY = "Telegram took too long"


async def test_alerts_are_sent_as_plain_text_without_a_parse_mode() -> None:
    bodies: list[dict[str, object]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"ok": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        await TelegramNotifier(client, CREDENTIALS).send("[DANGER] <b>[x](y)</b>")

    assert bodies == [{"chat_id": "42", "text": "[DANGER] <b>[x](y)</b>", "disable_web_page_preview": True}]


async def test_a_rejected_message_raises_with_telegrams_reason() -> None:
    transport = httpx.MockTransport(
        lambda _: httpx.Response(400, json={"ok": False, "description": "Bad Request: chat not found"})
    )
    async with httpx.AsyncClient(transport=transport) as client:
        with pytest.raises(TelegramRejectedError, match="chat not found"):
            await TelegramNotifier(client, CREDENTIALS).send("hi")


async def test_recent_chats_come_from_bot_updates() -> None:
    updates = {
        "ok": True,
        "result": [{"message": {"chat": {"id": 42, "first_name": "Sadra"}}}, {"edited": {}}],
    }
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json=updates))
    async with httpx.AsyncClient(transport=transport) as client:
        chats = await TelegramChats(client, BOT).recent()
    assert [(c.chat_id, c.label) for c in chats] == [(42, "Sadra")]


def test_the_bot_token_never_reaches_a_log_line() -> None:
    record = logging.LogRecord(
        "httpx", logging.INFO, __file__, 1, "POST %s", (BOT.method_url(BotMethod.SEND_MESSAGE),), None
    )
    SecretRedactor((BOT.bot_token,)).filter(record)
    assert BOT.bot_token not in record.getMessage()


async def test_an_unreachable_telegram_is_a_notifier_error_when_listing_chats() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout(SLOW_REPLY, request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(TelegramUnreachableError):
            await TelegramChats(client, BOT).recent()
