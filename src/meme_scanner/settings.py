lazy from collections.abc import Mapping
lazy from dataclasses import dataclass, field
lazy from datetime import date, timedelta
lazy from enum import StrEnum
lazy from pathlib import Path

lazy from meme_scanner.domain.chain import Chain
lazy from meme_scanner.domain.trading import SwapPace

DATA_DIRECTORY = "data"
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_HOME = PROJECT_ROOT / DATA_DIRECTORY
HOME_VARIABLE = "MEME_SCANNER_HOME"
DATABASE_FILE = "meme-scanner.db"
REPORTS_DIRECTORY = "reports"
MODELS_DIRECTORY = "models"
TELEGRAM_BOT_VARIABLE = "MEME_SCANNER_TELEGRAM_BOT_TOKEN"
TELEGRAM_CHAT_VARIABLE = "MEME_SCANNER_TELEGRAM_CHAT_ID"
TELEGRAM_APP_HASH_VARIABLE = "MEME_SCANNER_TELEGRAM_API_HASH"
HELIUS_KEY_VARIABLE = "MEME_SCANNER_HELIUS_API_KEY"
BIRDEYE_KEY_VARIABLE = "MEME_SCANNER_BIRDEYE_API_KEY"
WALLET_KEY_VARIABLE = "MEME_SCANNER_WALLET_KEY"
ENV_FILE = ".env"
PACKAGE_DIRECTORY = Path(__file__).resolve().parent
PLAN_FILE = "plan.md"
GATE_FILE = "gate.md"
LIVE_MARKER_FILE = ".live_changed"
LIVE_DIRECTORY = "live"


class ApiHost(StrEnum):
    DEXSCREENER = "api.dexscreener.com"
    RUGCHECK = "api.rugcheck.xyz"
    GECKOTERMINAL = "api.geckoterminal.com"
    JUPITER = "datapi.jup.ag"
    BIRDEYE = "public-api.birdeye.so"
    POLYMARKET = "gamma-api.polymarket.com"
    KALSHI = "api.elections.kalshi.com"
    POLYMARKET_PRICES = "clob.polymarket.com"
    HELIUS_RPC = "mainnet.helius-rpc.com"
    HELIUS_PARSER = "api.helius.xyz"
    SOLANA_PUBLIC = "api.mainnet-beta.solana.com"
    JUPITER_SWAP = "lite-api.jup.ag"

    @property
    def base_url(self) -> str:
        return f"https://{self.value}"


class StreamHost(StrEnum):
    PUMPPORTAL = "pumpportal.fun"
    SOLANA_PUBLIC = "api.mainnet-beta.solana.com"

    @property
    def url(self) -> str:
        match self:
            case StreamHost.PUMPPORTAL:
                return f"wss://{self.value}/api/data"
            case StreamHost.SOLANA_PUBLIC:
                return f"wss://{self.value}"


@dataclass(frozen=True, slots=True)
class HostBudget:
    requests_per_minute: int
    max_concurrency: int


@dataclass(frozen=True, slots=True)
class HttpSettings:
    timeout: timedelta = timedelta(seconds=20)
    max_attempts: int = 6
    backoff_base: timedelta = timedelta(seconds=1.5)
    max_retry_after: timedelta = timedelta(seconds=60)
    budgets: dict[ApiHost, HostBudget] = field(
        default_factory=lambda: {
            ApiHost.DEXSCREENER: HostBudget(requests_per_minute=250, max_concurrency=12),
            ApiHost.RUGCHECK: HostBudget(requests_per_minute=90, max_concurrency=6),
            ApiHost.GECKOTERMINAL: HostBudget(requests_per_minute=5, max_concurrency=2),
            ApiHost.JUPITER: HostBudget(requests_per_minute=120, max_concurrency=4),
            ApiHost.BIRDEYE: HostBudget(requests_per_minute=50, max_concurrency=1),
            ApiHost.POLYMARKET: HostBudget(requests_per_minute=60, max_concurrency=4),
            ApiHost.KALSHI: HostBudget(requests_per_minute=60, max_concurrency=2),
            ApiHost.POLYMARKET_PRICES: HostBudget(requests_per_minute=120, max_concurrency=4),
            ApiHost.HELIUS_RPC: HostBudget(requests_per_minute=420, max_concurrency=6),
            ApiHost.HELIUS_PARSER: HostBudget(requests_per_minute=60, max_concurrency=1),
            ApiHost.SOLANA_PUBLIC: HostBudget(requests_per_minute=90, max_concurrency=2),
            ApiHost.JUPITER_SWAP: HostBudget(requests_per_minute=50, max_concurrency=2),
        }
    )


@dataclass(frozen=True, slots=True)
class CacheSettings:
    market_ttl: timedelta = timedelta(minutes=2)
    risk_ttl: timedelta = timedelta(minutes=30)
    history_ttl: timedelta = timedelta(hours=1)


@dataclass(frozen=True, slots=True)
class DiscoverySettings:
    gecko_search_pages: int = 2
    gecko_search_ttl: timedelta = timedelta(hours=6)
    feed_ttl: timedelta = timedelta(minutes=5)


@dataclass(frozen=True, slots=True)
class DatasetSettings:
    start: date = date(2024, 6, 1)
    points_per_day: int = 4
    signatures_per_point: int = 100
    keep_per_point: int = 15
    full_day_coins: int = 8
    anchor_every_days: int = 20
    block_search_slots: int = 30
    days_per_batch: int = 30
    curve_coins_per_day: int = 5
    curve_signature_pages: int = 4
    curve_signature_page: int = 1000
    curve_parsed_early: int = 40
    curve_parsed_random: int = 60
    curve_first_slots: int = 2
    profile_batch: int = 30
    chart_batch: int = 200
    min_candles: int = 8
    resolved_event_pages: int = 30
    min_resolved_volume_usd: float = 1_000_000.0
    surprise_lookback: timedelta = timedelta(days=7)
    surprise_hours_before: timedelta = timedelta(days=1)
    immutable_ttl: timedelta = timedelta(days=3650)
    live_ttl: timedelta = timedelta(minutes=1)
    seed: int = 19_112_026


@dataclass(frozen=True, slots=True)
class WalletSettings:
    winner_multiple: float = 5.0
    winner_window_days: int = 30
    min_start_volume_usd: float = 50_000.0
    start_search_days: int = 3
    comparisons_per_winner: int = 4
    trace_every_coin: bool = True
    follow_days: int = 7
    discovery_share: float = 0.6
    pick_luck: float = 0.01
    cluster_wallets: int = 2
    profit_min_coins: int = 20
    positions_per_period: int = 6
    position_history: int = 100
    program_batch: int = 100
    position_batch: int = 50
    sold_share: float = 0.99
    min_trade_sol: float = 0.002
    history_days: int = 30
    history_group: int = 20
    history_max_transactions: int = 10_000
    history_page: int = 1_000
    helius_history_page: int = 100
    history_max_pages: int = 20
    history_batch: int = 4
    min_closed_per_period: int = 3
    top_share: float = 0.2
    early_trades: int = 100
    sniper_slots: int = 2
    bot_sniper_share: float = 0.5
    indiscriminate_share: float = 0.15
    min_coins: int = 3
    trace_batch: int = 50
    event_days_before: int = 3
    event_days_after: int = 1
    event_min_volume_usd: float = 20_000.0
    event_page: int = 1_000
    event_max_transactions: int = 400_000
    event_batch: int = 2
    event_min_spent_sol: float = 0.05
    event_bot_trades: int = 300
    event_sniper_seconds: int = 60
    event_min_events: int = 2
    event_test_events: int = 2
    follow_wallets: int = 25
    follow_max_luck: float = 0.05
    follow_pages: int = 3
    seed: int = 19_112_026


@dataclass(frozen=True, slots=True)
class ModelSettings:
    min_volume_usd: float = 50_000.0
    horizon_days: int = 7
    big_week_gain: float = 0.30
    big_event_volume_usd: float = 20_000_000.0
    calendar_cap_days: int = 90
    history_lead_days: int = 45
    warmup_months: int = 3
    min_training_rows: int = 5_000
    min_positive_rows: int = 50
    learning_rate: float = 0.03
    leaves: int = 31
    min_leaf_rows: int = 300
    feature_fraction: float = 0.7
    bagging_fraction: float = 0.7
    l2: float = 10.0
    rounds: int = 400
    seed: int = 19_112_026
    large_coin_volume_usd: float = 1_000_000.0
    large_coin_cost: float = 0.03
    small_coin_cost: float = 0.05
    basket_size: int = 5
    volume_floors: tuple[float, ...] = (50_000.0, 250_000.0, 1_000_000.0)
    min_coins_per_day: int = 10
    max_weekly_gain: float = 3.0


@dataclass(frozen=True, slots=True)
class EventSettings:
    horizon: timedelta = timedelta(days=90)
    min_volume_usd: float = 250_000.0
    run_up_starts: timedelta = timedelta(days=28)
    sell_by: timedelta = timedelta(days=7)
    ttl: timedelta = timedelta(hours=1)
    polymarket_pages: int = 15
    kalshi_pages: int = 10
    page_size: int = 100
    kalshi_page_size: int = 1000


@dataclass(frozen=True, slots=True)
class ScreeningThresholds:
    min_liquidity_usd: float = 25_000.0
    min_volume_24h_usd: float = 10_000.0
    max_liquidity_to_market_cap: float = 0.9
    max_plausible_market_cap_usd: float = 2_000_000_000.0
    insider_warn_share: float = 0.15
    top_holder_count: int = 10
    top_holders_reject_pct: float = 35.0
    top_holders_warn_pct: float = 20.0
    min_holders: int = 300
    min_age: timedelta = timedelta(hours=24)
    serial_deployer_launches: int = 100
    bot_holders_warn_pct: float = 10.0
    bundled_warn_pct: float = 5.0
    bundled_reject_pct: float = 20.0
    dev_holding_warn_pct: float = 10.0
    min_organic_score: float = 20.0
    pump_change_24h_pct: float = 50.0
    pump_volume_share_6h: float = 0.5
    pump_alone_change_24h_pct: float = 100.0
    paid_attention_window: timedelta = timedelta(days=3)


@dataclass(frozen=True, slots=True)
class ScoringSettings:
    warning_penalty_points: float = 4.0
    liquidity_weight: float = 0.15
    activity_weight: float = 0.10
    organic_weight: float = 0.10
    buy_pressure_weight: float = 0.10
    momentum_weight: float = 0.05
    holders_weight: float = 0.15
    distribution_weight: float = 0.15
    insiders_weight: float = 0.15
    maturity_weight: float = 0.05
    liquidity_full_usd: float = 3_000_000.0
    volume_full_usd: float = 5_000_000.0
    buy_share_floor: float = 0.40
    buy_share_span: float = 0.25
    holders_full: float = 100_000.0
    insider_share_ceiling: float = 0.30
    maturity_full_days: float = 120.0
    organic_score_full: float = 100.0


@dataclass(frozen=True, slots=True)
class WatchSettings:
    interval: timedelta = timedelta(minutes=5)
    liquidity_drop_share: float = 0.40
    min_liquidity_for_drop_usd: float = 10_000.0
    insider_jump_share: float = 0.10
    top_holders_jump_points: float = 10.0
    countdown_hours: tuple[int, ...] = (72, 24, 6, 1)


@dataclass(frozen=True, slots=True)
class StudySettings:
    max_subjects: int = 30
    min_event_volume_usd: float = 1_000.0
    bootstrap_samples: int = 10_000
    bootstrap_seed: int = 19_112_026
    candle_page_size: int = 1000
    jupiter_chart_horizon: date = date(2024, 6, 14)


BASIS_POINTS = 10_000


@dataclass(frozen=True, slots=True)
class TrailSettings:
    starts_before_release: timedelta = timedelta(hours=69)
    drop: float = 0.15
    crash_drop: float = 0.30
    check_every: timedelta = timedelta(hours=1)


@dataclass(frozen=True, slots=True)
class MomentumSettings:
    entry_multiple: float = 1.0
    entry_ceiling: float | None = 1.5
    take_profit_multiple: float = 3.0
    take_profit_share: float = 0.5
    max_hold: timedelta = timedelta(hours=24)
    found_within: timedelta = timedelta(hours=1)
    watch_for: timedelta = timedelta(hours=6)
    max_open_usd: float = 200.0
    max_price_impact: float = 0.05
    buy_before_release: timedelta = timedelta(hours=25)
    final_exit_before_release: timedelta = timedelta(hours=1)
    discover_every: int = 3


MAX_BACKOFF_DOUBLINGS = 16


@dataclass(frozen=True, slots=True)
class StreamSettings:
    open_timeout: timedelta = timedelta(seconds=15)
    ping_interval: timedelta = timedelta(seconds=20)
    ping_timeout: timedelta = timedelta(seconds=20)
    close_timeout: timedelta = timedelta(seconds=5)
    launch_silence: timedelta = timedelta(seconds=90)
    trade_silence: timedelta = timedelta(seconds=30)
    backoff_base: timedelta = timedelta(seconds=1)
    backoff_max: timedelta = timedelta(minutes=1)
    stable_after: timedelta = timedelta(minutes=1)
    follow_every: timedelta = timedelta(seconds=20)
    sol_price_max_age: timedelta = timedelta(seconds=30)
    retry_after: timedelta = timedelta(seconds=20)

    def backoff(self, failures: int) -> timedelta:
        return min(self.backoff_base * 2 ** min(failures, MAX_BACKOFF_DOUBLINGS), self.backoff_max)


@dataclass(frozen=True, slots=True)
class BasketSettings:
    max_change_24h_pct: float = 50.0
    late_after: timedelta = timedelta(minutes=30)
    funding_grace: timedelta = timedelta(minutes=3)
    stats_batch: int = 30
    check_every: timedelta = timedelta(seconds=1)
    bars_refresh: timedelta = timedelta(minutes=1)


@dataclass(frozen=True, slots=True)
class TradeSettings:
    take_profit_multiple: float | None = None
    take_profit_share: float = 0.5
    stop_multiple: float | None = None
    exit_before_release: timedelta = timedelta(hours=6)
    slippage_bps: int = 300
    patient_slippage_bps: int = 25
    stable_slippage_bps: int = 25
    slice_impact: float = 0.0025
    slice_probe_share: float = 0.02
    max_slices: int = 10
    patience: timedelta = timedelta(minutes=10)
    max_price_impact: float = 0.03
    interval: timedelta = timedelta(seconds=20)
    confirm_attempts: int = 40
    confirm_wait: timedelta = timedelta(seconds=2)
    fill_reads: int = 5
    compute_limit_headroom: float = 1.5
    sol_reserve: float = 0.6
    sell_failures_before_write_off: int = 45
    trail: TrailSettings | None = None
    momentum: MomentumSettings = field(default_factory=MomentumSettings)
    basket: BasketSettings = field(default_factory=BasketSettings)
    stream: StreamSettings = field(default_factory=StreamSettings)

    @property
    def slippage(self) -> float:
        return self.slippage_bps / BASIS_POINTS

    def slippage_bps_for(self, pace: SwapPace) -> int:
        match pace:
            case SwapPace.PATIENT:
                return self.patient_slippage_bps
            case SwapPace.NOW:
                return self.slippage_bps


@dataclass(frozen=True, slots=True)
class GuardSettings:
    gate_max_age: timedelta = timedelta(hours=1)
    gate_sections: tuple[str, ...] = (
        "Change",
        "Next minute",
        "Pre-mortem",
        "Red team",
        "Fresh-data test",
        "Santa method",
        "Lessons",
    )
    watched_directory: Path = PACKAGE_DIRECTORY
    watched_suffixes: frozenset[str] = frozenset({".py", ".json"})
    plan_clock_tolerance: timedelta = timedelta(minutes=2)


@dataclass(frozen=True, slots=True, kw_only=True)
class Settings:
    birdeye_api_key: str = field(default="", repr=False)
    home: Path = Path()
    default_theme: str = "gta6"
    scan_chains: frozenset[Chain] = frozenset({Chain.SOLANA})
    study_chains: frozenset[Chain] = frozenset(Chain)
    token_batch_size: int = 30
    cpu_workers: int = -1
    light_batch_minimum: int = 256
    http: HttpSettings = field(default_factory=HttpSettings)
    cache: CacheSettings = field(default_factory=CacheSettings)
    discovery: DiscoverySettings = field(default_factory=DiscoverySettings)
    events: EventSettings = field(default_factory=EventSettings)
    dataset: DatasetSettings = field(default_factory=DatasetSettings)
    model: ModelSettings = field(default_factory=ModelSettings)
    wallets: WalletSettings = field(default_factory=WalletSettings)
    helius_api_key: str = field(default="", repr=False)
    thresholds: ScreeningThresholds = field(default_factory=ScreeningThresholds)
    scoring: ScoringSettings = field(default_factory=ScoringSettings)
    watch: WatchSettings = field(default_factory=WatchSettings)
    study: StudySettings = field(default_factory=StudySettings)
    trade: TradeSettings = field(default_factory=TradeSettings)
    guard: GuardSettings = field(default_factory=GuardSettings)

    @classmethod
    def from_environment(cls, environment: Mapping[str, str]) -> Settings:
        configured = environment.get(HOME_VARIABLE, "")
        return cls(
            home=Path(configured) if configured else DEFAULT_HOME,
            birdeye_api_key=environment.get(BIRDEYE_KEY_VARIABLE, ""),
            helius_api_key=environment.get(HELIUS_KEY_VARIABLE, ""),
        )

    @property
    def database(self) -> Path:
        return self.home / DATABASE_FILE

    @property
    def live_database(self) -> Path:
        return self.home / LIVE_DIRECTORY / DATABASE_FILE

    @property
    def plan_file(self) -> Path:
        return self.home / PLAN_FILE

    @property
    def gate_file(self) -> Path:
        return self.home / GATE_FILE

    @property
    def live_marker(self) -> Path:
        return self.home / LIVE_MARKER_FILE

    @property
    def models_directory(self) -> Path:
        return self.home / MODELS_DIRECTORY

    @property
    def reports_directory(self) -> Path:
        return self.home / REPORTS_DIRECTORY
