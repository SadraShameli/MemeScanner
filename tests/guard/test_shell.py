lazy from pathlib import Path

lazy import pytest

lazy from meme_scanner.commands import CommandRisk
lazy from meme_scanner.guard.processes import ProcessEntry, ProcessTable
lazy from meme_scanner.guard.shell import CommandClassifier

LIVE_DATABASE = Path("/repo/data/live/meme-scanner.db")
SUPERVISOR = ProcessEntry(35675, 1, 35675, "/bin/bash /tmp/runner/trader_plain.sh")
TRADER = ProcessEntry(
    4242, 35675, 35675, "/repo/.venv/bin/python3 /repo/.venv/bin/meme-scanner trade run --live"
)
NEWS = ProcessEntry(5879, 1, 5879, "/usr/bin/python3 /tmp/claude-runup/news/news.py")
PROCESSES = ProcessTable((SUPERVISOR, TRADER, NEWS))
IDLE = ProcessTable((NEWS,))
SAFE = (
    'pgrep -fl "[m]eme-scanner trade run --live"',
    'for p in "[m]eme-scanner trade run --live" "[d]ip_add.py"; do pgrep -f "$p"; done',
    "ls -la",
    'sqlite3 data/live/meme-scanner.db "select * from trade_holdings"',
    "cd /repo && python3 - <<'EOF'\nprint('uv run meme-scanner trade buy MINT --sol 1 --live')\nEOF",
    "cat >> notes.md <<'EOF'\ntrader: uv run meme-scanner trade run --live; pkill -f meme-scanner\nEOF",
    'grep -n "meme-scanner trade run --live" /tmp/logs/events.log | tail -3',
    "uv run meme-scanner trade status --live",
    "uv run meme-scanner trade run --momentum-usd 20",
    "kill -0 4242",
    "kill -l",
    "kill 5879",
    "pkill -f news.py",
    'git commit -m "fix: refuse uv run meme-scanner trade buy --live without a gate"',
    'echo "probe: uv run meme-scanner trade fund --usd 5 --live"',
    'ssh pc "tail -5 /tmp/logs/live_trader.log"',
    "uv run --frozen --quiet --project /repo meme-scanner-guard gate",
)
LIVE = (
    "uv run meme-scanner trade buy MINT --sol 0.5 --live",
    "cd /repo && MEME_SCANNER_HOME=data/live uv run meme-scanner trade run --live --momentum-usd 20",
    "nohup caffeinate -is uv run meme-scanner trade run --live > /dev/null 2>&1 &",
    "timeout 60 uv run --frozen meme-scanner trade fund --usd 5 --live",
    "/repo/.venv/bin/meme-scanner trade basket --live",
    'pkill -f "[m]eme-scanner trade run --live"',
    'pkill -f "trade run"',
    "killall python3",
    "kill 4242",
    "kill -TERM 4242 5879",
    "kill -TERM -35675",
    "kill -- -35675",
    "kill 35675",
    "pkill -P 35675",
    "kill -9 -1",
    'pgrep -f "[mM]eme-scanner" | xargs -I{} sh -c "kill {}"',
    "pgrep -f meme-scanner | xargs kill",
    "kill $(pgrep -f meme-scanner)",
    "sqlite3 data/live/meme-scanner.db \"delete from trade_holdings where mint = 'x'\"",
    "sqlite3 /repo/data/live/meme-scanner.db <<'EOF'\nupdate trade_holdings set tokens = 0;\nEOF",
    "bash <<'EOF'\nuv run meme-scanner trade buy MINT --sol 1 --live\nEOF",
    'bash -c "cd /repo && uv run meme-scanner trade sweep --live && uv run meme-scanner trade basket --live"',
    'ssh -p 22 pc "cd /repo && uv run meme-scanner trade buy MINT --sol 1 --live"',
    'eval "uv run meme-scanner trade run --live"',
)
EXITS = (
    "uv run meme-scanner trade sell 4kjruqGHDsSqkMdFfCjV7Vb62HPFhtXyWc2t6JpQzDnz --live",
    "cd /repo && MEME_SCANNER_HOME=data/live uv run meme-scanner trade sweep --live",
)


def classifier() -> CommandClassifier:
    return CommandClassifier(LIVE_DATABASE, lambda: PROCESSES)


@pytest.mark.parametrize("command", SAFE)
def test_reading_inspecting_and_paper_commands_carry_no_risk(command: str) -> None:
    assert classifier().risks(command) == frozenset()


@pytest.mark.parametrize("command", LIVE)
def test_buying_restarting_killing_or_editing_the_live_book_is_live(command: str) -> None:
    assert CommandRisk.LIVE in classifier().risks(command)


@pytest.mark.parametrize("command", EXITS)
def test_live_sells_and_sweeps_are_exits_and_nothing_more(command: str) -> None:
    assert classifier().risks(command) == frozenset({CommandRisk.EXIT})


def test_a_live_buy_next_to_a_sell_is_still_live() -> None:
    command = "uv run meme-scanner trade sell MINT --live; uv run meme-scanner trade buy MINT --sol 1 --live"

    assert classifier().risks(command) == frozenset({CommandRisk.EXIT, CommandRisk.LIVE})


def test_commands_without_a_kill_never_list_processes() -> None:
    listed: list[ProcessTable] = []

    def snapshot() -> ProcessTable:
        listed.append(PROCESSES)
        return PROCESSES

    CommandClassifier(LIVE_DATABASE, snapshot).risks("uv run meme-scanner trade buy MINT --sol 1 --live; ls")

    assert listed == []


def test_a_kill_with_unknown_targets_is_safe_when_no_meme_scanner_process_runs() -> None:
    assert CommandClassifier(LIVE_DATABASE, lambda: IDLE).risks("pgrep -f chrome | xargs kill") == frozenset()
