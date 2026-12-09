lazy from collections.abc import Sequence
lazy from dataclasses import replace
lazy from datetime import UTC, date, datetime
lazy from typing import override

lazy from meme_scanner.domain.candles import SECONDS_PER_DAY
lazy from meme_scanner.domain.dataset import Graduation
lazy from meme_scanner.domain.wallets import (
    EarlyBuy,
    TracedCoin,
    WalletPosition,
    WalletWindow,
    WindowPosition,
)
lazy from meme_scanner.pipeline.profits import HistoryStudy, ProfitAnalysis, ProfitStudy
lazy from meme_scanner.pipeline.wallets import WalletData
lazy from meme_scanner.settings import WalletSettings
lazy from meme_scanner.sources.ports import PositionSource, WalletHistorySource
lazy from meme_scanner.storage.candles import CandleStore
lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.dataset import StoredDataset
lazy from meme_scanner.storage.wallets import StoredWallets

DAY = (date(2025, 6, 1) - date(1970, 1, 1)).days
SETTINGS = WalletSettings(
    profit_min_coins=4,
    positions_per_period=2,
    min_closed_per_period=2,
    indiscriminate_share=0.6,
    top_share=0.5,
)
PROGRAM = "TokenProgram"


def now() -> datetime:
    return datetime.fromtimestamp((DAY + 60) * SECONDS_PER_DAY, UTC)


def position(wallet: str, mint: str, spent: float, received: float) -> WalletPosition:
    return WalletPosition(
        wallet=wallet,
        mint=mint,
        opened_at=None,
        transactions=2,
        sol_spent=spent,
        sol_received=received,
        tokens_bought=100.0,
        tokens_sold=100.0,
        moved=0,
    )


def test_wallets_that_kept_profiting_rank_the_same_before_and_after() -> None:
    days = {f"m{i}": DAY + i for i in range(8)}
    winner = [position("Keeper", f"m{i}", 1.0, 3.0) for i in range(8)]
    loser = [position("Fader", f"m{i}", 1.0, 0.5) for i in range(8)]
    middle = [position("Middle", f"m{i}", 1.0, 1.1) for i in range(8)]

    result = ProfitAnalysis(SETTINGS).run(winner + loser + middle, days, cutoff=DAY + 4)

    every, best, worst = result.groups
    assert result.wallets == 3
    assert result.rank_correlation == 1.0
    assert (best.wallets, best.roi, best.profitable_wallets) == (1, 2.0, 1.0)
    assert (worst.wallets, worst.roi) == (1, -0.5)
    assert every.positions == 12
    assert result.leaders[0].wallet == "Keeper"


class Positions(PositionSource):
    def __init__(self) -> None:
        self.read_pairs: list[tuple[str, str]] = []

    @override
    async def token_programs(self, mints: Sequence[str]) -> dict[str, str]:
        return dict.fromkeys(mints, PROGRAM)

    @override
    async def read(self, wallet: str, mint: str, token_program: str) -> WalletPosition:
        self.read_pairs.append((wallet, mint))
        return position(wallet, mint, 1.0, 2.0)


async def test_active_wallets_get_a_sample_from_each_side_of_the_cutoff_once(database: Database) -> None:
    dataset, wallets = StoredDataset(database), StoredWallets(database)
    mints = [f"c{i}" for i in range(20)]
    await dataset.add_graduations(
        tuple(
            Graduation(m, datetime.fromtimestamp((DAY + i) * SECONDS_PER_DAY, UTC))
            for i, m in enumerate(mints)
        )
    )
    for i, mint in enumerate(mints):
        buys = [EarlyBuy(mint, f"Once{mint}", 10, 1.0, 0.5, sniper=False, creator=False)]
        if i % 2 == 0:
            buys.append(EarlyBuy(mint, "Active", 10, 1.0, 0.5, sniper=False, creator=False))
        await wallets.save_trace(TracedCoin(mint, winner=False, peak_multiple=1.0), tuple(buys))
    source = Positions()
    study = ProfitStudy(source, WalletData(dataset, CandleStore(database), wallets, "jupiter"), SETTINGS)

    first = await study.collect()
    await study.collect()

    assert first.wallets == 1
    assert first.sampled == 4
    assert len(source.read_pairs) == 4
    assert {w for w, _ in source.read_pairs} == {"Active"}


class Histories(WalletHistorySource):
    def __init__(self) -> None:
        self.read_wallets: list[str] = []
        self.starts: dict[str, datetime] = {}

    @override
    async def read(self, wallet: str, start: datetime, end: datetime) -> WalletWindow:
        self.read_wallets.append(wallet)
        self.starts[wallet] = start
        gain = 3.0 if wallet == "Keeper" else 0.5
        trade = WindowPosition(wallet, "Fresh", start, 2, 1.0, gain, 10.0, 10.0)
        return WalletWindow(wallet, start, end, transactions=2, capped=wallet == "Busy", positions=(trade,))


def opened(wallet: str, mint: str, day: int, received: float) -> WalletPosition:
    return replace(
        position(wallet, mint, 1.0, received), opened_at=datetime.fromtimestamp(day * SECONDS_PER_DAY, UTC)
    )


async def ranked_dataset(
    database: Database, returns: dict[str, float]
) -> tuple[StoredDataset, StoredWallets]:
    dataset, wallets = StoredDataset(database), StoredWallets(database)
    mints = [f"c{i}" for i in range(10)]
    await dataset.add_graduations(
        tuple(
            Graduation(m, datetime.fromtimestamp((DAY + i) * SECONDS_PER_DAY, UTC))
            for i, m in enumerate(mints)
        )
    )
    for mint in mints:
        await wallets.save_trace(TracedCoin(mint, winner=False, peak_multiple=1.0), ())
    held = [opened(w, m, DAY + i, r) for w, r in returns.items() for i, m in enumerate(mints[:3])]
    held += [
        opened(w, m, DAY + 6 + offset + i, 1.0)
        for offset, (w, _) in enumerate(returns.items())
        for i, m in enumerate(mints[6:9])
    ]
    await wallets.save_positions(tuple(held))
    return dataset, wallets


async def test_active_ranked_wallets_are_read_over_their_own_month_after_the_cutoff(
    database: Database,
) -> None:
    dataset, wallets = await ranked_dataset(database, {"Keeper": 3.0, "Busy": 1.5, "Fader": 0.5})
    histories = Histories()
    settings = WalletSettings(min_closed_per_period=2, history_group=1)
    history = HistoryStudy(
        histories, WalletData(dataset, CandleStore(database), wallets, "jupiter"), settings, now
    )

    await history.collect()
    await history.collect()
    result = await history.test()

    best, middle, worst = result.groups
    assert sorted(histories.read_wallets) == ["Busy", "Fader", "Keeper"]
    assert histories.starts["Keeper"] == datetime.fromtimestamp((DAY + 6) * SECONDS_PER_DAY, UTC)
    assert histories.starts["Fader"] == datetime.fromtimestamp((DAY + 8) * SECONDS_PER_DAY, UTC)
    assert (best.label, best.wallets, best.roi) == ("Best before the cutoff", 1, 2.0)
    assert (middle.wallets, middle.capped) == (0, 1)
    assert (worst.wallets, worst.roi, worst.graduated_share) == (1, -0.5, 0.0)


async def test_a_history_stored_for_another_window_is_read_again(database: Database) -> None:
    dataset, wallets = await ranked_dataset(database, {"Keeper": 3.0, "Fader": 0.5})
    stale = datetime.fromtimestamp(DAY * SECONDS_PER_DAY, UTC)
    await wallets.save_window(
        WalletWindow("Keeper", stale, stale, transactions=0, capped=False, positions=())
    )
    histories = Histories()
    settings = WalletSettings(min_closed_per_period=2, history_group=1)

    await HistoryStudy(
        histories, WalletData(dataset, CandleStore(database), wallets, "jupiter"), settings, now
    ).collect()

    assert sorted(histories.read_wallets) == ["Fader", "Keeper"]


async def test_a_window_never_starts_before_the_cutoff(database: Database) -> None:
    dataset, wallets = await ranked_dataset(database, {"Keeper": 3.0, "Fader": 0.5})
    await wallets.save_positions((opened("Keeper", "c9", DAY + 1, 1.0),))
    histories = Histories()
    settings = WalletSettings(min_closed_per_period=2, history_group=1)

    await HistoryStudy(
        histories, WalletData(dataset, CandleStore(database), wallets, "jupiter"), settings, now
    ).collect()

    assert histories.starts["Keeper"] == datetime.fromtimestamp((DAY + 6) * SECONDS_PER_DAY, UTC)
