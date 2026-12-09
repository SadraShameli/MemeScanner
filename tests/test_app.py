lazy import asyncio
lazy import signal
lazy from datetime import UTC, datetime, timedelta
lazy from types import FrameType
lazy from typing import override

lazy import pytest
lazy from sqlalchemy.exc import OperationalError

lazy from meme_scanner.app import Application, TradeDesk, launch_streamer, trade_plan
lazy from meme_scanner.cli import stop_on_signals
lazy from meme_scanner.domain.candles import CandleHistory, StudySubject
lazy from meme_scanner.domain.chain import Chain
lazy from meme_scanner.domain.market import TokenIdentity
lazy from meme_scanner.domain.risk import TokenRisk
lazy from meme_scanner.parallel import CpuPool
lazy from meme_scanner.pipeline.discovery import TokenDiscovery
lazy from meme_scanner.pipeline.model import LiveScorer
lazy from meme_scanner.pipeline.run import FetchMode
lazy from meme_scanner.pipeline.scan import ScanOracles, TokenScanner
lazy from meme_scanner.pipeline.study import EventStudy
lazy from meme_scanner.pipeline.trader import MomentumScout, TradeMessenger
lazy from meme_scanner.pipeline.treasury import Treasury
lazy from meme_scanner.scoring.factor import ScoringContext
lazy from meme_scanner.scoring.scorer import Scorer
lazy from meme_scanner.screening.registry import RuleSet
lazy from meme_scanner.screening.rule import RuleContext
lazy from meme_scanner.screening.rules import RULE_TYPES
lazy from meme_scanner.screening.screener import Screener
lazy from meme_scanner.settings import (
    ModelSettings,
    ScoringSettings,
    ScreeningThresholds,
    StreamSettings,
    StudySettings,
    TradeSettings,
    TrailSettings,
)
lazy from meme_scanner.sources.ports import CandleArchive, RiskOracle
lazy from meme_scanner.sources.swap import PaperWallet
lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.snapshots import SnapshotArchive
lazy from meme_scanner.storage.trades import StoredTradeBook
lazy from tests.builders import (
    GTA_THEME,
    NOW,
    SAFE_RISK,
    TEST_TIMEOUT,
    Inbox,
    ScriptedActivity,
    ScriptedDialer,
    ScriptedPromotions,
    ScriptedSocket,
    TradeMarket,
    settled,
)
lazy from tests.pipeline.test_discovery import THEMED, InMemoryDirectory
lazy from tests.pipeline.test_trader import LAUNCH_USD, PLAN, START, launch, scout_of, trader_at

SOLANA = frozenset({Chain.SOLANA})
STATEMENT = "SELECT candles"
DISK_FAILURE = OSError("disk I/O error")
BUY_WORD = "BUY"


class SafeOracle(RiskOracle):
    @override
    async def assess(self, token: TokenIdentity) -> TokenRisk:
        return SAFE_RISK


class BrokenArchive(CandleArchive):
    @override
    async def daily_history(self, subject: StudySubject, since_day: int) -> CandleHistory:
        raise OperationalError(STATEMENT, {}, DISK_FAILURE)


async def test_a_failing_study_keeps_and_records_the_scan(database: Database) -> None:
    cpu = CpuPool(workers=1, light_batch_minimum=256)
    thresholds = ScreeningThresholds()
    rules = RuleSet.build(RULE_TYPES, RuleContext(thresholds=thresholds, official=GTA_THEME.official))
    scorer = Scorer.build(ScoringContext(scoring=ScoringSettings(), thresholds=thresholds))
    snapshots = SnapshotArchive(database)
    application = Application(
        theme=GTA_THEME,
        mode=FetchMode(offline=False, refresh=False),
        archive=snapshots,
        discovery=TokenDiscovery(InMemoryDirectory(), (), GTA_THEME, SOLANA, batch_size=30),
        scanner=TokenScanner(
            ScanOracles(risk=SafeOracle(), activity=ScriptedActivity(), promotions=ScriptedPromotions()),
            Screener(rules),
            scorer,
            cpu,
            SOLANA,
        ),
        study=EventStudy(BrokenArchive(), cpu, StudySettings(bootstrap_samples=100), SOLANA, GTA_THEME),
        scorer=LiveScorer(BrokenArchive(), None, None, ModelSettings()),
    )

    report = await application.run(NOW, include_study=True)

    assert report.study is None
    assert report.study_failure is not None
    assert "OperationalError" in report.study_failure
    assert report.run_id is not None
    assert [m.token.symbol for m in report.discovery.markets] == ["DACITY"]
    assert len(await snapshots.timeline(THEMED.token)) == 1


def test_the_gta_plan_sells_six_hours_before_the_first_unlock_and_times_the_launch_rule_around_it() -> None:
    plan = trade_plan(TradeSettings(), GTA_THEME)

    assert plan.release_run.trail is None
    assert plan.release_run.exit_by == datetime(2026, 11, 18, 5, tzinfo=UTC)
    assert plan.momentum_entry.buy_until == datetime(2026, 11, 17, 10, tzinfo=UTC)
    assert plan.momentum.exit_by == datetime(2026, 11, 18, 10, tzinfo=UTC)
    assert (plan.momentum.take_profit_multiple, plan.momentum.stop_multiple) == (3.0, None)
    assert (plan.momentum_entry.multiple, plan.momentum_entry.ceiling) == (1.0, 1.5)
    assert plan.momentum.take_profit_share == 0.5
    assert (plan.release_run.take_profit_multiple, plan.release_run.stop_multiple) == (None, None)


def test_a_configured_trail_starts_on_the_sunday_before_the_first_unlock() -> None:
    plan = trade_plan(TradeSettings(trail=TrailSettings()), GTA_THEME)
    trail = plan.release_run.trail

    assert trail is not None
    assert trail.start == datetime(2026, 11, 15, 14, tzinfo=UTC)


class BuyWatchingInbox(Inbox):
    def __init__(self) -> None:
        super().__init__()
        self.bought = asyncio.Event()

    @override
    async def send(self, text: str) -> None:
        await super().send(text)
        if BUY_WORD in text:
            self.bought.set()


def desk_of(
    database: Database, market: TradeMarket, inbox: Inbox, scout: MomentumScout, dialer: ScriptedDialer
) -> TradeDesk:
    trader = trader_at(database, market, inbox, [START], scout)
    treasury = Treasury(market, PaperWallet(), TradeMessenger(inbox, live=False), TradeSettings())
    stream = launch_streamer(dialer, trader, scout, market, PLAN, StreamSettings())
    return TradeDesk(trader, treasury, None, stream)


async def test_the_desk_stops_its_trader_and_streams_on_a_signal_where_the_loop_has_no_handlers(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    loop = asyncio.get_running_loop()
    installed: dict[int, signal.Handlers | object] = {}

    def unsupported(*_args: object) -> None:
        raise NotImplementedError

    def install(number: int, handler: object) -> object:
        installed[number] = handler
        return signal.SIG_DFL

    monkeypatch.setattr(loop, "add_signal_handler", unsupported)
    monkeypatch.setattr(signal, "signal", install)
    market, inbox = TradeMarket(), Inbox()
    sockets = (ScriptedSocket(), ScriptedSocket())
    desk = desk_of(database, market, inbox, scout_of(database, ()), ScriptedDialer(sockets))

    stop = stop_on_signals()
    running = asyncio.create_task(desk.run_until(stop))
    await settled(running, *(s.drained for s in sockets))
    handler = installed[signal.SIGTERM]
    assert callable(handler)
    frame: FrameType | None = None
    handler(signal.SIGTERM, frame)
    async with asyncio.timeout(TEST_TIMEOUT):
        await running

    assert all(s.closed for s in sockets)
    assert any("trader started" in m for m in inbox.messages)


async def test_a_dead_launch_stream_leaves_the_price_poll_buying_launches(database: Database) -> None:
    market, inbox = TradeMarket(), BuyWatchingInbox()
    market.usd["Rocket"] = 6 * LAUNCH_USD
    scout = scout_of(database, (launch("Rocket", "GTA Rocket", timedelta(minutes=10)),))
    dead = ScriptedDialer()
    desk = desk_of(database, market, inbox, scout, dead)
    stop = asyncio.Event()

    running = asyncio.create_task(desk.run_until(stop))
    await settled(running, inbox.bought)
    stop.set()
    async with asyncio.timeout(TEST_TIMEOUT):
        await running

    assert dead.dialed
    assert [f.mint for f in await StoredTradeBook(database, live=False).fills()] == ["Rocket"]
