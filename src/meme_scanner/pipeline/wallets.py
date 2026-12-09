lazy import asyncio
lazy import logging
lazy from collections import defaultdict
lazy from collections.abc import Callable, Mapping, Sequence
lazy from dataclasses import dataclass
lazy from datetime import datetime

lazy import numpy as np
lazy from scipy.stats import binom

lazy from meme_scanner.domain.candles import SECONDS_PER_DAY, DailyCandle
lazy from meme_scanner.domain.chain import Chain
lazy from meme_scanner.domain.dataset import Graduation
lazy from meme_scanner.domain.wallets import EarlyBuy, TracedCoin, WalletScore
lazy from meme_scanner.model.training import month_of
lazy from meme_scanner.settings import WalletSettings
lazy from meme_scanner.sources.http import HttpGatewayError
lazy from meme_scanner.sources.ports import EarlyBuyerSource
lazy from meme_scanner.storage.ports import CandleRepository, DatasetRepository, WalletRepository

logger = logging.getLogger(__name__)


STALE_DAYS = 2


@dataclass(frozen=True, slots=True)
class CoinMove:
    start: DailyCandle
    peak_multiple: float
    week_return: float | None

    @classmethod
    def of(
        cls, candles: Sequence[DailyCandle], graduation_day: int, settings: WalletSettings, today: int
    ) -> CoinMove | None:
        by_day = {c.day: c for c in candles}
        start = next(
            (
                by_day[d]
                for d in range(graduation_day, graduation_day + settings.start_search_days)
                if d in by_day and by_day[d].volume_usd >= settings.min_start_volume_usd
            ),
            None,
        )
        if start is None or start.close <= 0:
            return None
        later = [c.close for c in candles if start.day < c.day <= start.day + settings.winner_window_days]
        week = by_day.get(start.day + settings.follow_days)
        last = candles[-1]
        if week is not None:
            week_return: float | None = week.close / start.close - 1
        elif last.day < start.day + settings.follow_days and last.day < today - STALE_DAYS:
            week_return = last.close / start.close - 1
        else:
            week_return = None
        return cls(
            start=start, peak_multiple=max(later, default=start.close) / start.close, week_return=week_return
        )


@dataclass(frozen=True, slots=True)
class TraceSummary:
    coins: int
    winners: int
    buys: int
    wallets: int

    def lines(self) -> tuple[str, ...]:
        return (
            (
                f"Traced {self.coins} coins ({self.winners} winners), "
                f"{self.buys} early buys by {self.wallets} wallets"
            ),
        )


@dataclass(frozen=True, slots=True)
class WalletData:
    dataset: DatasetRepository
    candles: CandleRepository
    wallets: WalletRepository
    series: str


class WalletStudy:
    def __init__(
        self,
        reader: EarlyBuyerSource,
        data: WalletData,
        settings: WalletSettings,
        now: Callable[[], datetime],
    ) -> None:
        self._now = now
        self._reader = reader
        self._dataset = data.dataset
        self._candles = data.candles
        self._wallets = data.wallets
        self._series = data.series
        self._settings = settings

    def _today(self) -> int:
        return int(self._now().timestamp()) // SECONDS_PER_DAY

    async def backtest(self) -> BacktestResult:
        graduations = {g.mint: g for g in await self._dataset.graduations()}
        histories = await self._candles.series(Chain.SOLANA.gecko_network, self._series)
        coins = [c for c in await self._wallets.traced_coins() if c.mint in graduations]
        moves = {
            c.mint: m
            for c in coins
            if (
                m := CoinMove.of(
                    histories.get(c.mint, ()), graduations[c.mint].day, self._settings, self._today()
                )
            )
        }
        return WalletBacktest(self._settings).run(
            coins, await self._wallets.early_buys(), {m: g.day for m, g in graduations.items()}, moves
        )

    async def selection(self) -> tuple[tuple[Graduation, TracedCoin], ...]:
        histories = await self._candles.series(Chain.SOLANA.gecko_network, self._series)
        moves: list[tuple[Graduation, TracedCoin]] = []
        for graduation in await self._dataset.graduations():
            move = CoinMove.of(
                histories.get(graduation.mint, ()), graduation.day, self._settings, self._today()
            )
            if move is not None:
                winner = move.peak_multiple >= self._settings.winner_multiple
                coin = TracedCoin(mint=graduation.mint, winner=winner, peak_multiple=move.peak_multiple)
                moves.append((graduation, coin))
        if self._settings.trace_every_coin:
            return tuple(moves)
        by_month: dict[tuple[int, int], list[tuple[Graduation, TracedCoin]]] = defaultdict(list)
        for move in moves:
            by_month[month_of(move[0].day)].append(move)
        chosen: list[tuple[Graduation, TracedCoin]] = []
        for month in sorted(by_month):
            coins = sorted(by_month[month], key=lambda m: m[0].mint)
            winners = [m for m in coins if m[1].winner]
            others = [m for m in coins if not m[1].winner]
            rng = np.random.default_rng([self._settings.seed, *month])
            wanted = min(len(others), len(winners) * self._settings.comparisons_per_winner)
            picked = rng.choice(len(others), size=wanted, replace=False)
            chosen += winners + [others[int(i)] for i in sorted(picked)]
        return tuple(chosen)

    async def trace(self) -> TraceSummary:
        done = {c.mint for c in await self._wallets.traced_coins()}
        todo = [m for m in await self.selection() if m[1].mint not in done]
        size = self._settings.trace_batch
        for i in range(0, len(todo), size):
            await asyncio.gather(*(self._trace(graduation, coin) for graduation, coin in todo[i : i + size]))
            logger.info("traced %d of %d coins", min(i + size, len(todo)), len(todo))
        return await self.summary()

    async def summary(self) -> TraceSummary:
        coins, buys = await self._wallets.traced_coins(), await self._wallets.early_buys()
        return TraceSummary(
            coins=len(coins),
            winners=sum(c.winner for c in coins),
            buys=len(buys),
            wallets=len({b.wallet for b in buys}),
        )

    async def _trace(self, graduation: Graduation, coin: TracedCoin) -> None:
        try:
            buys = await self._reader.read(graduation)
        except HttpGatewayError as error:
            logger.warning("early buyers of %s not read this run: %s", coin.mint, error)
            return
        await self._wallets.save_trace(coin, buys or ())

    async def scores(self) -> tuple[WalletScore, ...]:
        coins = {c.mint: c for c in await self._wallets.traced_coins()}
        return WalletScorer(self._settings).score(tuple(coins.values()), await self._wallets.early_buys())


def discovery_cutoff(coins: Sequence[TracedCoin], days: Mapping[str, int], share: float) -> int:
    ordered = sorted(days[c.mint] for c in coins if c.mint in days)
    return ordered[int(len(ordered) * share)] if ordered else 0


class WalletScorer:
    def __init__(self, settings: WalletSettings) -> None:
        self._settings = settings

    def score(self, coins: Sequence[TracedCoin], buys: Sequence[EarlyBuy]) -> tuple[WalletScore, ...]:
        winners = {c.mint for c in coins if c.winner}
        bought = {b.mint for b in buys}
        traced = [c for c in coins if c.mint in bought]
        if not traced:
            return ()
        base = sum(c.winner for c in traced) / len(traced)
        by_wallet: dict[str, list[EarlyBuy]] = defaultdict(list)
        for buy in buys:
            if not buy.creator:
                by_wallet[buy.wallet].append(buy)
        found: list[WalletScore] = []
        for wallet, all_buys in by_wallet.items():
            if self.is_bot(all_buys, len(traced)):
                continue
            clean = [b for b in all_buys if not b.sniper]
            mints = {b.mint for b in clean}
            if len(mints) < self._settings.min_coins:
                continue
            hits = len(mints & winners)
            found.append(
                WalletScore(
                    wallet=wallet,
                    coins=len(mints),
                    winners=hits,
                    hit_rate=hits / len(mints),
                    lift=hits / len(mints) / base if base else 0.0,
                    chance_of_luck=float(binom.sf(hits - 1, len(mints), base)),
                    median_entry_slot=float(np.median([b.slot_offset for b in clean])),
                    median_sol=float(np.median([b.sol_spent for b in clean])),
                )
            )
        return tuple(sorted(found, key=lambda s: (s.chance_of_luck, -s.winners)))

    def is_bot(self, buys: Sequence[EarlyBuy], traced: int) -> bool:
        sniper_share = sum(b.sniper for b in buys) / len(buys)
        coverage = len({b.mint for b in buys}) / traced
        return (
            sniper_share >= self._settings.bot_sniper_share or coverage >= self._settings.indiscriminate_share
        )


@dataclass(frozen=True, slots=True)
class FollowedGroup:
    label: str
    coins: int
    winners: int
    winner_rate: float
    chance_of_luck: float
    median_week_return: float | None
    median_peak: float | None


@dataclass(frozen=True, slots=True)
class BacktestResult:
    cutoff_day: int
    picked_wallets: int
    test_coins: int
    groups: tuple[FollowedGroup, ...]


class WalletBacktest:
    def __init__(self, settings: WalletSettings) -> None:
        self._settings = settings

    def run(
        self,
        coins: Sequence[TracedCoin],
        buys: Sequence[EarlyBuy],
        days: Mapping[str, int],
        moves: Mapping[str, CoinMove],
    ) -> BacktestResult:
        ordered = sorted(coins, key=lambda c: days[c.mint])
        cutoff = discovery_cutoff(coins, days, self._settings.discovery_share)
        early = [c for c in ordered if days[c.mint] < cutoff]
        late = [c for c in ordered if days[c.mint] >= cutoff]
        early_mints = {c.mint for c in early}
        scores = WalletScorer(self._settings).score(early, [b for b in buys if b.mint in early_mints])
        picked = {s.wallet for s in scores if s.chance_of_luck <= self._settings.pick_luck}
        backers: dict[str, set[str]] = defaultdict(set)
        for buy in buys:
            if buy.wallet in picked and not buy.sniper and not buy.creator:
                backers[buy.mint].add(buy.wallet)
        base = sum(c.winner for c in late) / len(late) if late else 0.0
        groups = (
            self._group("Every later coin", late, base, moves),
            self._group(
                "Bought early by 1+ picked wallet", [c for c in late if backers[c.mint]], base, moves
            ),
            self._group(
                f"Bought early by {self._settings.cluster_wallets}+ picked wallets",
                [c for c in late if len(backers[c.mint]) >= self._settings.cluster_wallets],
                base,
                moves,
            ),
        )
        return BacktestResult(
            cutoff_day=cutoff, picked_wallets=len(picked), test_coins=len(late), groups=groups
        )

    @staticmethod
    def _group(
        label: str, coins: Sequence[TracedCoin], base: float, moves: Mapping[str, CoinMove]
    ) -> FollowedGroup:
        winners = sum(c.winner for c in coins)
        weeks = [r for c in coins if c.mint in moves and (r := moves[c.mint].week_return) is not None]
        peaks = [moves[c.mint].peak_multiple for c in coins if c.mint in moves]
        return FollowedGroup(
            label=label,
            coins=len(coins),
            winners=winners,
            winner_rate=winners / len(coins) if coins else 0.0,
            chance_of_luck=float(binom.sf(winners - 1, len(coins), base)) if coins else 1.0,
            median_week_return=float(np.median(weeks)) if weeks else None,
            median_peak=float(np.median(peaks)) if peaks else None,
        )
