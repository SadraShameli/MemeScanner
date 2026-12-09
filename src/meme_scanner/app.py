lazy import asyncio
lazy import logging
lazy from collections.abc import AsyncGenerator
lazy from contextlib import asynccontextmanager
lazy from dataclasses import dataclass
lazy from datetime import UTC, datetime, time
lazy from typing import override

lazy import httpx
lazy from solders.keypair import Keypair

lazy from meme_scanner.domain.market import TokenRef
lazy from meme_scanner.domain.theme import Theme
lazy from meme_scanner.domain.trading import LaunchEntry, TradePlan, TradeRules, TrailingStop
lazy from meme_scanner.model.features import EventIndex
lazy from meme_scanner.model.store import ModelStore, TrainedModel
lazy from meme_scanner.model.training import Target
lazy from meme_scanner.notify.ports import Notifier
lazy from meme_scanner.notify.silent import SilentNotifier
lazy from meme_scanner.notify.telegram import (
    TelegramBot,
    TelegramChats,
    TelegramCredentials,
    TelegramNotifier,
)
lazy from meme_scanner.parallel import CpuPool
lazy from meme_scanner.pipeline.basket import BasketParts, BasketRunner
lazy from meme_scanner.pipeline.dataset import DatasetBuilder, DatasetSources
lazy from meme_scanner.pipeline.discovery import TokenDiscovery
lazy from meme_scanner.pipeline.event_wallets import EventWalletData, EventWalletStudy
lazy from meme_scanner.pipeline.history import StoredCandleArchive
lazy from meme_scanner.pipeline.launch_stream import LaunchStreamer, SolPrice, StreamParts
lazy from meme_scanner.pipeline.model import LiveScorer, ModelWorkshop
lazy from meme_scanner.pipeline.profits import HistoryStudy, ProfitStudy
lazy from meme_scanner.pipeline.run import FetchMode, RunReport, ScanRunner
lazy from meme_scanner.pipeline.scan import ScanOracles, TokenScanner
lazy from meme_scanner.pipeline.study import EventStudy, StudyFailedError, StudyResult
lazy from meme_scanner.pipeline.trader import (
    AutoTrader,
    LaunchWatch,
    MomentumScout,
    TradeLedger,
    TradeMessenger,
    TradeParts,
)
lazy from meme_scanner.pipeline.treasury import Treasury
lazy from meme_scanner.pipeline.upcoming import EventDesk
lazy from meme_scanner.pipeline.wallets import WalletData, WalletStudy
lazy from meme_scanner.scoring.factor import ScoringContext
lazy from meme_scanner.scoring.scorer import Scorer
lazy from meme_scanner.screening.registry import RuleSet
lazy from meme_scanner.screening.rule import RuleContext
lazy from meme_scanner.screening.rules import RULE_TYPES
lazy from meme_scanner.screening.screener import Screener
lazy from meme_scanner.settings import ApiHost, Settings, StreamSettings, TradeSettings
lazy from meme_scanner.sources.bars import RefreshingBars
lazy from meme_scanner.sources.birdeye import birdeye_credentials, birdeye_layers
lazy from meme_scanner.sources.dexscreener import (
    DexScreenerDirectory,
    DexScreenerFeeds,
    DexScreenerPromotions,
)
lazy from meme_scanner.sources.geckoterminal import GeckoTerminalPools, GeckoTerminalSearch
lazy from meme_scanner.sources.helius import (
    CurveProfiler,
    EarlyBuyerReader,
    EventTradeReader,
    FallbackFirstTrades,
    GraduationSampler,
    HeliusChain,
    HeliusFirstTrades,
    HeliusWindow,
    PoolWindow,
    PositionReader,
    RecentBuyReader,
    RpcFirstTrades,
    RpcPool,
    SolanaRpc,
    WalletHistoryReader,
    WindowTransactions,
)
lazy from meme_scanner.sources.http import HttpGateway
lazy from meme_scanner.sources.jupiter import SERIES as JUPITER_SERIES
lazy from meme_scanner.sources.jupiter import (
    JupiterActivity,
    JupiterAssetStats,
    JupiterCharts,
    JupiterLaunches,
    JupiterPriceBars,
    JupiterProfiles,
    JupiterTokenSearch,
)
lazy from meme_scanner.sources.kalshi import KalshiCalendar
lazy from meme_scanner.sources.layered import LayeredCharts
lazy from meme_scanner.sources.polymarket import PolymarketCalendar, PolymarketHistory
lazy from meme_scanner.sources.ports import StreamDialer, SwapVenue, TradeWallet
lazy from meme_scanner.sources.pumpportal import PumpPortalLaunches
lazy from meme_scanner.sources.rugcheck import RugCheckOracle
lazy from meme_scanner.sources.solana_logs import SolanaCurveTrades
lazy from meme_scanner.sources.stream import StreamKeeper, WebsocketDialer
lazy from meme_scanner.sources.swap import JupiterSwap, LiveWallet, PaperWallet
lazy from meme_scanner.storage.alerts import StoredAlertLog
lazy from meme_scanner.storage.baskets import StoredBasketBook
lazy from meme_scanner.storage.candles import CandleStore
lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.dataset import StoredDataset
lazy from meme_scanner.storage.launches import StoredLaunchWatchBook
lazy from meme_scanner.storage.ports import PositionBook, SnapshotRepository
lazy from meme_scanner.storage.positions import StoredPositionBook
lazy from meme_scanner.storage.responses import ResponseArchive, utc_now
lazy from meme_scanner.storage.snapshots import SnapshotArchive
lazy from meme_scanner.storage.trades import StoredTradeBook
lazy from meme_scanner.storage.wallets import StoredWallets
lazy from meme_scanner.watch.detectors import DETECTOR_TYPES
lazy from meme_scanner.watch.follow import WalletFollower
lazy from meme_scanner.watch.service import WatchService

logger = logging.getLogger(__name__)
USER_AGENT = "meme-scanner/0.1"


@dataclass(frozen=True, slots=True)
class Application(ScanRunner):
    theme: Theme
    mode: FetchMode
    archive: SnapshotRepository
    discovery: TokenDiscovery
    scanner: TokenScanner
    study: EventStudy
    scorer: LiveScorer

    @property
    @override
    def snapshots(self) -> SnapshotRepository:
        return self.archive

    @override
    async def run(self, now: datetime, *, include_study: bool, held: tuple[TokenRef, ...] = ()) -> RunReport:
        remembered = await self.snapshots.remembered(self.theme.key)
        found = await self.discovery.discover(remembered, held)
        study_task = asyncio.create_task(self.study.run(found.markets, now)) if include_study else None
        try:
            scan = await self.scanner.scan(found.markets, now)
        except BaseException:
            if study_task is not None:
                study_task.cancel()
            raise
        run_id = None
        if not self.mode.offline:
            seen = tuple(m.token for m in found.markets)
            run_id = await self.snapshots.record(self.theme.key, now, seen, scan.observations())
        study: StudyResult | None = None
        study_failure: str | None = None
        if study_task is not None:
            try:
                study = await study_task
            except StudyFailedError as error:
                logger.exception("event study failed; the scan results were kept")
                study_failure = str(error)
        verdicts = await self.scorer.score(scan.ranked, now)
        return RunReport(
            generated_at=now,
            theme=self.theme,
            offline=self.mode.offline,
            run_id=run_id,
            discovery=found,
            scan=scan,
            study=study,
            study_failure=study_failure,
            model=verdicts,
        )


def _client(settings: Settings) -> httpx.AsyncClient:
    timeout = httpx.Timeout(settings.http.timeout.total_seconds())
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    return httpx.AsyncClient(http2=True, timeout=timeout, headers=headers)


@dataclass(frozen=True, slots=True)
class ScoringInputs:
    model: TrainedModel | None
    events: EventIndex | None


async def _scoring_inputs(settings: Settings, database: Database) -> ScoringInputs:
    model = ModelStore(settings.models_directory).load(Target.BEAT_MEDIAN)
    if model is None:
        return ScoringInputs(model=None, events=None)
    resolved = await StoredDataset(database).resolved_events()
    return ScoringInputs(model=model, events=EventIndex.build(resolved, settings.model.big_event_volume_usd))


def _wire(
    settings: Settings,
    theme: Theme,
    mode: FetchMode,
    database: Database,
    client: httpx.AsyncClient,
    scoring: ScoringInputs,
) -> Application:
    responses = ResponseArchive(database, offline=mode.offline, refresh=mode.refresh)
    gateway = HttpGateway(
        client, settings.http, responses, credentials=birdeye_credentials(settings.birdeye_api_key)
    )
    cpu = CpuPool(settings.cpu_workers, settings.light_batch_minimum)
    rules = RuleSet.build(RULE_TYPES, RuleContext(thresholds=settings.thresholds, official=theme.official))
    scorer = Scorer.build(ScoringContext(scoring=settings.scoring, thresholds=settings.thresholds))
    chains = settings.scan_chains | settings.study_chains
    pools = GeckoTerminalPools(gateway, settings.cache.history_ttl, settings.study.candle_page_size)
    jupiter = JupiterCharts(
        gateway,
        settings.cache.history_ttl,
        settings.study.candle_page_size,
        settings.study.jupiter_chart_horizon,
        utc_now,
    )
    birdeye = birdeye_layers(gateway, settings.birdeye_api_key, settings.cache.history_ttl, utc_now)
    charts = LayeredCharts((jupiter, *birdeye))
    archive = StoredCandleArchive(charts, pools, CandleStore(database), utc_now, offline=mode.offline)
    return Application(
        theme=theme,
        mode=mode,
        archive=SnapshotArchive(database),
        discovery=TokenDiscovery(
            DexScreenerDirectory(gateway, settings.cache.market_ttl),
            (
                GeckoTerminalSearch(
                    gateway,
                    settings.discovery.gecko_search_ttl,
                    settings.discovery.gecko_search_pages,
                    chains,
                ),
                JupiterTokenSearch(gateway, settings.cache.market_ttl),
                DexScreenerFeeds(gateway, settings.discovery.feed_ttl, chains),
            ),
            theme,
            chains,
            settings.token_batch_size,
        ),
        scanner=TokenScanner(
            ScanOracles(
                risk=RugCheckOracle(gateway, settings.cache.risk_ttl, settings.thresholds.top_holder_count),
                activity=JupiterActivity(gateway, settings.cache.risk_ttl, settings.token_batch_size),
                promotions=DexScreenerPromotions(gateway, settings.cache.risk_ttl),
            ),
            Screener(rules),
            scorer,
            cpu,
            settings.scan_chains,
        ),
        study=EventStudy(
            archive,
            cpu,
            settings.study,
            settings.study_chains,
            theme,
        ),
        scorer=LiveScorer(archive, scoring.model, scoring.events, settings.model),
    )


@asynccontextmanager
async def build_application(settings: Settings, theme: Theme, mode: FetchMode) -> AsyncGenerator[Application]:
    async with Database.open(settings.database) as database, _client(settings) as client:
        yield _wire(settings, theme, mode, database, client, await _scoring_inputs(settings, database))


@asynccontextmanager
async def build_watch(
    settings: Settings, theme: Theme, credentials: TelegramCredentials
) -> AsyncGenerator[WatchService]:
    async with Database.open(settings.database) as database, _client(settings) as client:
        mode = FetchMode(offline=False, refresh=False)
        application = _wire(
            settings, theme, mode, database, client, await _scoring_inputs(settings, database)
        )
        yield WatchService(
            application=application,
            alerts=StoredAlertLog(database),
            positions=StoredPositionBook(database),
            notifier=TelegramNotifier(client, credentials),
            detectors=tuple(kind(settings.watch) for kind in DETECTOR_TYPES),
            settings=settings.watch,
            clock=utc_now,
            follower=await _follower(settings, theme, database, client),
        )


async def _follower(
    settings: Settings, theme: Theme, database: Database, client: httpx.AsyncClient
) -> WalletFollower | None:
    if not settings.helius_api_key:
        logger.warning("no Helius key: the watch follows no wallets")
        return None
    chain = HeliusChain(_helius_gateway(settings, database, client), settings.dataset)
    data = EventWalletData(SnapshotArchive(database), CandleStore(database), StoredWallets(database))
    study = EventWalletStudy(
        EventTradeReader(chain, settings.wallets), theme, data, settings.wallets, utc_now
    )
    wallets = settings.wallets
    leaders = [s for s in await study.leaders() if s.chance_of_luck <= wallets.follow_max_luck]
    records = {s.wallet: s.summary(theme.title) for s in leaders[: wallets.follow_wallets]}
    logger.info("following %d wallets that profited around past %s events", len(records), theme.title)
    return WalletFollower(RecentBuyReader(chain, wallets), records, settings.watch.interval)


HELIUS_KEY_PARAM = "api-key"


def _helius_gateway(settings: Settings, database: Database, client: httpx.AsyncClient) -> HttpGateway:
    key = {HELIUS_KEY_PARAM: settings.helius_api_key}
    archive = ResponseArchive(database, offline=False, refresh=False)
    secret = {ApiHost.HELIUS_RPC: key, ApiHost.HELIUS_PARSER: key}
    return HttpGateway(client, settings.http, archive, secret_params=secret)


@asynccontextmanager
async def open_wallet_study(settings: Settings) -> AsyncGenerator[WalletStudy]:
    async with Database.open(settings.database) as database, _client(settings) as client:
        gateway = _helius_gateway(settings, database, client)
        trades = FallbackFirstTrades(
            HeliusFirstTrades(HeliusChain(gateway, settings.dataset)),
            RpcFirstTrades(SolanaRpc(gateway, ApiHost.SOLANA_PUBLIC, settings.dataset)),
        )
        yield WalletStudy(
            EarlyBuyerReader(trades, settings.wallets),
            WalletData(
                StoredDataset(database), CandleStore(database), StoredWallets(database), JUPITER_SERIES
            ),
            settings.wallets,
            utc_now,
        )


@asynccontextmanager
async def open_profit_study(settings: Settings) -> AsyncGenerator[ProfitStudy]:
    async with Database.open(settings.database) as database, _client(settings) as client:
        chain = HeliusChain(_helius_gateway(settings, database, client), settings.dataset)
        data = WalletData(
            StoredDataset(database), CandleStore(database), StoredWallets(database), JUPITER_SERIES
        )
        yield ProfitStudy(PositionReader(chain, settings.wallets), data, settings.wallets)


@asynccontextmanager
async def open_history_study(settings: Settings) -> AsyncGenerator[HistoryStudy]:
    async with Database.open(settings.database) as database, _client(settings) as client:
        gateway = _helius_gateway(settings, database, client)
        source: WindowTransactions = (
            HeliusWindow(HeliusChain(gateway, settings.dataset), settings.wallets)
            if settings.helius_api_key
            else PoolWindow(
                RpcPool((SolanaRpc(gateway, ApiHost.SOLANA_PUBLIC, settings.dataset),)), settings.wallets
            )
        )
        data = WalletData(
            StoredDataset(database), CandleStore(database), StoredWallets(database), JUPITER_SERIES
        )
        yield HistoryStudy(WalletHistoryReader(source, settings.wallets), data, settings.wallets, utc_now)


@asynccontextmanager
async def open_event_wallet_study(settings: Settings, theme: Theme) -> AsyncGenerator[EventWalletStudy]:
    async with Database.open(settings.database) as database, _client(settings) as client:
        chain = HeliusChain(_helius_gateway(settings, database, client), settings.dataset)
        data = EventWalletData(SnapshotArchive(database), CandleStore(database), StoredWallets(database))
        yield EventWalletStudy(
            EventTradeReader(chain, settings.wallets), theme, data, settings.wallets, utc_now
        )


@asynccontextmanager
async def open_dataset_builder(settings: Settings) -> AsyncGenerator[DatasetBuilder]:
    async with Database.open(settings.database) as database, _client(settings) as client:
        gateway = _helius_gateway(settings, database, client)
        data = settings.dataset
        chain = HeliusChain(gateway, data)
        charts = JupiterCharts(
            gateway,
            data.immutable_ttl,
            settings.study.candle_page_size,
            settings.study.jupiter_chart_horizon,
            utc_now,
        )
        since = datetime.combine(data.start, time(), tzinfo=UTC)
        sources = DatasetSources(
            sampler=GraduationSampler(chain, data, utc_now),
            profiles=JupiterProfiles(gateway, data.immutable_ttl, data.profile_batch),
            charts=charts,
            curves=CurveProfiler(chain, data),
            history=PolymarketHistory(gateway, data, settings.events.page_size, since),
        )
        yield DatasetBuilder(sources, StoredDataset(database), CandleStore(database), data, utc_now)


@asynccontextmanager
async def open_model_workshop(settings: Settings) -> AsyncGenerator[ModelWorkshop]:
    async with Database.open(settings.database) as database:
        yield ModelWorkshop(
            StoredDataset(database),
            CandleStore(database),
            JUPITER_SERIES,
            ModelStore(settings.models_directory),
            settings.model,
            utc_now,
        )


def open_model_store(settings: Settings) -> ModelStore:
    return ModelStore(settings.models_directory)


@asynccontextmanager
async def open_event_desk(settings: Settings) -> AsyncGenerator[EventDesk]:
    async with Database.open(settings.database) as database, _client(settings) as client:
        gateway = HttpGateway(client, settings.http, ResponseArchive(database, offline=False, refresh=False))
        events = settings.events
        yield EventDesk(
            (PolymarketCalendar(gateway, events, events.ttl), KalshiCalendar(gateway, events, events.ttl)),
            events,
        )


class ThemeWithoutReleaseError(Exception):
    def __init__(self, theme: str) -> None:
        super().__init__(f"theme {theme} has no release date, so the trader has no exit deadline")


class ThemeWithoutBasketError(Exception):
    def __init__(self, theme: str) -> None:
        super().__init__(f"theme {theme} has no basket section, so there is no schedule to run")


class LaunchStreamWithoutMomentumError(Exception):
    def __init__(self) -> None:
        super().__init__(
            "the launch stream only feeds momentum buying, which is off: set --momentum-usd above 0"
        )


def trade_plan(settings: TradeSettings, theme: Theme) -> TradePlan:
    release = theme.release
    if release is None:
        raise ThemeWithoutReleaseError(theme.key)
    first_unlock = release.unlocks()[0].instant
    trail = settings.trail
    momentum = settings.momentum
    return TradePlan(
        release_run=TradeRules(
            take_profit_multiple=settings.take_profit_multiple,
            take_profit_share=settings.take_profit_share,
            stop_multiple=settings.stop_multiple,
            exit_by=first_unlock - settings.exit_before_release,
            max_price_impact=settings.max_price_impact,
            trail=None
            if trail is None
            else TrailingStop(
                start=first_unlock - trail.starts_before_release,
                drop=trail.drop,
                crash_drop=trail.crash_drop,
                check_every=trail.check_every,
            ),
        ),
        momentum=TradeRules(
            take_profit_multiple=momentum.take_profit_multiple,
            take_profit_share=momentum.take_profit_share,
            stop_multiple=None,
            exit_by=first_unlock - momentum.final_exit_before_release,
            max_price_impact=momentum.max_price_impact,
            max_hold=momentum.max_hold,
        ),
        momentum_entry=LaunchEntry(
            multiple=momentum.entry_multiple,
            buy_until=first_unlock - momentum.buy_before_release,
            ceiling=momentum.entry_ceiling,
        ),
    )


@dataclass(frozen=True, slots=True)
class TradeDesk:
    trader: AutoTrader
    treasury: Treasury
    basket: BasketRunner | None
    stream: LaunchStreamer | None = None

    async def run_until(self, stop: asyncio.Event) -> None:
        stream = self.stream
        if stream is None:
            await self.trader.run_until(stop)
            return
        async with asyncio.TaskGroup() as group:
            group.create_task(self.trader.run_until(stop))
            group.create_task(stream.run_until(stop))


def launch_streamer(
    dialer: StreamDialer,
    trader: AutoTrader,
    scout: MomentumScout,
    venue: SwapVenue,
    plan: TradePlan,
    settings: StreamSettings,
) -> LaunchStreamer:
    keeper = StreamKeeper(dialer, settings)
    parts = StreamParts(
        launches=PumpPortalLaunches(keeper, settings, utc_now),
        trades=SolanaCurveTrades(keeper, settings),
        trader=trader,
        scout=scout,
        sol=SolPrice(venue, settings.sol_price_max_age),
    )
    return LaunchStreamer(parts, plan.momentum_entry, settings, utc_now)


@asynccontextmanager
async def open_trade_desk(
    settings: Settings,
    theme: Theme,
    keypair: Keypair | None,
    credentials: TelegramCredentials | None,
    momentum_usd: float = 0.0,
    *,
    launch_stream: bool = False,
) -> AsyncGenerator[TradeDesk]:
    if launch_stream and momentum_usd <= 0:
        raise LaunchStreamWithoutMomentumError
    async with Database.open(settings.database) as database, _client(settings) as client:
        gateway = HttpGateway(client, settings.http, ResponseArchive(database, offline=False, refresh=True))
        trade = settings.trade
        venue = JupiterSwap(gateway)
        wallet: TradeWallet = (
            PaperWallet()
            if keypair is None
            else LiveWallet(
                keypair, venue, SolanaRpc(gateway, ApiHost.SOLANA_PUBLIC, settings.dataset), trade
            )
        )
        notifier: Notifier = (
            SilentNotifier() if credentials is None else TelegramNotifier(client, credentials)
        )
        messenger = TradeMessenger(notifier, live=wallet.live)
        scout = (
            MomentumScout(
                LaunchWatch(JupiterLaunches(gateway), StoredLaunchWatchBook(database)),
                theme,
                trade.momentum,
                momentum_usd,
            )
            if momentum_usd > 0
            else None
        )
        trades = StoredTradeBook(database, live=wallet.live)
        plan = trade_plan(trade, theme)
        trader = AutoTrader(TradeParts(venue, wallet, trades, messenger, scout), plan, trade, utc_now)
        treasury = Treasury(venue, wallet, messenger, trade)
        stats = JupiterAssetStats(gateway, trade.basket.stats_batch)
        basket = (
            None
            if theme.basket is None
            else BasketRunner(
                BasketParts(
                    trader=trader,
                    treasury=treasury,
                    changes=stats,
                    bars=RefreshingBars(
                        JupiterPriceBars(gateway, utc_now), trade.basket.bars_refresh, utc_now
                    ),
                    spot=stats,
                    rounds=StoredBasketBook(database, live=wallet.live),
                    trades=trades,
                    messenger=messenger,
                ),
                theme.basket,
                trade,
                utc_now,
            )
        )
        stream = (
            launch_streamer(
                WebsocketDialer(trade.stream, USER_AGENT), trader, scout, venue, plan, trade.stream
            )
            if launch_stream and scout is not None
            else None
        )
        yield TradeDesk(trader, treasury, basket, stream)


@asynccontextmanager
async def open_trade_ledger(settings: Settings, *, live: bool) -> AsyncGenerator[TradeLedger]:
    async with Database.open(settings.database) as database, _client(settings) as client:
        gateway = HttpGateway(client, settings.http, ResponseArchive(database, offline=False, refresh=True))
        yield TradeLedger(JupiterSwap(gateway), StoredTradeBook(database, live=live))


@asynccontextmanager
async def open_positions(settings: Settings) -> AsyncGenerator[PositionBook]:
    async with Database.open(settings.database) as database:
        yield StoredPositionBook(database)


@asynccontextmanager
async def open_telegram(credentials: TelegramCredentials) -> AsyncGenerator[TelegramNotifier]:
    async with httpx.AsyncClient() as client:
        yield TelegramNotifier(client, credentials)


@asynccontextmanager
async def open_telegram_chats(bot: TelegramBot) -> AsyncGenerator[TelegramChats]:
    async with httpx.AsyncClient() as client:
        yield TelegramChats(client, bot)


@asynccontextmanager
async def open_snapshots(settings: Settings) -> AsyncGenerator[SnapshotRepository]:
    async with Database.open(settings.database) as database:
        yield SnapshotArchive(database)
