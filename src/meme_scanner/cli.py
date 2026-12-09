lazy import asyncio
lazy import logging
lazy import os
lazy import signal
lazy from collections.abc import Coroutine
lazy from datetime import UTC, datetime
lazy from pathlib import Path
lazy from types import FrameType
lazy from typing import Annotated

lazy import typer
lazy from dotenv import find_dotenv, load_dotenv
lazy from rich.console import Console
lazy from rich.logging import RichHandler
lazy from rich.text import Text
lazy from solders.keypair import Keypair

lazy from meme_scanner.app import (
    LaunchStreamWithoutMomentumError,
    ThemeWithoutBasketError,
    build_application,
    build_watch,
    open_dataset_builder,
    open_event_desk,
    open_event_wallet_study,
    open_history_study,
    open_model_store,
    open_model_workshop,
    open_positions,
    open_profit_study,
    open_snapshots,
    open_telegram,
    open_telegram_chats,
    open_trade_desk,
    open_trade_ledger,
    open_wallet_study,
    trade_plan,
)
lazy from meme_scanner.commands import TRADE_GROUP, TradeCommand
lazy from meme_scanner.domain.chain import Chain
lazy from meme_scanner.domain.market import TokenIdentity, TokenRef
lazy from meme_scanner.domain.observation import TokenSnapshot
lazy from meme_scanner.domain.position import Position
lazy from meme_scanner.domain.theme import Theme
lazy from meme_scanner.domain.trading import EmptyQuoteError
lazy from meme_scanner.domain.upcoming import EventWindow, UpcomingEvent
lazy from meme_scanner.domain.wallets import WalletScore
lazy from meme_scanner.model.store import TrainedModel
lazy from meme_scanner.model.training import Target
lazy from meme_scanner.notify.ports import NotifierError
lazy from meme_scanner.notify.telegram import SecretRedactor, TelegramBot, TelegramChat, TelegramCredentials
lazy from meme_scanner.pipeline.dataset import DatasetStatus, DatasetStep
lazy from meme_scanner.pipeline.event_wallets import EventCollection, EventWalletScore, EventWalletTest
lazy from meme_scanner.pipeline.model import EmptyDatasetError
lazy from meme_scanner.pipeline.profits import HistoryTest, ProfitCollection, ProfitTest
lazy from meme_scanner.pipeline.run import FetchMode, RunReport
lazy from meme_scanner.pipeline.trader import NotHeldError, PriceImpactTooHighError, PriceUnavailableError
lazy from meme_scanner.pipeline.treasury import NotEnoughUsdcError, ParkAmountError
lazy from meme_scanner.pipeline.wallets import BacktestResult, TraceSummary
lazy from meme_scanner.report.render import ConsoleRenderer, FileRenderer
lazy from meme_scanner.report.view import (
    backtest_table,
    evaluation_tables,
    event_leaders_table,
    event_test_table,
    history_table,
    positions_table,
    profit_tables,
    release_table,
    report_tables,
    summary_lines,
    timeline_table,
    trade_tables,
    upcoming_table,
    wallets_table,
)
lazy from meme_scanner.settings import (
    BIRDEYE_KEY_VARIABLE,
    ENV_FILE,
    HELIUS_KEY_VARIABLE,
    TELEGRAM_APP_HASH_VARIABLE,
    TELEGRAM_BOT_VARIABLE,
    TELEGRAM_CHAT_VARIABLE,
    WALLET_KEY_VARIABLE,
    Settings,
)
lazy from meme_scanner.sources.http import HttpGatewayError
lazy from meme_scanner.theme_file import ThemeFileError, load_theme, locate_theme

cli = typer.Typer(no_args_is_help=True, add_completion=False)
positions_cli = typer.Typer(
    no_args_is_help=True, help="Track your own positions for take-profit and stop alerts"
)
telegram_cli = typer.Typer(no_args_is_help=True, help="Set up Telegram alerts")
dataset_cli = typer.Typer(no_args_is_help=True, help="Build the unbiased training dataset")
model_cli = typer.Typer(no_args_is_help=True, help="Train and inspect the coin model")
wallets_cli = typer.Typer(no_args_is_help=True, help="Find wallets that keep buying winners early")
cli.add_typer(positions_cli, name="position")
cli.add_typer(telegram_cli, name="telegram")
cli.add_typer(dataset_cli, name="dataset")
cli.add_typer(model_cli, name="model")
cli.add_typer(wallets_cli, name="wallets")
trade_cli = typer.Typer(
    no_args_is_help=True,
    help="Buy theme coins and let the trader sell them by the plan (paper unless --live)",
)
cli.add_typer(trade_cli, name=TRADE_GROUP)
SECRET_VARIABLES = (
    WALLET_KEY_VARIABLE,
    TELEGRAM_BOT_VARIABLE,
    TELEGRAM_APP_HASH_VARIABLE,
    HELIUS_KEY_VARIABLE,
    BIRDEYE_KEY_VARIABLE,
)

logger = logging.getLogger(__name__)
DEFAULT_TAKE_PROFIT = 2.0
DEFAULT_STOP = 0.5
TEST_MESSAGE = "meme-scanner: test alert, Telegram delivery works"
ChainOption = Annotated[Chain, typer.Option(help="Chain the token lives on")]
console = Console()


def _settings() -> Settings:
    return Settings.from_environment(os.environ)


def _theme(choice: str | None, settings: Settings) -> Theme:
    try:
        return load_theme(locate_theme(choice or settings.default_theme))
    except ThemeFileError as error:
        console.print(Text(str(error)))
        raise typer.Exit(code=1) from error


def _configure_logging(*, verbose: bool) -> None:
    handler = RichHandler(console=console, show_path=False)
    handler.addFilter(SecretRedactor(tuple(os.environ.get(name, "") for name in SECRET_VARIABLES)))
    logging.basicConfig(
        level=logging.INFO if verbose else logging.WARNING, format="%(message)s", handlers=[handler]
    )


def _required(variable: str, purpose: str) -> str:
    value = os.environ.get(variable, "")
    if not value:
        console.print(Text(f"Set {variable} to {purpose}"))
        raise typer.Exit(code=1)
    return value


def _bot() -> TelegramBot:
    return TelegramBot(_required(TELEGRAM_BOT_VARIABLE, "your bot token from @BotFather"))


def _credentials() -> TelegramCredentials:
    chat = _required(TELEGRAM_CHAT_VARIABLE, "your chat id (see: meme-scanner telegram chats)")
    return TelegramCredentials(bot=_bot(), chat_id=chat)


ThemeOption = Annotated[
    str | None, typer.Option(help="Bundled theme name such as gta6, or a path to a theme JSON file")
]


async def _run(settings: Settings, theme: Theme, mode: FetchMode, *, include_study: bool) -> RunReport:
    async with build_application(settings, theme, mode) as application:
        return await application.run(datetime.now(UTC), include_study=include_study)


async def _upcoming(settings: Settings, theme: Theme | None, now: datetime) -> tuple[UpcomingEvent, ...]:
    async with open_event_desk(settings) as desk:
        return await desk.upcoming(theme, now)


async def _build_dataset(settings: Settings, steps: tuple[DatasetStep, ...]) -> DatasetStatus:
    async with open_dataset_builder(settings) as builder:
        for step in steps:
            await builder.build(step)
        return await builder.status()


async def _dataset_status(settings: Settings) -> DatasetStatus:
    async with open_dataset_builder(settings) as builder:
        return await builder.status()


async def _train(settings: Settings, target: Target) -> TrainedModel:
    async with open_model_workshop(settings) as workshop:
        return await workshop.train(target)


async def _trace_wallets(settings: Settings) -> TraceSummary:
    async with open_wallet_study(settings) as study:
        return await study.trace()


async def _wallet_scores(settings: Settings) -> tuple[WalletScore, ...]:
    async with open_wallet_study(settings) as study:
        return await study.scores()


async def _wallet_backtest(settings: Settings) -> BacktestResult:
    async with open_wallet_study(settings) as study:
        return await study.backtest()


async def _collect_profits(settings: Settings) -> ProfitCollection:
    async with open_profit_study(settings) as study:
        return await study.collect()


async def _profit_test(settings: Settings) -> ProfitTest:
    async with open_profit_study(settings) as study:
        return await study.test()


async def _collect_history(settings: Settings) -> int:
    async with open_history_study(settings) as study:
        return await study.collect()


async def _collect_event_trades(settings: Settings, theme: Theme) -> EventCollection:
    async with open_event_wallet_study(settings, theme) as study:
        return await study.collect()


async def _event_leaders(settings: Settings, theme: Theme) -> tuple[EventWalletScore, ...]:
    async with open_event_wallet_study(settings, theme) as study:
        return await study.leaders()


async def _event_test(settings: Settings, theme: Theme) -> EventWalletTest:
    async with open_event_wallet_study(settings, theme) as study:
        return await study.test()


async def _history_test(settings: Settings) -> HistoryTest:
    async with open_history_study(settings) as study:
        return await study.test()


async def _timeline(
    settings: Settings, ref: TokenRef
) -> tuple[TokenIdentity, tuple[TokenSnapshot, ...]] | None:
    async with open_snapshots(settings) as archive:
        token = await archive.identity(ref)
        if token is None:
            return None
        return token, await archive.timeline(token)


@cli.command()
def scan(
    *,
    top: Annotated[int, typer.Option(help="How many ranked survivors to show")] = 15,
    study: Annotated[bool, typer.Option("--study/--no-study", help="Run the event study")] = True,
    refresh: Annotated[bool, typer.Option(help="Ignore stored responses and fetch everything again")] = False,
    offline: Annotated[bool, typer.Option(help="Replay the latest stored responses without network")] = False,
    verbose: Annotated[bool, typer.Option(help="Log progress")] = False,
    theme: ThemeOption = None,
) -> None:
    _configure_logging(verbose=verbose)
    settings = _settings()
    chosen = _theme(theme, settings)
    mode = FetchMode(offline=offline, refresh=refresh)
    report = asyncio.run(_run(settings, chosen, mode, include_study=study))
    lines = summary_lines(report)
    tables = report_tables(report, top)
    ConsoleRenderer(console).render(lines, tables)
    written: Path = FileRenderer(settings.reports_directory).write(report, lines, tables)
    console.print(Text(f"Report written to {written}"))


@cli.command()
def release(*, theme: ThemeOption = None) -> None:
    chosen = _theme(theme, _settings())
    if chosen.release is None:
        console.print(Text(f"Theme {chosen.title} has no release schedule"))
        raise typer.Exit(code=1)
    ConsoleRenderer(console).render((), (release_table(chosen.release, datetime.now(UTC)),))


@cli.command()
def events(
    *,
    theme: ThemeOption = None,
    every_topic: Annotated[bool, typer.Option(help="List every large event, not only the theme's")] = False,
) -> None:
    settings = _settings()
    chosen = None if every_topic else _theme(theme, settings)
    now = datetime.now(UTC)
    found = asyncio.run(_upcoming(settings, chosen, now))
    window = EventWindow(run_up_starts=settings.events.run_up_starts, sell_by=settings.events.sell_by)
    ConsoleRenderer(console).render((), (upcoming_table(found, now, window),))


@dataset_cli.command("build", help="Sample graduations, profiles, charts, on-chain data and events")
def build_dataset(
    *,
    step: Annotated[list[DatasetStep] | None, typer.Option(help="Run only these steps")] = None,
    verbose: Annotated[bool, typer.Option(help="Log progress")] = True,
) -> None:
    _configure_logging(verbose=verbose)
    settings = _settings()
    steps = tuple(DatasetStep) if step is None or not step else tuple(step)
    if any(s.needs_helius for s in steps) and not settings.helius_api_key:
        _required(HELIUS_KEY_VARIABLE, "your Helius API key")
    status = asyncio.run(_build_dataset(settings, steps))
    ConsoleRenderer(console).render(status.lines(), ())


@dataset_cli.command("status", help="Show how much of the dataset is collected")
def dataset_status() -> None:
    status = asyncio.run(_dataset_status(_settings()))
    ConsoleRenderer(console).render(status.lines(), ())


@model_cli.command("train", help="Test the model walk-forward, then train and store it")
def train_model(
    *,
    target: Annotated[Target, typer.Option(help="What the model predicts")] = Target.BEAT_MEDIAN,
    verbose: Annotated[bool, typer.Option(help="Log progress")] = True,
) -> None:
    _configure_logging(verbose=verbose)
    try:
        model = asyncio.run(_train(_settings(), target))
    except EmptyDatasetError as error:
        console.print(Text(str(error)))
        raise typer.Exit(code=1) from error
    ConsoleRenderer(console).render((), evaluation_tables(model.evaluation))


@model_cli.command("show", help="Show the stored model test results")
def show_model(*, target: Annotated[Target, typer.Option(help="Which model")] = Target.BEAT_MEDIAN) -> None:
    model = open_model_store(_settings()).load(target)
    if model is None:
        console.print(Text(f"No {target.value} model trained yet: run meme-scanner model train"))
        raise typer.Exit(code=1)
    ConsoleRenderer(console).render((), evaluation_tables(model.evaluation))


@wallets_cli.command("trace", help="Read the early buyers of past winners and a same-month comparison sample")
def trace_wallets(*, verbose: Annotated[bool, typer.Option(help="Log progress")] = True) -> None:
    _configure_logging(verbose=verbose)
    settings = _settings()
    if not settings.helius_api_key:
        _required(HELIUS_KEY_VARIABLE, "your Helius API key")
    ConsoleRenderer(console).render(asyncio.run(_trace_wallets(settings)).lines(), ())


@wallets_cli.command("top", help="Rank wallets by how unlikely their early-buy record is to be luck")
def top_wallets(*, limit: Annotated[int, typer.Option(help="How many wallets to show")] = 25) -> None:
    scores = asyncio.run(_wallet_scores(_settings()))
    ConsoleRenderer(console).render((), (wallets_table(scores, limit),))


@wallets_cli.command("test", help="Pick wallets from earlier coins and judge them on later coins")
def test_wallets() -> None:
    ConsoleRenderer(console).render((), (backtest_table(asyncio.run(_wallet_backtest(_settings()))),))


@wallets_cli.command("profits", help="Read sampled wallets' complete positions in traced coins")
def collect_profits(*, verbose: Annotated[bool, typer.Option(help="Log progress")] = True) -> None:
    _configure_logging(verbose=verbose)
    settings = _settings()
    if not settings.helius_api_key:
        _required(HELIUS_KEY_VARIABLE, "your Helius API key")
    ConsoleRenderer(console).render(asyncio.run(_collect_profits(settings)).lines(), ())


@wallets_cli.command("profit-test", help="Check whether wallets that profited earlier keep profiting later")
def judge_profits(*, limit: Annotated[int, typer.Option(help="How many leaders to show")] = 20) -> None:
    ConsoleRenderer(console).render((), profit_tables(asyncio.run(_profit_test(_settings())), limit))


@wallets_cli.command(
    "history", help="Read ranked wallets' complete recent trading (Helius with its key, else the free node)"
)
def collect_history(*, verbose: Annotated[bool, typer.Option(help="Log progress")] = True) -> None:
    _configure_logging(verbose=verbose)
    read = asyncio.run(_collect_history(_settings()))
    console.print(Text(f"Read {read} wallets this run"))


@wallets_cli.command(
    "history-test", help="Compare complete recent profit of the best, random and worst wallets"
)
def judge_history() -> None:
    ConsoleRenderer(console).render((), (history_table(asyncio.run(_history_test(_settings()))),))


@wallets_cli.command("events", help="Read every trade in theme coins around each past theme event")
def collect_event_trades(
    *,
    theme: Annotated[str | None, typer.Option(help="Theme key or file")] = None,
    verbose: Annotated[bool, typer.Option(help="Log progress")] = True,
) -> None:
    _configure_logging(verbose=verbose)
    settings = _settings()
    if not settings.helius_api_key:
        _required(HELIUS_KEY_VARIABLE, "your Helius API key")
    chosen = _theme(theme, settings)
    ConsoleRenderer(console).render(asyncio.run(_collect_event_trades(settings, chosen)).lines(), ())


@wallets_cli.command("event-top", help="Rank wallets by how often they profited around past theme events")
def event_leaders(
    *,
    theme: Annotated[str | None, typer.Option(help="Theme key or file")] = None,
    limit: Annotated[int, typer.Option(help="How many wallets to show")] = 25,
) -> None:
    settings = _settings()
    scores = asyncio.run(_event_leaders(settings, _theme(theme, settings)))
    ConsoleRenderer(console).render((), (event_leaders_table(scores, limit),))


@wallets_cli.command(
    "event-test", help="Check whether wallets that profited on earlier events profit on later ones"
)
def event_test(*, theme: Annotated[str | None, typer.Option(help="Theme key or file")] = None) -> None:
    settings = _settings()
    result = asyncio.run(_event_test(settings, _theme(theme, settings)))
    ConsoleRenderer(console).render((), (event_test_table(result),))


@cli.command()
def history(
    address: Annotated[str, typer.Argument(help="Token contract address")],
    *,
    chain: Annotated[Chain, typer.Option(help="Chain the token lives on")] = Chain.SOLANA,
) -> None:
    found = asyncio.run(_timeline(_settings(), TokenRef(chain=chain, address=address)))
    if found is None:
        console.print(Text(f"No stored snapshots for {address}; run a scan first"))
        raise typer.Exit(code=1)
    token, snapshots = found
    ConsoleRenderer(console).render((), (timeline_table(token, snapshots),))


async def _watch(settings: Settings, theme: Theme, credentials: TelegramCredentials) -> None:
    stop = stop_on_signals()
    async with build_watch(settings, theme, credentials) as service:
        await service.run_until(stop)


@cli.command()
def watch(
    *, theme: ThemeOption = None, verbose: Annotated[bool, typer.Option(help="Log every cycle")] = False
) -> None:
    _configure_logging(verbose=verbose)
    settings = _settings()
    chosen = _theme(theme, settings)
    credentials = _credentials()
    console.print(Text(f"Watching {chosen.title} every {settings.watch.interval}; stop with Ctrl-C"))
    asyncio.run(_watch(settings, chosen, credentials))


async def _open(settings: Settings, position: Position) -> None:
    async with open_positions(settings) as book:
        await book.open(position, datetime.now(UTC))


async def _close(settings: Settings, token: TokenRef) -> bool:
    async with open_positions(settings) as book:
        return await book.close(token)


async def _list(settings: Settings) -> tuple[Position, ...]:
    async with open_positions(settings) as book:
        return await book.all()


@positions_cli.command("open")
def open_position(
    address: Annotated[str, typer.Argument(help="Token contract address")],
    *,
    entry: Annotated[float, typer.Option(help="Your entry price in USD")],
    chain: ChainOption = Chain.SOLANA,
    take_profit: Annotated[float, typer.Option(help="Alert at this multiple of entry")] = DEFAULT_TAKE_PROFIT,
    stop: Annotated[float, typer.Option(help="Alert at this multiple of entry")] = DEFAULT_STOP,
) -> None:
    position = Position(
        token=TokenRef(chain=chain, address=address),
        entry_price_usd=entry,
        take_profit_multiple=take_profit,
        stop_multiple=stop,
    )
    asyncio.run(_open(_settings(), position))
    ConsoleRenderer(console).render((), (positions_table((position,)),))


@positions_cli.command("close")
def close_position(
    address: Annotated[str, typer.Argument(help="Token contract address")],
    *,
    chain: ChainOption = Chain.SOLANA,
) -> None:
    closed = asyncio.run(_close(_settings(), TokenRef(chain=chain, address=address)))
    console.print(Text("Position closed" if closed else f"No open position for {address}"))
    if not closed:
        raise typer.Exit(code=1)


@positions_cli.command("list")
def list_positions() -> None:
    ConsoleRenderer(console).render((), (positions_table(asyncio.run(_list(_settings()))),))


async def _chats(bot: TelegramBot) -> tuple[TelegramChat, ...]:
    async with open_telegram_chats(bot) as chats:
        return await chats.recent()


async def _test(credentials: TelegramCredentials) -> None:
    async with open_telegram(credentials) as notifier:
        await notifier.send(TEST_MESSAGE)


@telegram_cli.command()
def chats() -> None:
    try:
        found = asyncio.run(_chats(_bot()))
    except NotifierError as error:
        console.print(Text(str(error)))
        raise typer.Exit(code=1) from error
    if not found:
        console.print(
            Text(
                "No chats yet: open your bot in Telegram, press Start, send any message, then run this again"
            )
        )
        raise typer.Exit(code=1)
    for chat in found:
        console.print(Text(f"{chat.chat_id}  {chat.label}"))


@telegram_cli.command()
def test() -> None:
    try:
        asyncio.run(_test(_credentials()))
    except NotifierError as error:
        console.print(Text(str(error)))
        raise typer.Exit(code=1) from error
    console.print(Text("Test alert sent"))


def main() -> None:
    load_dotenv(find_dotenv(ENV_FILE, usecwd=True), override=False)
    cli()


LiveOption = Annotated[
    bool,
    typer.Option(help=f"Trade real money from the wallet in {WALLET_KEY_VARIABLE}; paper trades without it"),
]


def _keypair(*, live: bool) -> Keypair | None:
    if not live:
        return None
    return Keypair.from_base58_string(_required(WALLET_KEY_VARIABLE, "the hot wallet's base58 private key"))


def _optional_credentials() -> TelegramCredentials | None:
    if os.environ.get(TELEGRAM_BOT_VARIABLE, "") != "" and os.environ.get(TELEGRAM_CHAT_VARIABLE, "") != "":
        return _credentials()
    return None


def stop_on_signals() -> asyncio.Event:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()

    def request_stop(_number: int, _frame: FrameType | None) -> None:
        loop.call_soon_threadsafe(stop.set)

    for signal_number in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(signal_number, stop.set)
        except NotImplementedError:
            logger.info(
                "this event loop has no signal handlers; stopping on %s through signal.signal", signal_number
            )
            signal.signal(signal_number, request_stop)
    return stop


async def _trade_buy(settings: Settings, theme: Theme, *, live: bool, order: tuple[str, str, float]) -> None:
    async with open_trade_desk(settings, theme, _keypair(live=live), _optional_credentials()) as desk:
        await desk.trader.buy(*order)


async def _trade_sell(settings: Settings, theme: Theme, *, live: bool, mint: str) -> None:
    async with open_trade_desk(settings, theme, _keypair(live=live), _optional_credentials()) as desk:
        await desk.trader.sell(mint)


async def _trade_run(
    settings: Settings, theme: Theme, *, live: bool, momentum_usd: float, launch_stream: bool
) -> None:
    stop = stop_on_signals()
    keypair, credentials = _keypair(live=live), _optional_credentials()
    async with open_trade_desk(
        settings, theme, keypair, credentials, momentum_usd, launch_stream=launch_stream
    ) as desk:
        await desk.run_until(stop)


async def _trade_fund(settings: Settings, theme: Theme, *, live: bool, usd: float) -> None:
    async with open_trade_desk(settings, theme, _keypair(live=live), _optional_credentials()) as desk:
        await desk.treasury.fund(usd)


async def _trade_sweep(settings: Settings, theme: Theme, *, live: bool) -> None:
    async with open_trade_desk(settings, theme, _keypair(live=live), _optional_credentials()) as desk:
        await desk.treasury.sweep()


async def _trade_park(settings: Settings, theme: Theme, *, live: bool, usd: float) -> None:
    async with open_trade_desk(settings, theme, _keypair(live=live), _optional_credentials()) as desk:
        await desk.treasury.park(usd)


async def _trade_unpark(settings: Settings, theme: Theme, *, live: bool) -> None:
    async with open_trade_desk(settings, theme, _keypair(live=live), _optional_credentials()) as desk:
        await desk.treasury.unpark()


async def _trade_basket(settings: Settings, theme: Theme, *, live: bool) -> None:
    stop = stop_on_signals()
    async with open_trade_desk(settings, theme, _keypair(live=live), _optional_credentials()) as desk:
        if desk.basket is None:
            raise ThemeWithoutBasketError(theme.key)
        await desk.basket.run_until(stop)


async def _trade_status(settings: Settings, theme: Theme, *, live: bool) -> None:
    plan = trade_plan(settings.trade, theme)
    async with open_trade_ledger(settings, live=live) as ledger:
        ConsoleRenderer(console).render((), trade_tables(await ledger.views(), await ledger.fills(), plan))


TRADE_ERRORS = (
    HttpGatewayError,
    NotHeldError,
    PriceImpactTooHighError,
    PriceUnavailableError,
    EmptyQuoteError,
    ThemeWithoutBasketError,
    LaunchStreamWithoutMomentumError,
    ParkAmountError,
    NotEnoughUsdcError,
)


def _trade(work: Coroutine[object, object, None]) -> None:
    _configure_logging(verbose=True)
    try:
        asyncio.run(work)
    except TRADE_ERRORS as error:
        console.print(Text(str(error)))
        raise typer.Exit(code=1) from error


@trade_cli.command(TradeCommand.BUY, help="Buy a coin with SOL through Jupiter and hand it to the trader")
def trade_buy(
    mint: Annotated[str, typer.Argument(help="Token address")],
    *,
    sol: Annotated[float, typer.Option(help="SOL to spend")],
    symbol: Annotated[str, typer.Option(help="Name to show in messages")] = "",
    theme: ThemeOption = None,
    live: LiveOption = False,
) -> None:
    settings = _settings()
    chosen = _theme(theme, settings)
    _trade(_trade_buy(settings, chosen, live=live, order=(mint, symbol or mint[:6], sol)))


@trade_cli.command(TradeCommand.SELL, help="Sell all of a held coin now")
def trade_sell(
    mint: Annotated[str, typer.Argument(help="Token address")],
    *,
    theme: ThemeOption = None,
    live: LiveOption = False,
) -> None:
    settings = _settings()
    _trade(_trade_sell(settings, _theme(theme, settings), live=live, mint=mint))


@trade_cli.command(TradeCommand.FUND, help="Swap USDC from the wallet into SOL")
def trade_fund(
    *,
    usd: Annotated[float, typer.Option(help="USDC to swap into SOL")],
    theme: ThemeOption = None,
    live: LiveOption = False,
) -> None:
    settings = _settings()
    _trade(_trade_fund(settings, _theme(theme, settings), live=live, usd=usd))


@trade_cli.command(TradeCommand.SWEEP, help="Swap every SOL above the fee reserve back to USDC")
def trade_sweep(*, theme: ThemeOption = None, live: LiveOption = False) -> None:
    settings = _settings()
    _trade(_trade_sweep(settings, _theme(theme, settings), live=live))


@trade_cli.command(
    TradeCommand.PARK, help="Deposit USDC into Jupiter Lend (jlUSDC) so idle money earns interest"
)
def trade_park(
    *,
    usd: Annotated[float, typer.Option(help="USDC to deposit")],
    theme: ThemeOption = None,
    live: LiveOption = False,
) -> None:
    settings = _settings()
    _trade(_trade_park(settings, _theme(theme, settings), live=live, usd=usd))


@trade_cli.command(TradeCommand.UNPARK, help="Withdraw every jlUSDC from Jupiter Lend back to USDC")
def trade_unpark(*, theme: ThemeOption = None, live: LiveOption = False) -> None:
    settings = _settings()
    _trade(_trade_unpark(settings, _theme(theme, settings), live=live))


@trade_cli.command(TradeCommand.BASKET, help="Fund and buy the theme's basket at each scheduled round")
def trade_basket(*, theme: ThemeOption = None, live: LiveOption = False) -> None:
    settings = _settings()
    _trade(_trade_basket(settings, _theme(theme, settings), live=live))


@trade_cli.command(TradeCommand.RUN, help="Watch held coins every 20 seconds and sell by the plan")
def trade_run(
    *,
    theme: ThemeOption = None,
    live: LiveOption = False,
    momentum_usd: Annotated[
        float,
        typer.Option(help="Also buy young theme launches on momentum with this many dollars each; 0 is off"),
    ] = 0.0,
    launch_stream: Annotated[
        bool,
        typer.Option(
            "--launch-stream/--no-launch-stream",
            help="Also react within seconds to themed pump.fun launches through live websocket streams",
        ),
    ] = False,
) -> None:
    settings = _settings()
    chosen = _theme(theme, settings)
    _trade(_trade_run(settings, chosen, live=live, momentum_usd=momentum_usd, launch_stream=launch_stream))


@trade_cli.command(TradeCommand.STATUS, help="Show held coins, their gain and every trade")
def trade_status(*, theme: ThemeOption = None, live: LiveOption = False) -> None:
    settings = _settings()
    asyncio.run(_trade_status(settings, _theme(theme, settings), live=live))
