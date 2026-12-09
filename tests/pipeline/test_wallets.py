lazy from datetime import UTC, date, datetime
lazy from typing import override

lazy from meme_scanner.domain.candles import SECONDS_PER_DAY, DailyCandle, HistoryEnd, PoolKey, PoolReach
lazy from meme_scanner.domain.dataset import Graduation
lazy from meme_scanner.domain.wallets import EarlyBuy, TracedCoin
lazy from meme_scanner.pipeline.wallets import CoinMove, WalletBacktest, WalletData, WalletScorer, WalletStudy
lazy from meme_scanner.settings import WalletSettings
lazy from meme_scanner.sources.ports import EarlyBuyerSource
lazy from meme_scanner.storage.candles import CandleStore
lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.dataset import StoredDataset
lazy from meme_scanner.storage.wallets import StoredWallets

DAY = (date(2025, 3, 1) - date(1970, 1, 1)).days
SETTINGS = WalletSettings(
    min_start_volume_usd=1_000.0,
    min_coins=2,
    comparisons_per_winner=2,
    indiscriminate_share=0.9,
    trace_every_coin=False,
)
SERIES = "jupiter"


def history(start: int, closes: list[float]) -> tuple[DailyCandle, ...]:
    return tuple(DailyCandle(day=start + i, close=c, volume_usd=5_000.0) for i, c in enumerate(closes))


def buy(mint: str, wallet: str, *, offset: int = 10, creator: bool = False) -> EarlyBuy:
    return EarlyBuy(
        mint=mint,
        wallet=wallet,
        slot_offset=offset,
        tokens=1.0,
        sol_spent=0.5,
        sniper=offset < 2,
        creator=creator,
    )


TODAY = DAY + 60


def test_the_peak_and_the_week_are_measured_from_the_first_tradable_day() -> None:
    move = CoinMove.of(history(DAY, [1.0, 3.0, 6.0, 0.2]), DAY, SETTINGS, TODAY)

    assert move is not None
    assert move.peak_multiple == 6.0
    assert move.week_return == -0.8
    assert CoinMove.of((DailyCandle(DAY, 1.0, 10.0),), DAY, SETTINGS, TODAY) is None


def test_skill_beats_luck_and_snipers_creators_and_bots_are_left_out() -> None:
    coins = [TracedCoin(f"w{i}", winner=True, peak_multiple=6.0) for i in range(3)]
    coins += [TracedCoin(f"l{i}", winner=False, peak_multiple=1.0) for i in range(9)]
    buys = [buy(c.mint, "Lucky") for c in coins[:1] + coins[3:6]]
    buys += [buy(f"w{i}", "Skilled") for i in range(3)]
    buys += [buy(f"w{i}", "Sniper", offset=0) for i in range(3)] + [buy("l0", "Sniper")]
    buys += [buy(f"w{i}", "Creator", creator=True) for i in range(3)]

    scores = WalletScorer(SETTINGS).score(coins, buys)

    assert [s.wallet for s in scores] == ["Skilled", "Lucky"]
    assert scores[0].hit_rate == 1.0
    assert scores[0].lift == 2.0
    assert scores[0].chance_of_luck < scores[1].chance_of_luck


class Reader(EarlyBuyerSource):
    def __init__(self) -> None:
        self.read_mints: list[str] = []

    @override
    async def read(self, graduation: Graduation) -> tuple[EarlyBuy, ...] | None:
        self.read_mints.append(graduation.mint)
        return (buy(graduation.mint, "Wallet"),)


async def test_winners_and_a_same_month_sample_are_traced_once(database: Database) -> None:
    dataset, candles = StoredDataset(database), CandleStore(database)
    moves = {"Win": [1.0, 7.0], "A": [1.0, 1.1], "B": [1.0, 0.5], "C": [1.0, 0.9]}
    at = datetime.fromtimestamp(DAY * SECONDS_PER_DAY, UTC)
    await dataset.add_graduations(tuple(Graduation(m, at) for m in moves))
    for mint, closes in moves.items():
        await candles.save(
            PoolKey("solana", SERIES, mint), history(DAY, closes), PoolReach(DAY, HistoryEnd.NO_OLDER_DATA)
        )
    reader = Reader()
    study = WalletStudy(reader, WalletData(dataset, candles, StoredWallets(database), SERIES), SETTINGS, now)

    first = await study.trace()
    await study.trace()

    assert (first.coins, first.winners) == (3, 1)
    assert len(reader.read_mints) == 3
    assert "Win" in reader.read_mints


def now() -> datetime:
    return datetime.fromtimestamp(TODAY * SECONDS_PER_DAY, UTC)


def test_wallets_picked_on_earlier_coins_are_judged_only_on_later_coins() -> None:
    days = {f"e{i}": DAY + i for i in range(10)} | {f"x{i}": DAY + 20 + i for i in range(10)}
    winners = {"e0", "e1", "e2", "x0", "x1"}
    coins = [TracedCoin(m, winner=m in winners, peak_multiple=6.0 if m in winners else 1.0) for m in days]
    buys = [buy(m, "Skilled") for m in ("e0", "e1", "e2", "x0", "x1")]
    buys += [buy(m, "Tourist") for m in ("e3", "e4", "x2")]
    moves = {
        m: CoinMove(DailyCandle(d, 1.0, 1.0), 6.0 if m in winners else 1.0, 0.5 if m in winners else -0.5)
        for m, d in days.items()
    }
    settings = WalletSettings(min_coins=2, pick_luck=0.25, indiscriminate_share=0.9, discovery_share=0.5)

    result = WalletBacktest(settings).run(coins, buys, days, moves)

    assert result.picked_wallets == 1
    every, followed, _ = result.groups
    assert (every.coins, every.winners) == (10, 2)
    assert (followed.coins, followed.winners, followed.median_week_return) == (2, 2, 0.5)
