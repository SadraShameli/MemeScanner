lazy import asyncio
lazy import signal
lazy from pathlib import Path
lazy from types import FrameType

lazy import pytest
lazy from typer.testing import CliRunner

lazy from meme_scanner.cli import cli, stop_on_signals
lazy from meme_scanner.commands import LIVE_FLAG, TRADE_GROUP, TradeCommand
lazy from meme_scanner.settings import (
    BIRDEYE_KEY_VARIABLE,
    DATABASE_FILE,
    DEFAULT_HOME,
    HOME_VARIABLE,
    TELEGRAM_BOT_VARIABLE,
)

RUNNER = CliRunner()


TEST_BIRDEYE_KEY = "test-birdeye-key"


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv(HOME_VARIABLE, str(tmp_path))
    monkeypatch.setenv(BIRDEYE_KEY_VARIABLE, TEST_BIRDEYE_KEY)
    return tmp_path


def test_commands_still_run_without_the_birdeye_key(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(BIRDEYE_KEY_VARIABLE)
    result = RUNNER.invoke(cli, ["position", "list"])
    assert result.exit_code == 0
    assert (home / DATABASE_FILE).exists()


def test_release_shows_the_bundled_theme_from_any_directory(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(home)
    result = RUNNER.invoke(cli, ["release"])
    assert result.exit_code == 0
    assert "Amsterdam" in result.output


@pytest.mark.usefixtures("home")
def test_an_unknown_theme_exits_cleanly_with_a_message() -> None:
    result = RUNNER.invoke(cli, ["release", "--theme", "no-such-theme"])
    assert result.exit_code == 1
    assert "no-such-theme.json is invalid: file not found" in result.output.replace("\n", "")
    assert "Traceback" not in result.output


def test_history_without_snapshots_exits_and_keeps_the_archive_in_the_home_folder(home: Path) -> None:
    result = RUNNER.invoke(cli, ["history", "UnknownMint", "--chain", "base"])
    assert result.exit_code == 1
    assert "No stored snapshots" in result.output
    assert (home / DATABASE_FILE).exists()


@pytest.mark.usefixtures("home")
def test_positions_can_be_opened_listed_and_closed() -> None:
    opened = RUNNER.invoke(cli, ["position", "open", "HeldMint", "--entry", "0.001", "--take-profit", "3"])
    listed = RUNNER.invoke(cli, ["position", "list"])
    closed = RUNNER.invoke(cli, ["position", "close", "HeldMint"])
    again = RUNNER.invoke(cli, ["position", "close", "HeldMint"])

    assert opened.exit_code == 0
    assert "HeldMint" in listed.output
    assert closed.exit_code == 0
    assert again.exit_code == 1


@pytest.mark.usefixtures("home")
def test_telegram_commands_explain_a_missing_bot_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(TELEGRAM_BOT_VARIABLE, raising=False)
    result = RUNNER.invoke(cli, ["telegram", "chats"])
    assert result.exit_code == 1
    assert TELEGRAM_BOT_VARIABLE in result.output.replace("\n", "")


def test_without_a_home_variable_everything_stays_in_the_repositorys_data_folder() -> None:
    assert Path(__file__).resolve().parents[1] / "data" == DEFAULT_HOME


async def test_stop_signals_fall_back_to_signal_handlers_where_the_loop_has_none(
    monkeypatch: pytest.MonkeyPatch,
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
    stop = stop_on_signals()
    handler = installed[signal.SIGTERM]
    assert callable(handler)
    frame: FrameType | None = None
    handler(signal.SIGTERM, frame)
    await asyncio.sleep(0)

    assert sorted(installed) == sorted((signal.SIGINT, signal.SIGTERM))
    assert stop.is_set()


@pytest.mark.usefixtures("home")
def test_the_launch_stream_is_refused_without_momentum_buying() -> None:
    result = RUNNER.invoke(cli, ["trade", "run", "--launch-stream"])

    assert result.exit_code == 1
    assert "--momentum-usd" in result.output.replace("\n", "")
    assert "Traceback" not in result.output


@pytest.mark.usefixtures("home")
@pytest.mark.parametrize("command", tuple(TradeCommand))
def test_every_trade_command_is_on_the_cli_with_the_live_flag(command: TradeCommand) -> None:
    result = RUNNER.invoke(cli, [TRADE_GROUP, command, "--help"])

    assert result.exit_code == 0
    assert LIVE_FLAG in result.output
