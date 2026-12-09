lazy import re
lazy from collections.abc import Iterator
lazy from datetime import UTC, datetime, timedelta
lazy from pathlib import Path
lazy from typing import override

lazy from sqlalchemy.exc import DBAPIError

lazy from meme_scanner.commands import CommandRisk
lazy from meme_scanner.guard.hook import GuardHook, HookEvent, HookName, HookPayload, HookReply
lazy from meme_scanner.guard.shell import CommandClassifier
lazy from meme_scanner.settings import PROJECT_ROOT
lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.trades import StoredTradeBook

SECTION_PREFIX = "## "
CACHE_DIRECTORY = "__pycache__"
MINUTE = timedelta(minutes=1)
MAX_LISTED_CHANGES = 3
PLAN_STAMP = re.compile(r"Last updated \w{3} (\d{1,2} \w{3} \d{4}, \d{2}:\d{2}) UTC")
STAMP_FORMAT = "%d %b %Y, %H:%M"
SKILLS = (
    "pre-mortem, strategy-red-team, backtesting-frameworks with scientific-critical-thinking "
    "(the fresh-data test) and ecc:santa-method"
)


def display(path: Path) -> str:
    return str(path.relative_to(PROJECT_ROOT)) if path.is_relative_to(PROJECT_ROOT) else str(path)


def modified(path: Path) -> datetime:
    return datetime.fromtimestamp(path.stat().st_mtime, UTC)


def clock(moment: datetime) -> str:
    return f"{moment:%H:%M:%S} UTC"


class PlanGuard(GuardHook):
    @property
    @override
    def name(self) -> HookName:
        return HookName.PLAN

    @override
    async def reply(self, payload: HookPayload) -> HookReply | None:
        settings = self._context.settings
        if not settings.live_database.is_file():
            return None
        changes: list[str] = []
        warning: str | None = None
        try:
            traded = await self._latest_trade()
        except DBAPIError as error:
            traded = None
            warning = f"plan guard could not read {display(settings.live_database)}: {error.orig}"
        if not settings.plan_file.is_file():
            return HookReply.block(
                f"{display(settings.plan_file)} does not exist while this machine trades live. "
                "Write it now (money in, holdings, rules in force, processes), then finish.",
                warning=warning,
            )
        stamp_problem = self._stamp_problem()
        if stamp_problem is not None:
            return HookReply.block(
                f"{display(settings.plan_file)} {stamp_problem}. Take the time from date -u (lesson 14), "
                "correct the Last updated line, then finish.",
                warning=warning,
            )
        plan = modified(settings.plan_file)
        if traded is not None and traded > plan:
            changes.append(f"a live trade at {clock(traded)}")
        changes.extend(self._file_changes(plan))
        if changes:
            plan_name = display(settings.plan_file)
            return HookReply.block(
                f"{plan_name} is older than the live trading state: {'; '.join(changes)}. "
                f"Update {plan_name} now (what changed, why, the evidence, money affected), then finish.",
                warning=warning,
            )
        return HookReply.warning(warning) if warning is not None else None

    def _stamp_problem(self) -> str | None:
        settings = self._context.settings
        found = PLAN_STAMP.search(settings.plan_file.read_text(encoding="utf-8"))
        if found is None:
            return None
        written = found.string[found.start(1) : found.end(1)]
        try:
            stamp = datetime.strptime(written, STAMP_FORMAT).replace(tzinfo=UTC)
        except ValueError:
            return f"says it was last updated at {written} UTC, which is not a real date"
        now = datetime.now(UTC)
        if stamp > now + settings.guard.plan_clock_tolerance:
            return (
                f"says it was last updated at {stamp:%a %d %b, %H:%M} UTC, ahead of the clock ({clock(now)})"
            )
        return None

    async def _latest_trade(self) -> datetime | None:
        async with Database.read_only(self._context.settings.live_database) as database:
            fills = await StoredTradeBook(database, live=True).fills()
        return max((fill.at for fill in fills), default=None)

    def _file_changes(self, plan: datetime) -> Iterator[str]:
        settings = self._context.settings
        marker = settings.live_marker
        if marker.is_file() and modified(marker) > plan:
            yield f"a live command ran at {clock(modified(marker))}"
        watched = settings.guard.watched_directory
        sources = (
            (modified(path), path)
            for path in watched.rglob("*")
            if path.is_file()
            and path.suffix in settings.guard.watched_suffixes
            and CACHE_DIRECTORY not in path.parts
        )
        newer = sorted(((changed, path) for changed, path in sources if changed > plan), reverse=True)
        for changed, path in newer[:MAX_LISTED_CHANGES]:
            yield f"{path.relative_to(watched)} changed at {clock(changed)}"


class LiveGate(GuardHook):
    @property
    @override
    def name(self) -> HookName:
        return HookName.GATE

    @override
    async def reply(self, payload: HookPayload) -> HookReply | None:
        command = payload.shell_command
        if command is None:
            return None
        settings = self._context.settings
        risks = CommandClassifier(settings.live_database, self._context.processes).risks(command)
        if not risks:
            return None
        plan = display(settings.plan_file)
        if CommandRisk.LIVE not in risks:
            self._mark()
            return HookReply.context(
                HookEvent.PRE_TOOL_USE,
                "Live exit: allowed without the gate so emergency sells are never delayed. "
                f"Report what was sold and why, then update {plan} in this turn.",
            )
        problem = self._gate_problem()
        if problem is not None:
            return HookReply.deny(self._denial(problem))
        self._mark()
        return HookReply.context(
            HookEvent.PRE_TOOL_USE,
            "Gate passed. Watch the first minutes of live behaviour, compare them with the Next minute "
            f"section of {display(settings.gate_file)}, and update {plan} in this turn.",
        )

    def _headings(self) -> tuple[str, ...]:
        return tuple(f"{SECTION_PREFIX}{section}" for section in self._context.settings.guard.gate_sections)

    def _gate_problem(self) -> str | None:
        settings = self._context.settings
        gate = settings.gate_file
        if not gate.is_file():
            return f"{display(gate)} does not exist"
        age = datetime.now(UTC) - modified(gate)
        limit = settings.guard.gate_max_age
        if age > limit:
            return f"{display(gate)} is {age // MINUTE} minutes old (limit {limit // MINUTE})"
        text = gate.read_text(encoding="utf-8")
        missing = [heading for heading in self._headings() if heading not in text]
        if missing:
            return f"{display(gate)} is missing {', '.join(missing)}"
        return None

    def _denial(self, problem: str) -> str:
        return (
            f"Live trading change blocked: {problem}. First run the skills {SKILLS}, then write "
            f"{display(self._context.settings.gate_file)} with the sections {', '.join(self._headings())} "
            "(what changes, what it buys or sells in the next minute, the pre-mortem risks, the red-team "
            "assumptions, the fresh-data test result, the santa-method verdict, the lessons it touches). "
            "Then retry."
        )

    def _mark(self) -> None:
        marker = self._context.settings.live_marker
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.touch()


class Checklist(GuardHook):
    @property
    @override
    def name(self) -> HookName:
        return HookName.CHECKLIST

    @override
    async def reply(self, payload: HookPayload) -> HookReply | None:
        settings = self._context.settings
        return HookReply.context(
            HookEvent.USER_PROMPT_SUBMIT,
            "MemeScanner trading rules (hook, every turn): "
            "1. Research or backtest: use the backtesting-frameworks and scientific-critical-thinking skills "
            "(full unbiased feeds, a time grid, real costs, both halves, a small-sample warning). "
            "2. Before any live change (a buy, a sell rule, a restart, a new process, a database edit): run "
            "pre-mortem and strategy-red-team, test on fresh data, list what it touches in the next minute, "
            "review it with ecc:santa-method with a single reviewer, never two (a cheaper one for a "
            f"small change), and write {display(settings.gate_file)}; the gate hook refuses live commands "
            "without it. "
            "Emergency exits (trade sell or sweep with --live) skip the gate. "
            "3. After any decision, trade, rule or process change: update "
            f"{display(settings.plan_file)} in the same turn; the Stop hook blocks otherwise. "
            "4. Coins by mint, never by symbol. 5. Heavy data pulls on the PC, never on the live Mac, "
            "and paced (one request per 1.2 s or slower): the PC shares the live Mac's public address "
            "and Jupiter limit. "
            "6. Report losses plainly and own the share caused by mistakes. "
            "7. Take every time from date -u. "
            "8. Before any hold, buy or sell judgment, compare our coins with every liquid GTA coin, "
            "not only the ones we hold (lesson 13). "
            "9. The owner's standing orders: the only goal is more money, from meme coins. Never stay with a "
            "losing plan once new information arrives: test the new idea at once. Never buy or sell without "
            "the owner's yes (owner's order, Wed 18 Nov 2026; lesson 25): coin buys and sells, trade fund, "
            "park and unpark, and emergency exits until the owner allows them. Bring each trade with the "
            "coin's mint, the amount, the expected result and selling now, then wait; while the owner "
            f"sleeps, leave the proposal in {display(settings.plan_file)} and do not trade. "
            "Research, tests and monitoring go on without asking. Explicit owner decisions recorded there "
            "stand until genuinely new evidence appears. "
            "10. When recommending a time to sell, always include selling now, with its expected result, "
            "beside the other options (lesson 24). Rules and lessons: .claude/CLAUDE.md.",
        )


HOOK_TYPES = GuardHook.concrete_types()
