lazy import json
lazy import os
lazy from collections.abc import Mapping
lazy from datetime import UTC, datetime, timedelta
lazy from pathlib import Path

lazy import pytest

lazy from meme_scanner.domain.trading import Holding, TradeFill, TradeSide
lazy from meme_scanner.guard.hook import (
    GuardContext,
    GuardHook,
    HookName,
    HookPayload,
    HookReply,
    PermissionDecision,
    StopDecision,
)
lazy from meme_scanner.guard.hooks import HOOK_TYPES
lazy from meme_scanner.guard.processes import ProcessEntry, ProcessTable
lazy from meme_scanner.settings import GuardSettings, Settings
lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.trades import StoredTradeBook

PROCESSES = ProcessTable((ProcessEntry(4242, 35675, 35675, "/repo/.venv/bin/meme-scanner trade run --live"),))
LIVE_BUY = "uv run meme-scanner trade buy MINT --sol 0.5 --live"
LIVE_SELL = "uv run meme-scanner trade sell MINT --live"
SECTIONS = GuardSettings().gate_sections
SKILLS = ("backtesting-frameworks", "scientific-critical-thinking", "pre-mortem", "strategy-red-team")


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    source = tmp_path / "src"
    source.mkdir()
    home = tmp_path / "data"
    home.mkdir()
    return Settings(home=home, guard=GuardSettings(watched_directory=source))


def hooks(settings: Settings) -> Mapping[HookName, GuardHook]:
    context = GuardContext(settings=settings, processes=lambda: PROCESSES)
    return {hook.name: hook for hook in (kind(context) for kind in HOOK_TYPES)}


def payload(**fields: object) -> HookPayload:
    return HookPayload.parse(json.dumps(fields))


def bash(command: str) -> HookPayload:
    return payload(hook_event_name="PreToolUse", tool_name="Bash", tool_input={"command": command})


def stop() -> HookPayload:
    return payload(hook_event_name="Stop", stop_hook_active=False)


def age(path: Path, by: timedelta) -> None:
    stamp = (datetime.now(UTC) - by).timestamp()
    os.utime(path, (stamp, stamp))


def write(path: Path, text: str, *, old: timedelta = timedelta()) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    age(path, old)


def write_gate(settings: Settings, sections: tuple[str, ...], *, old: timedelta = timedelta()) -> None:
    write(settings.gate_file, "".join(f"## {section}\nwritten\n\n" for section in sections), old=old)


async def record_live_fill(settings: Settings, at: datetime) -> None:
    holding = Holding("Mint", "GTA6", 6, 1_000, 0.5, 0.01, at, took_profit=False, live=True)
    fill = TradeFill(at, "Mint", "GTA6", TradeSide.BUY, 0.5, 1_000, None, "signature", live=True)
    async with Database.open(settings.live_database) as database:
        await StoredTradeBook(database, live=True).record(fill, holding)


def denial(reply: HookReply | None) -> str:
    assert reply is not None
    assert reply.hook_specific_output is not None
    assert reply.hook_specific_output.permission_decision is PermissionDecision.DENY
    return reply.hook_specific_output.permission_decision_reason or ""


def context(reply: HookReply | None) -> str:
    assert reply is not None
    assert reply.hook_specific_output is not None
    assert reply.hook_specific_output.permission_decision is None
    return reply.hook_specific_output.additional_context or ""


def block(reply: HookReply | None) -> str:
    assert reply is not None
    assert reply.decision is StopDecision.BLOCK
    return reply.reason or ""


def test_every_hook_name_is_answered_by_exactly_one_hook(settings: Settings) -> None:
    context = GuardContext(settings=settings, processes=lambda: PROCESSES)

    assert sorted(kind(context).name for kind in HOOK_TYPES) == sorted(HookName)


async def test_a_tool_other_than_bash_is_not_judged(settings: Settings) -> None:
    edit = payload(hook_event_name="PreToolUse", tool_name="Edit", tool_input={"file_path": "x"})

    assert await hooks(settings)[HookName.GATE].reply(edit) is None


async def test_a_safe_command_passes_without_a_reply_or_a_mark(settings: Settings) -> None:
    assert await hooks(settings)[HookName.GATE].reply(bash("ls -la")) is None
    assert not settings.live_marker.exists()


async def test_a_live_buy_without_a_gate_file_is_denied_with_the_steps_to_take(settings: Settings) -> None:
    reason = denial(await hooks(settings)[HookName.GATE].reply(bash(LIVE_BUY)))

    assert "does not exist" in reason
    assert all(skill in reason for skill in SKILLS)
    assert all(f"## {section}" in reason for section in SECTIONS)
    assert not settings.live_marker.exists()


async def test_a_stale_gate_file_is_denied(settings: Settings) -> None:
    write_gate(settings, SECTIONS, old=timedelta(hours=2))

    assert "minutes old" in denial(await hooks(settings)[HookName.GATE].reply(bash(LIVE_BUY)))


async def test_a_gate_file_missing_sections_is_denied_naming_them(settings: Settings) -> None:
    write_gate(settings, SECTIONS[:1])

    reason = denial(await hooks(settings)[HookName.GATE].reply(bash(LIVE_BUY)))

    assert f"is missing {', '.join(f'## {section}' for section in SECTIONS[1:])}" in reason


async def test_a_complete_fresh_gate_lets_a_live_command_through_and_marks_the_plan(
    settings: Settings,
) -> None:
    write_gate(settings, SECTIONS)

    assert "Gate passed" in context(await hooks(settings)[HookName.GATE].reply(bash(LIVE_BUY)))
    assert settings.live_marker.exists()


async def test_an_emergency_sell_skips_the_gate_and_marks_the_plan(settings: Settings) -> None:
    assert "emergency" in context(await hooks(settings)[HookName.GATE].reply(bash(LIVE_SELL)))
    assert settings.live_marker.exists()


async def test_a_machine_without_a_live_book_is_never_blocked(settings: Settings) -> None:
    write(settings.guard.watched_directory / "settings.py", "changed")

    assert await hooks(settings)[HookName.PLAN].reply(stop()) is None


def stamped(moment: datetime) -> str:
    return f"# GTA VI meme coin plan\n\nLast updated {moment:%a %d %b %Y, %H:%M} UTC ({moment:%H:%M}).\n"


async def test_a_plan_stamped_ahead_of_the_clock_blocks_the_stop(settings: Settings) -> None:
    await record_live_fill(settings, datetime.now(UTC) - timedelta(hours=3))
    ahead = datetime.now(UTC) + timedelta(minutes=10)
    write(settings.plan_file, stamped(ahead))

    reason = block(await hooks(settings)[HookName.PLAN].reply(stop()))

    assert f"{ahead:%H:%M} UTC" in reason
    assert "date -u" in reason


async def test_a_plan_stamped_with_the_current_minute_lets_the_stop_through(settings: Settings) -> None:
    await record_live_fill(settings, datetime.now(UTC) - timedelta(hours=3))
    write(settings.plan_file, stamped(datetime.now(UTC)))

    assert await hooks(settings)[HookName.PLAN].reply(stop()) is None


async def test_a_plan_stamped_with_an_impossible_date_blocks_the_stop(settings: Settings) -> None:
    await record_live_fill(settings, datetime.now(UTC) - timedelta(hours=3))
    write(settings.plan_file, "Last updated Sun 31 Nox 2026, 10:00 UTC (11:00).\n")

    assert "date -u" in block(await hooks(settings)[HookName.PLAN].reply(stop()))


async def test_a_live_trade_after_the_plan_blocks_the_stop(settings: Settings) -> None:
    traded = datetime.now(UTC) - timedelta(minutes=5)
    await record_live_fill(settings, traded)
    write(settings.plan_file, "plan", old=timedelta(hours=1))

    assert f"a live trade at {traded:%H:%M:%S} UTC" in block(
        await hooks(settings)[HookName.PLAN].reply(stop())
    )


async def test_a_plan_written_after_every_change_lets_the_stop_through(settings: Settings) -> None:
    await record_live_fill(settings, datetime.now(UTC) - timedelta(hours=2))
    write(settings.guard.watched_directory / "settings.py", "settings", old=timedelta(hours=2))
    write(settings.plan_file, "plan")

    assert await hooks(settings)[HookName.PLAN].reply(stop()) is None


async def test_a_changed_trading_source_file_blocks_the_stop(settings: Settings) -> None:
    await record_live_fill(settings, datetime.now(UTC) - timedelta(hours=3))
    write(settings.plan_file, "plan", old=timedelta(hours=1))
    write(settings.guard.watched_directory / "themes" / "gta6.json", "{}")

    assert "themes/gta6.json changed at" in block(await hooks(settings)[HookName.PLAN].reply(stop()))


async def test_compiled_caches_do_not_count_as_trading_changes(settings: Settings) -> None:
    await record_live_fill(settings, datetime.now(UTC) - timedelta(hours=3))
    write(settings.plan_file, "plan", old=timedelta(hours=1))
    write(settings.guard.watched_directory / "__pycache__" / "settings.cpython-315.pyc", "bytes")

    assert await hooks(settings)[HookName.PLAN].reply(stop()) is None


async def test_a_live_command_since_the_plan_blocks_the_stop(settings: Settings) -> None:
    await record_live_fill(settings, datetime.now(UTC) - timedelta(hours=3))
    write(settings.plan_file, "plan", old=timedelta(hours=1))
    settings.live_marker.touch()

    assert "a live command ran at" in block(await hooks(settings)[HookName.PLAN].reply(stop()))


async def test_a_missing_plan_blocks_while_this_machine_trades_live(settings: Settings) -> None:
    await record_live_fill(settings, datetime.now(UTC) - timedelta(hours=3))

    assert "does not exist" in block(await hooks(settings)[HookName.PLAN].reply(stop()))


async def test_an_unreadable_live_book_is_reported_instead_of_passing_silently(settings: Settings) -> None:
    write(settings.live_database, "not a database")
    write(settings.plan_file, "plan")

    reply = await hooks(settings)[HookName.PLAN].reply(stop())

    assert reply is not None
    assert reply.decision is None
    assert "could not read" in (reply.system_message or "")


async def test_every_prompt_gets_the_trading_checklist(settings: Settings) -> None:
    prompt = payload(hook_event_name="UserPromptSubmit", prompt="status?")

    reply = await hooks(settings)[HookName.CHECKLIST].reply(prompt)

    assert reply is not None
    assert reply.hook_specific_output is not None
    checklist = reply.hook_specific_output.additional_context or ""
    assert all(skill in checklist for skill in (*SKILLS, "ecc:santa-method"))
    assert "data/gate.md" in checklist
    assert "data/plan.md" in checklist
    assert "every liquid GTA coin" in checklist
    assert "with a single reviewer, never two" in checklist
    assert "shares the live Mac's public address" in checklist
    assert "The owner's standing orders" in checklist
    assert "the only goal is more money" in checklist
    assert "Never buy or sell without the owner's yes" in checklist
    assert "trade fund, park and unpark" in checklist
    assert "lesson 25" in checklist
    assert "do not ask questions" not in checklist
    assert "include selling now" in checklist
    assert "lesson 24" in checklist
