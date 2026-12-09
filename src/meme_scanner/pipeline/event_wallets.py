lazy import asyncio
lazy import logging
lazy from collections import defaultdict
lazy from collections.abc import Callable, Sequence
lazy from dataclasses import dataclass, field
lazy from datetime import datetime, timedelta

lazy from scipy.stats import binom

lazy from meme_scanner.domain.candles import SECONDS_PER_DAY
lazy from meme_scanner.domain.catalyst import Catalyst
lazy from meme_scanner.domain.chain import Chain
lazy from meme_scanner.domain.theme import Theme
lazy from meme_scanner.domain.wallets import EventRead
lazy from meme_scanner.settings import WalletSettings
lazy from meme_scanner.sources.http import HttpGatewayError
lazy from meme_scanner.sources.ports import EventTradeSource
lazy from meme_scanner.storage.ports import CandleRepository, SnapshotRepository, WalletRepository

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class EventTarget:
    catalyst: Catalyst
    mint: str
    start: datetime
    end: datetime


@dataclass(frozen=True, slots=True)
class EventWalletData:
    members: SnapshotRepository
    candles: CandleRepository
    wallets: WalletRepository


@dataclass(frozen=True, slots=True)
class EventCollection:
    targets: int
    read: int
    capped: int

    def lines(self) -> tuple[str, ...]:
        return (
            (
                f"{self.targets} coin windows around past events, {self.read} read this run, "
                f"{self.capped} too busy to read"
            ),
        )


@dataclass(slots=True)
class WalletEvent:
    spent: float = 0.0
    profit: float = 0.0
    paper: float = 0.0
    coins: set[str] = field(default_factory=set)
    first_trade_at: datetime | None = None

    @property
    def won(self) -> bool:
        return self.profit > 0


@dataclass(frozen=True, slots=True)
class EventWalletScore:
    wallet: str
    events: int
    won: int
    spent: float
    profit: float
    paper: float
    chance_of_luck: float
    last_event: str

    @property
    def roi(self) -> float:
        return self.profit / self.spent if self.spent else 0.0

    def summary(self, theme_title: str) -> str:
        return (
            f"won {self.won} of {self.events} past {theme_title} events, "
            f"{self.profit:+.1f} SOL on {self.spent:.1f} SOL in"
        )


@dataclass(frozen=True, slots=True)
class EventGroup:
    label: str
    wallets: int
    wallet_events: int
    spent: float
    profit: float
    paper: float
    won_share: float

    @property
    def roi(self) -> float:
        return self.profit / self.spent if self.spent else 0.0


@dataclass(frozen=True, slots=True)
class EventWalletTest:
    earlier: tuple[str, ...]
    later: tuple[str, ...]
    groups: tuple[EventGroup, ...]


@dataclass(frozen=True, slots=True)
class EarlierRecord:
    label: str
    min_traded: int
    min_won: int
    max_won: int | None = None

    def keeps(self, traded: int, won: int) -> bool:
        return (
            traded >= self.min_traded
            and won >= self.min_won
            and (self.max_won is None or won <= self.max_won)
        )


EARLIER_RECORDS = (
    EarlierRecord("Every wallet in the later events", 0, 0),
    EarlierRecord("Won 1+ earlier event", 1, 1),
    EarlierRecord("Won 2+ earlier events", 2, 2),
    EarlierRecord("Traded earlier, never won", 1, 0, 0),
)


class EventLedger:
    def __init__(self, reads: Sequence[EventRead], settings: WalletSettings) -> None:
        self.by_wallet: dict[str, dict[str, WalletEvent]] = defaultdict(dict)
        sniping = timedelta(seconds=settings.event_sniper_seconds)
        for read in reads:
            if read.capped or not read.positions:
                continue
            opened = min(p.first_trade_at for p in read.positions) + sniping
            for position in read.positions:
                if (
                    position.sol_spent < settings.event_min_spent_sol
                    or position.trades > settings.event_bot_trades
                    or position.first_trade_at < opened
                ):
                    continue
                held = self.by_wallet[position.wallet].setdefault(read.event, WalletEvent())
                held.spent += position.sol_spent
                held.profit += position.taken_profit
                held.paper += position.profit(read.last_price)
                held.coins.add(read.mint)
                if held.first_trade_at is None or position.first_trade_at < held.first_trade_at:
                    held.first_trade_at = position.first_trade_at

    def base_rate(self) -> float:
        outcomes = [e.won for events in self.by_wallet.values() for e in events.values()]
        return sum(outcomes) / len(outcomes) if outcomes else 0.0


class EventWalletScorer:
    def __init__(self, settings: WalletSettings) -> None:
        self._settings = settings

    def leaders(self, reads: Sequence[EventRead], order: Sequence[str]) -> tuple[EventWalletScore, ...]:
        ledger = EventLedger(reads, self._settings)
        base = ledger.base_rate()
        rank = {key: i for i, key in enumerate(order)}
        found: list[EventWalletScore] = []
        for wallet, events in ledger.by_wallet.items():
            if len(events) < self._settings.event_min_events:
                continue
            won = sum(e.won for e in events.values())
            found.append(
                EventWalletScore(
                    wallet=wallet,
                    events=len(events),
                    won=won,
                    spent=sum(e.spent for e in events.values()),
                    profit=sum(e.profit for e in events.values()),
                    paper=sum(e.paper for e in events.values()),
                    chance_of_luck=float(binom.sf(won - 1, len(events), base)) if won else 1.0,
                    last_event=max(events, key=lambda k: rank.get(k, -1)),
                )
            )
        return tuple(sorted(found, key=lambda s: (s.chance_of_luck, -s.profit)))

    def test(self, reads: Sequence[EventRead], order: Sequence[str]) -> EventWalletTest:
        present = [key for key in order if any(r.event == key for r in reads)]
        split = max(len(present) - self._settings.event_test_events, 0)
        earlier, later = present[:split], present[split:]
        ledger = EventLedger(reads, self._settings)
        records = {
            wallet: (
                sum(1 for k in earlier if k in events),
                sum(1 for k in earlier if k in events and events[k].won),
                [events[k] for k in later if k in events],
            )
            for wallet, events in ledger.by_wallet.items()
        }
        return EventWalletTest(
            earlier=tuple(earlier),
            later=tuple(later),
            groups=tuple(
                self._group(
                    rule.label,
                    [(w, r[2]) for w, r in records.items() if r[2] and rule.keeps(r[0], r[1])],
                )
                for rule in EARLIER_RECORDS
            ),
        )

    @staticmethod
    def _group(label: str, chosen: Sequence[tuple[str, Sequence[WalletEvent]]]) -> EventGroup:
        events = [e for _, later in chosen for e in later]
        return EventGroup(
            label=label,
            wallets=len(chosen),
            wallet_events=len(events),
            spent=sum(e.spent for e in events),
            profit=sum(e.profit for e in events),
            paper=sum(e.paper for e in events),
            won_share=sum(e.won for e in events) / len(events) if events else 0.0,
        )


class EventWalletStudy:
    def __init__(
        self,
        source: EventTradeSource,
        theme: Theme,
        data: EventWalletData,
        settings: WalletSettings,
        now: Callable[[], datetime],
    ) -> None:
        self._source = source
        self._theme = theme
        self._data = data
        self._settings = settings
        self._now = now

    def _catalysts(self) -> tuple[Catalyst, ...]:
        now = self._now()
        return tuple(c for c in self._theme.timeline() if not c.is_analog and c.instant <= now)

    def order(self) -> tuple[str, ...]:
        return tuple(c.key for c in self._catalysts())

    async def plan(self) -> tuple[EventTarget, ...]:
        members = frozenset(
            r.address for r in await self._data.members.remembered(self._theme.key) if r.chain is Chain.SOLANA
        )
        before = timedelta(days=self._settings.event_days_before)
        after = timedelta(days=self._settings.event_days_after)
        targets: list[EventTarget] = []
        for catalyst in self._catalysts():
            start, end = catalyst.instant - before, min(catalyst.instant + after, self._now())
            volumes = await self._data.candles.volumes(
                Chain.SOLANA.gecko_network,
                members,
                int(start.timestamp()) // SECONDS_PER_DAY,
                int(end.timestamp()) // SECONDS_PER_DAY,
            )
            targets += [
                EventTarget(catalyst, mint, start, end)
                for mint, volume in sorted(volumes.items())
                if volume >= self._settings.event_min_volume_usd
            ]
        return tuple(targets)

    async def collect(self) -> EventCollection:
        targets = await self.plan()
        stored = {(r.event, r.mint): (r.start, r.end) for r in await self._data.wallets.event_reads()}
        todo = [t for t in targets if stored.get((t.catalyst.key, t.mint)) != (t.start, t.end)]
        size = self._settings.event_batch
        for i in range(0, len(todo), size):
            await asyncio.gather(*(self._read(t) for t in todo[i : i + size]))
            logger.info("read %d of %d event coin windows", min(i + size, len(todo)), len(todo))
        reads = await self._data.wallets.event_reads()
        return EventCollection(targets=len(targets), read=len(todo), capped=sum(r.capped for r in reads))

    async def _read(self, target: EventTarget) -> None:
        try:
            read = await self._source.read(target.catalyst.key, target.mint, target.start, target.end)
        except HttpGatewayError as error:
            logger.warning(
                "trades of %s around %s not read this run: %s", target.mint, target.catalyst.key, error
            )
            return
        await self._data.wallets.save_event_read(read)

    async def leaders(self) -> tuple[EventWalletScore, ...]:
        return EventWalletScorer(self._settings).leaders(await self._data.wallets.event_reads(), self.order())

    async def test(self) -> EventWalletTest:
        return EventWalletScorer(self._settings).test(await self._data.wallets.event_reads(), self.order())
