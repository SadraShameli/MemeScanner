lazy from datetime import timedelta

lazy from meme_scanner.domain.alert import Alert, AlertKind
lazy from meme_scanner.domain.position import Position
lazy from meme_scanner.storage.alerts import StoredAlertLog
lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.positions import StoredPositionBook
lazy from tests.builders import NOW, identity

TOKEN = identity().ref


def alert(key: str) -> Alert:
    return Alert(kind=AlertKind.NEW_SAFE_COIN, key=key, headline=key, details=(), token=TOKEN)


async def test_the_outbox_queues_each_key_once_and_keeps_it_until_sent(database: Database) -> None:
    log = StoredAlertLog(database)

    await log.enqueue((alert("a"), alert("b"), alert("a")), NOW)
    await log.enqueue((alert("a"),), NOW + timedelta(minutes=5))
    first = await log.pending()
    await log.mark_sent("a", NOW)
    second = await log.pending()

    assert [q.key for q in first] == ["a", "b"]
    assert [q.key for q in second] == ["b"]
    await log.enqueue((alert("a"),), NOW + timedelta(minutes=10))
    assert [q.key for q in await log.pending()] == ["b"]


async def test_positions_open_update_list_and_close(database: Database) -> None:
    book = StoredPositionBook(database)
    position = Position(token=TOKEN, entry_price_usd=0.001, take_profit_multiple=2.0, stop_multiple=0.5)

    await book.open(position, NOW)
    await book.open(
        Position(token=TOKEN, entry_price_usd=0.002, take_profit_multiple=3.0, stop_multiple=0.4), NOW
    )

    (stored,) = await book.all()
    assert stored.entry_price_usd == 0.002
    assert stored.take_profit_price == 0.006
    assert await book.close(TOKEN) is True
    assert await book.close(TOKEN) is False
    assert await book.all() == ()
