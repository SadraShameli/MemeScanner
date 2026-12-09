lazy from dataclasses import replace
lazy from datetime import UTC, datetime, timedelta
lazy from typing import override

lazy from meme_scanner.domain.candles import SECONDS_PER_DAY, DailyCandle, HistoryEnd, PoolKey, PoolReach
lazy from meme_scanner.domain.catalyst import Catalyst, CatalystKind
lazy from meme_scanner.domain.wallets import EventPosition, EventRead
lazy from meme_scanner.pipeline.event_wallets import EventWalletData, EventWalletScorer, EventWalletStudy
lazy from meme_scanner.settings import WalletSettings
lazy from meme_scanner.sources.ports import EventTradeSource
lazy from meme_scanner.storage.candles import CandleStore
lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.snapshots import SnapshotArchive
lazy from meme_scanner.storage.wallets import StoredWallets
lazy from meme_scanner.theme_file import load_theme, locate_theme
lazy from tests.builders import identity

SETTINGS = WalletSettings()
DAY = 20_000
MOMENT = datetime.fromtimestamp(DAY * SECONDS_PER_DAY, UTC)
EVENTS = ("first", "second", "third", "fourth")


LATER = MOMENT + timedelta(hours=1)


def held(event: str, wallet: str, spent: float, received: float, mint: str = "Coin") -> EventPosition:
    return EventPosition(event, mint, wallet, LATER, 2, spent, received, 100.0, 100.0)


def read(event: str, positions: tuple[EventPosition, ...], mint: str = "Coin") -> EventRead:
    launcher = EventPosition(event, mint, "Launcher", MOMENT, 1, 1.0, 50.0, 100.0, 100.0)
    return EventRead(
        event, mint, MOMENT, LATER, 10, capped=False, last_price=0.0, positions=(launcher, *positions)
    )


def test_unsold_tokens_count_at_the_last_price_and_older_tokens_sold_do_not_count() -> None:
    kept = EventPosition("e", "Coin", "W", MOMENT, 1, 1.0, 0.0, 100.0, 0.0)
    oversold = EventPosition("e", "Coin", "W", MOMENT, 2, 1.0, 4.0, 50.0, 100.0)

    assert kept.profit(0.03) == 2.0
    assert oversold.profit(0.03) == 1.0


def test_launch_snipers_are_left_out_and_unsold_tokens_count_only_on_paper() -> None:
    holder = EventPosition("first", "Coin", "Holder", LATER, 1, 1.0, 0.0, 100.0, 0.0)
    trader = held("first", "Trader", 1.0, 1.5)
    reads = [replace(read("first", (holder, trader)), last_price=0.05)]
    reads += [read(e, (held(e, "Holder", 1.0, 2.0), held(e, "Trader", 1.0, 2.0))) for e in EVENTS[1:]]

    leaders = {s.wallet: s for s in EventWalletScorer(SETTINGS).leaders(reads, EVENTS)}

    assert "Launcher" not in leaders
    assert (leaders["Holder"].won, leaders["Holder"].profit, leaders["Holder"].paper) == (3, 2.0, 7.0)
    assert (leaders["Trader"].won, leaders["Trader"].profit) == (4, 3.5)


def test_wallets_that_won_earlier_events_are_judged_only_on_later_ones() -> None:
    reads = (
        read("first", (held("first", "Steady", 1.0, 2.0), held("first", "Loser", 1.0, 0.5))),
        read("second", (held("second", "Steady", 1.0, 3.0), held("second", "Loser", 1.0, 0.2))),
        read("third", (held("third", "Steady", 1.0, 1.5), held("third", "Fresh", 1.0, 0.1))),
        read("fourth", (held("fourth", "Loser", 1.0, 2.0), held("fourth", "Tiny", 0.01, 5.0))),
    )

    result = EventWalletScorer(SETTINGS).test(reads, EVENTS)

    every, won_one, won_two, never = result.groups
    assert (result.earlier, result.later) == (("first", "second"), ("third", "fourth"))
    assert (every.wallets, every.wallet_events, every.profit) == (3, 3, 0.6)
    assert (won_two.wallets, won_two.roi, won_two.won_share) == (1, 0.5, 1.0)
    assert won_one.wallets == 1
    assert (never.wallets, never.roi) == (1, 1.0)


def test_leaders_need_several_events_and_rank_the_least_likely_luck_first() -> None:
    reads = [
        read(e, (held(e, "Steady", 1.0, 2.0), held(e, "Coin", 1.0, 0.5 if i else 2.0)))
        for i, e in enumerate(EVENTS)
    ]
    reads.append(read("first", (held("first", "Once", 1.0, 9.0, "Other"),), "Other"))

    leaders = EventWalletScorer(SETTINGS).leaders(reads, EVENTS)

    assert [s.wallet for s in leaders] == ["Steady", "Coin"]
    assert (leaders[0].events, leaders[0].won, leaders[0].profit, leaders[0].last_event) == (
        4,
        4,
        4.0,
        "fourth",
    )


class Trades(EventTradeSource):
    def __init__(self) -> None:
        self.asked: list[tuple[str, str, datetime, datetime]] = []

    @override
    async def read(self, event: str, mint: str, start: datetime, end: datetime) -> EventRead:
        self.asked.append((event, mint, start, end))
        return replace(read(event, (held(event, "W", 1.0, 2.0, mint),), mint), start=start, end=end)


async def test_coins_with_enough_volume_are_read_around_each_past_event_once(database: Database) -> None:
    busy, quiet = identity("BUSY"), identity("QUIET")
    await SnapshotArchive(database).record("gta6", MOMENT, (busy, quiet), ())
    candles = CandleStore(database)
    reach = PoolReach(oldest_day=DAY - 10, end=HistoryEnd.REACHED_START)
    for token, volume in ((busy, 30_000.0), (quiet, 1_000.0)):
        key = PoolKey(network=token.chain.gecko_network, pool="Pool", token=token.address)
        await candles.save(key, tuple(DailyCandle(d, 1.0, volume) for d in range(DAY - 10, DAY + 3)), reach)
    past = Catalyst("trailer", "Trailer", MOMENT, CatalystKind.SURPRISE_HYPE)
    future = Catalyst("later", "Later", MOMENT + timedelta(days=30), CatalystKind.SCHEDULED_HYPE)
    theme = replace(load_theme(locate_theme("gta6")), catalysts=(past, future), release=None)
    trades = Trades()
    study = EventWalletStudy(
        trades,
        theme,
        EventWalletData(SnapshotArchive(database), candles, StoredWallets(database)),
        SETTINGS,
        lambda: MOMENT + timedelta(days=5),
    )

    first = await study.collect()
    await study.collect()

    assert (first.targets, first.read) == (1, 1)
    assert trades.asked == [("trailer", busy.address, MOMENT - timedelta(days=3), MOMENT + timedelta(days=1))]
    assert [p.wallet for r in await StoredWallets(database).event_reads() for p in r.positions] == [
        "Launcher",
        "W",
    ]
