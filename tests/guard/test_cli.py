lazy import json
lazy from pathlib import Path

lazy import pytest
lazy from typer.testing import CliRunner

lazy from meme_scanner.guard.cli import guard_cli
lazy from meme_scanner.guard.hook import HookName
lazy from meme_scanner.settings import HOME_VARIABLE

RUNNER = CliRunner()


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv(HOME_VARIABLE, str(tmp_path))
    return tmp_path


def test_the_guard_answers_a_hook_on_stdin_with_its_json_reply() -> None:
    hook = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": "uv run meme-scanner trade buy MINT --sol 1 --live"},
    }

    result = RUNNER.invoke(guard_cli, [HookName.GATE], input=json.dumps(hook))

    assert result.exit_code == 0
    assert json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_the_guard_prints_nothing_when_its_hook_has_no_reply() -> None:
    result = RUNNER.invoke(guard_cli, [HookName.PLAN], input=json.dumps({"hook_event_name": "Stop"}))

    assert result.exit_code == 0
    assert result.stdout == ""


def test_the_guard_rejects_input_that_is_not_hook_json() -> None:
    result = RUNNER.invoke(guard_cli, [HookName.GATE], input="not json")

    assert result.exit_code == 1
    assert "hook input" in result.stderr
    assert "Traceback" not in result.output
