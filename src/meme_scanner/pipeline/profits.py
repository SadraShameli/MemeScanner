lazy import asyncio
lazy import logging
lazy import zlib
lazy from collections import defaultdict
lazy from collections.abc import Callable, Mapping, Sequence
lazy from dataclasses import dataclass
lazy from datetime import UTC, datetime, timedelta

lazy import numpy as np
lazy from scipy.stats import spearmanr

lazy from meme_scanner.domain.candles import SECONDS_PER_DAY
lazy from meme_scanner.domain.wallets import EarlyBuy, WalletPosition
lazy from meme_scanner.pipeline.wallets import WalletData, WalletScorer, discovery_cutoff
lazy from meme_scanner.sampling import pick
lazy from meme_scanner.settings import WalletSettings
lazy from meme_scanner.sources.http import HttpGatewayError
lazy from meme_scanner.sources.ports import PositionSource, WalletHistorySource

logger = logging.getLogger(__name__)
MIN_CORRELATION_WALLETS = 2


@dataclass(frozen=True, slots=True)
class ProfitCollection:
    wallets: int
    sampled: int
    stored: int
    closed: int

    def lines(self) -> tuple[str, ...]:
        return (
            (
                f"{self.wallets} wallets, {self.sampled} sampled positions, {self.stored} read, "
                f"{self.closed} fully closed"
            ),
        )


@dataclass(frozen=True, slots=True)
class PeriodProfit:
    positions: int
    spent: float
    received: float
    wins: int

    @classmethod
    def of(cls, positions: Sequence[WalletPosition]) -> PeriodProfit:
        return cls(
            positions=len(positions),
            spent=sum(p.sol_spent for p in positions),
            received=sum(p.sol_received for p in positions),
            wins=sum(p.profit > 0 for p in positions),
        )

    @property
    def roi(self) -> float:
        return self.received / self.spent - 1 if self.spent > 0 else 0.0

    @property
    def profit(self) -> float:
        return self.received - self.spent


@dataclass(frozen=True, slots=True)
class ProfitGroup:
    label: str
    wallets: int
    positions: int
    roi: float
    profit_sol: float
    win_share: float
    profitable_wallets: float


@dataclass(frozen=True, slots=True)
class WalletProfit:
    wallet: str
    positions: int
    roi: float
    profit_sol: float
    win_share: float


@dataclass(frozen=True, slots=True)
class ProfitTest:
    cutoff_day: int
    wallets: int
    rank_correlation: float
    correlation_p: float
    groups: tuple[ProfitGroup, ...]
    leaders: tuple[WalletProfit, ...]


class ProfitStudy:
    def __init__(self, source: PositionSource, data: WalletData, settings: WalletSettings) -> None:
        self._source = source
        self._data = data
        self._settings = settings

    async def _days(self) -> dict[str, int]:
        return {g.mint: g.day for g in await self._data.dataset.graduations()}

    async def sample(self) -> tuple[tuple[str, str], ...]:
        days = await self._days()
        coins = await self._data.wallets.traced_coins()
        buys = await self._data.wallets.early_buys()
        cutoff = discovery_cutoff(coins, days, self._settings.discovery_share)
        scorer = WalletScorer(self._settings)
        traced = len({b.mint for b in buys})
        wallet_buys: dict[str, list[EarlyBuy]] = defaultdict(list)
        for buy in buys:
            if not buy.creator:
                wallet_buys[buy.wallet].append(buy)
        pairs: list[tuple[str, str]] = []
        for wallet in sorted(wallet_buys):
            mints = sorted({b.mint for b in wallet_buys[wallet] if not b.sniper and b.mint in days})
            if len(mints) < self._settings.profit_min_coins or scorer.is_bot(wallet_buys[wallet], traced):
                continue
            rng = np.random.default_rng([self._settings.seed, zlib.crc32(wallet.encode())])
            before = [m for m in mints if days[m] < cutoff]
            after = [m for m in mints if days[m] >= cutoff]
            for period in (before, after):
                pairs += [(wallet, m) for m in pick(rng, period, self._settings.positions_per_period)]
        return tuple(pairs)

    async def collect(self) -> ProfitCollection:
        pairs = await self.sample()
        stored = {(p.wallet, p.mint) for p in await self._data.wallets.positions()}
        todo = [pair for pair in pairs if pair not in stored]
        programs = await self._source.token_programs(sorted({m for _, m in todo}))
        size = self._settings.position_batch
        for i in range(0, len(todo), size):
            found = await asyncio.gather(*(self._read(w, m, programs.get(m)) for w, m in todo[i : i + size]))
            await self._data.wallets.save_positions(tuple(p for p in found if p is not None))
            logger.info("read %d of %d positions", min(i + size, len(todo)), len(todo))
        positions = await self._data.wallets.positions()
        return ProfitCollection(
            wallets=len({w for w, _ in pairs}),
            sampled=len(pairs),
            stored=len(positions),
            closed=sum(p.is_closed(self._settings.sold_share) for p in positions),
        )

    async def _read(self, wallet: str, mint: str, program: str | None) -> WalletPosition | None:
        if program is None:
            return None
        try:
            return await self._source.read(wallet, mint, program)
        except HttpGatewayError as error:
            logger.warning("position of %s in %s not read this run: %s", wallet, mint, error)
            return None

    async def test(self) -> ProfitTest:
        days = await self._days()
        coins = await self._data.wallets.traced_coins()
        cutoff = discovery_cutoff(coins, days, self._settings.discovery_share)
        return ProfitAnalysis(self._settings).run(await self._data.wallets.positions(), days, cutoff)


class ProfitAnalysis:
    def __init__(self, settings: WalletSettings) -> None:
        self._settings = settings

    def ranked_active(
        self, positions: Sequence[WalletPosition], days: Mapping[str, int], cutoff: int
    ) -> list[str]:
        before, after = self._split(positions, days, cutoff)
        need = self._settings.min_closed_per_period
        active = [w for w in before if len(before[w]) >= need and len(after.get(w, ())) >= need]
        return sorted(active, key=lambda w: (PeriodProfit.of(before[w]).roi, w), reverse=True)

    def _split(
        self, positions: Sequence[WalletPosition], days: Mapping[str, int], cutoff: int
    ) -> tuple[dict[str, list[WalletPosition]], dict[str, list[WalletPosition]]]:
        before: dict[str, list[WalletPosition]] = defaultdict(list)
        after: dict[str, list[WalletPosition]] = defaultdict(list)
        for position in positions:
            if position.is_closed(self._settings.sold_share) and position.mint in days:
                (before if days[position.mint] < cutoff else after)[position.wallet].append(position)
        return before, after

    def run(self, positions: Sequence[WalletPosition], days: Mapping[str, int], cutoff: int) -> ProfitTest:
        closed = [p for p in positions if p.is_closed(self._settings.sold_share) and p.mint in days]
        before, after = self._split(positions, days, cutoff)
        need = self._settings.min_closed_per_period
        tested = sorted(w for w in before if len(before[w]) >= need and len(after.get(w, ())) >= need)
        earlier = {w: PeriodProfit.of(before[w]) for w in tested}
        later = {w: PeriodProfit.of(after[w]) for w in tested}
        ranked = sorted(tested, key=lambda w: earlier[w].roi, reverse=True)
        top = max(1, int(len(ranked) * self._settings.top_share)) if ranked else 0
        correlation = (
            spearmanr([earlier[w].roi for w in tested], [later[w].roi for w in tested])
            if len(tested) > MIN_CORRELATION_WALLETS
            else None
        )
        groups = (
            self._group("Every tested wallet", tested, after),
            self._group(f"Best {self._settings.top_share:.0%} before the cutoff", ranked[:top], after),
            self._group(
                f"Worst {self._settings.top_share:.0%} before the cutoff", ranked[-top:] if top else [], after
            ),
        )
        overall = defaultdict(list)
        for position in closed:
            overall[position.wallet].append(position)
        leaders = sorted(
            (
                WalletProfit(
                    wallet=w,
                    positions=len(ps),
                    roi=PeriodProfit.of(ps).roi,
                    profit_sol=PeriodProfit.of(ps).profit,
                    win_share=PeriodProfit.of(ps).wins / len(ps),
                )
                for w, ps in overall.items()
                if len(ps) >= 2 * need
            ),
            key=lambda leader: leader.profit_sol,
            reverse=True,
        )
        return ProfitTest(
            cutoff_day=cutoff,
            wallets=len(tested),
            rank_correlation=float(correlation.statistic) if correlation is not None else float("nan"),
            correlation_p=float(correlation.pvalue) if correlation is not None else float("nan"),
            groups=groups,
            leaders=tuple(leaders),
        )

    @staticmethod
    def _group(
        label: str, wallets: Sequence[str], after: Mapping[str, Sequence[WalletPosition]]
    ) -> ProfitGroup:
        positions = [p for w in wallets for p in after.get(w, ())]
        pooled = PeriodProfit.of(positions)
        profitable = sum(PeriodProfit.of(after.get(w, ())).profit > 0 for w in wallets)
        return ProfitGroup(
            label=label,
            wallets=len(wallets),
            positions=len(positions),
            roi=pooled.roi,
            profit_sol=pooled.profit,
            win_share=pooled.wins / len(positions) if positions else 0.0,
            profitable_wallets=profitable / len(wallets) if wallets else 0.0,
        )


@dataclass(frozen=True, slots=True)
class HistoryGroup:
    label: str
    wallets: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class HistoryResult:
    label: str
    wallets: int
    capped: int
    positions: int
    spent: float
    received: float
    profitable_wallets: float
    graduated_share: float

    @property
    def roi(self) -> float:
        return self.received / self.spent - 1 if self.spent > 0 else 0.0


@dataclass(frozen=True, slots=True)
class HistoryTest:
    days: int
    start: datetime
    end: datetime
    groups: tuple[HistoryResult, ...]


class HistoryStudy:
    def __init__(
        self,
        reader: WalletHistorySource,
        data: WalletData,
        settings: WalletSettings,
        now: Callable[[], datetime],
    ) -> None:
        self._reader = reader
        self._data = data
        self._settings = settings
        self._now = now

    async def _cutoff(self) -> tuple[dict[str, int], int]:
        days = {g.mint: g.day for g in await self._data.dataset.graduations()}
        coins = await self._data.wallets.traced_coins()
        return days, discovery_cutoff(coins, days, self._settings.discovery_share)

    async def plan(self) -> tuple[tuple[HistoryGroup, ...], dict[str, tuple[datetime, datetime]]]:
        days, cutoff = await self._cutoff()
        positions = await self._data.wallets.positions()
        ranked = ProfitAnalysis(self._settings).ranked_active(positions, days, cutoff)
        size = self._settings.history_group
        best, worst = ranked[:size], ranked[-size:] if len(ranked) > size else []
        middle = [w for w in ranked if w not in set(best) | set(worst)]
        rng = np.random.default_rng(self._settings.seed)
        groups = (
            HistoryGroup("Best before the cutoff", tuple(best)),
            HistoryGroup("Random from the middle", tuple(pick(rng, middle, size))),
            HistoryGroup("Worst before the cutoff", tuple(worst)),
        )
        firsts: dict[str, datetime] = {}
        cutoff_at = datetime.fromtimestamp(cutoff * SECONDS_PER_DAY, UTC)
        for position in positions:
            opened = position.opened_at
            if (
                opened is not None
                and opened >= cutoff_at
                and position.mint in days
                and days[position.mint] >= cutoff
            ):
                firsts[position.wallet] = min(firsts.get(position.wallet, opened), opened)
        span = timedelta(days=self._settings.history_days)
        windows = {
            w: (firsts[w], min(firsts[w] + span, self._now()))
            for g in groups
            for w in g.wallets
            if w in firsts
        }
        return groups, windows

    async def collect(self) -> int:
        groups, windows = await self.plan()
        stored = {w.wallet: (w.start, w.end) for w in await self._data.wallets.windows()}
        todo = [w for g in groups for w in g.wallets if w in windows and stored.get(w) != windows[w]]
        size = self._settings.history_batch
        for i in range(0, len(todo), size):
            await asyncio.gather(*(self._read(w, *windows[w]) for w in todo[i : i + size]))
            logger.info("read %d of %d wallet histories", min(i + size, len(todo)), len(todo))
        return len(todo)

    async def _read(self, wallet: str, start: datetime, end: datetime) -> None:
        try:
            window = await self._reader.read(wallet, start, end)
        except HttpGatewayError as error:
            logger.warning("history of %s not read this run: %s", wallet, error)
            return
        await self._data.wallets.save_window(window)

    async def test(self) -> HistoryTest:
        groups, planned = await self.plan()
        graduated = {g.mint for g in await self._data.dataset.graduations()}
        windows = {
            w.wallet: w
            for w in await self._data.wallets.windows()
            if planned.get(w.wallet) == (w.start, w.end)
        }
        results = []
        for group in groups:
            read = [windows[w] for w in group.wallets if w in windows]
            measured = [w for w in read if not w.capped]
            positions = [p for w in measured for p in w.positions]
            results.append(
                HistoryResult(
                    label=group.label,
                    wallets=len(measured),
                    capped=sum(w.capped for w in read),
                    positions=len(positions),
                    spent=sum(p.sol_spent for p in positions),
                    received=sum(p.sol_received for p in positions),
                    profitable_wallets=(
                        sum(sum(p.profit for p in w.positions) > 0 for w in measured) / len(measured)
                        if measured
                        else 0.0
                    ),
                    graduated_share=sum(p.mint in graduated for p in positions) / len(positions)
                    if positions
                    else 0.0,
                )
            )
        starts = [start for start, _ in planned.values()]
        ends = [end for _, end in planned.values()]
        now = self._now()
        return HistoryTest(
            days=self._settings.history_days,
            start=min(starts, default=now),
            end=max(ends, default=now),
            groups=tuple(results),
        )
