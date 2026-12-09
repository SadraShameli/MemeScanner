lazy import logging
lazy import re
lazy import shlex
lazy from collections.abc import Callable, Iterator
lazy from dataclasses import dataclass
lazy from functools import cache
lazy from pathlib import Path, PurePath

lazy from meme_scanner.commands import LIVE_FLAG, PROGRAM, TRADE_GROUP, CommandRisk, TradeCommand
lazy from meme_scanner.guard.processes import ProcessEntry, ProcessListError, ProcessTable

OPERATOR_CHARACTERS = "();<>|&\n"
SEPARATOR_CHARACTERS = frozenset(";&|\n()")
WORD_WHITESPACE = " \t\r"
FALLBACK_SEPARATORS = re.compile(r"[;&|\n()]")
HEREDOC_START = re.compile(r"(?<!<)<<(?!<)-?\s*['\"]?(\w+)['\"]?")
SHELL_FED = re.compile(r"(^|[\s;&|(/])(bash|sh|zsh|ssh)(\s|$)")
BRACKET_TRICK = re.compile(r"\[(\w)\]")
DATABASE_WRITE = re.compile(r"\b(delete|update|insert|drop|replace|alter|create|vacuum)\b", re.IGNORECASE)
SHELLS = frozenset({"bash", "sh", "zsh"})
REMOTE_SHELL = "ssh"
EVALUATOR = "eval"
SSH_VALUE_OPTIONS = frozenset("BbcDEeFIiJLlmOoPpQRSWw")
SHORT_OPTION_LENGTH = 2
SCRIPT_OPTION = "c"
OPTION_PREFIX = "-"
LONG_OPTION_PREFIX = "--"
KILL = "kill"
KILLERS = frozenset({KILL, "pkill", "killall"})
PATTERN_KILLERS = frozenset({"pkill", "killall"})
SIGNAL_PROBE = "-0"
SIGNAL_LISTS = frozenset({"-l", "-L"})
PROCESS_NUMBER = re.compile(r"-?\d+")
ALL_PROCESSES = -1
DATABASE_CLIENT = "sqlite3"
MAX_DEPTH = 3
TRADE_VERBS = frozenset(TradeCommand)

logger = logging.getLogger(__name__)

type Words = tuple[str, ...]


def _name(word: str) -> str:
    return PurePath(word).name


def _is_option(word: str) -> bool:
    return word.startswith(OPTION_PREFIX)


def _without_heredoc_bodies(command: str) -> str:
    kept: list[str] = []
    closing: str | None = None
    for line in command.split("\n"):
        if closing is not None:
            if line.strip() == closing:
                closing = None
            continue
        kept.append(line)
        opened = HEREDOC_START.search(line)
        if opened is not None and SHELL_FED.search(line[: opened.start()]) is None:
            closing = line[opened.start(1) : opened.end(1)]
    return "\n".join(kept)


def _segments(text: str) -> Iterator[Words]:
    lexer = shlex.shlex(text, posix=True, punctuation_chars=OPERATOR_CHARACTERS)
    lexer.whitespace = WORD_WHITESPACE
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        tokens = list(lexer)
    except ValueError:
        yield from (tuple(part.split()) for part in FALLBACK_SEPARATORS.sub("\n", text).split("\n"))
        return
    segment: list[str] = []
    for token in tokens:
        if set(token) <= SEPARATOR_CHARACTERS:
            yield tuple(segment)
            segment = []
        else:
            segment.append(token)
    yield tuple(segment)


def _trade_risks(words: Words) -> Iterator[CommandRisk]:
    for index in range(len(words) - 2):
        program, group, verb = words[index : index + 3]
        if _name(program) == PROGRAM and group == TRADE_GROUP and verb in TRADE_VERBS:
            live = LIVE_FLAG in words[index + 3 :]
            yield TradeCommand(verb).live_risk if live else CommandRisk.NONE


def _shell_script(arguments: Words) -> Iterator[str]:
    for index, argument in enumerate(arguments[:-1]):
        if _is_option(argument) and not argument.startswith(LONG_OPTION_PREFIX) and SCRIPT_OPTION in argument:
            yield arguments[index + 1]
            return


def _remote_command(arguments: Words) -> Iterator[str]:
    index = 0
    while index < len(arguments) and _is_option(arguments[index]):
        option = arguments[index]
        takes_value = len(option) == SHORT_OPTION_LENGTH and option[1] in SSH_VALUE_OPTIONS
        index += 2 if takes_value else 1
    remote = arguments[index + 1 :]
    if remote:
        yield " ".join(remote)


def _process_numbers(killer: str, arguments: Words) -> tuple[int, ...]:
    signal_first = killer == KILL and bool(arguments) and _is_option(arguments[0])
    numbered = arguments[1:] if signal_first and PROCESS_NUMBER.fullmatch(arguments[0]) else arguments
    return tuple(int(argument) for argument in numbered if PROCESS_NUMBER.fullmatch(argument))


def _reached(table: ProcessTable, number: int) -> tuple[ProcessEntry, ...]:
    return table.entries if number == ALL_PROCESSES else table.related_to(abs(number))


def _nested_commands(words: Words) -> Iterator[str]:
    for index, word in enumerate(words):
        rest = words[index + 1 :]
        if _name(word) in SHELLS:
            yield from _shell_script(rest)
        elif _name(word) == REMOTE_SHELL:
            yield from _remote_command(rest)
        elif word == EVALUATOR:
            yield " ".join(rest)


@dataclass(frozen=True, slots=True)
class CommandClassifier:
    live_database: Path
    processes: Callable[[], ProcessTable]

    def risks(self, command: str) -> frozenset[CommandRisk]:
        found = set(self._walk(command, cache(self.processes), depth=0))
        return frozenset(found - {CommandRisk.NONE})

    def _walk(
        self, command: str, processes: Callable[[], ProcessTable], *, depth: int
    ) -> Iterator[CommandRisk]:
        plain = BRACKET_TRICK.sub(r"\1", command)
        for words in _segments(_without_heredoc_bodies(plain)):
            yield from _trade_risks(words)
            yield self._kill_risk(words, processes)
            yield self._database_risk(words, plain)
            if depth < MAX_DEPTH:
                for nested in _nested_commands(words):
                    yield from self._walk(nested, processes, depth=depth + 1)

    def _kill_risk(self, words: Words, processes: Callable[[], ProcessTable]) -> CommandRisk:
        for index, word in enumerate(words):
            killer = _name(word)
            if killer in KILLERS:
                return self._targets_risk(killer, words[index + 1 :], processes)
        return CommandRisk.NONE

    def _targets_risk(
        self, killer: str, arguments: Words, processes: Callable[[], ProcessTable]
    ) -> CommandRisk:
        if SIGNAL_PROBE in arguments or SIGNAL_LISTS.intersection(arguments):
            return CommandRisk.NONE
        numbers = _process_numbers(killer, arguments)
        patterns = (
            [argument for argument in arguments if not _is_option(argument) and not argument.isdigit()]
            if killer in PATTERN_KILLERS
            else []
        )
        try:
            table = processes()
        except ProcessListError as error:
            logger.warning("treating %s as live because the process list failed: %s", killer, error)
            return CommandRisk.LIVE
        reached = (
            [entry for number in numbers for entry in _reached(table, number)]
            + [entry for pattern in patterns for entry in table.matching(pattern)]
            if numbers or patterns
            else list(table.entries)
        )
        return CommandRisk.LIVE if any(PROGRAM in entry.command for entry in reached) else CommandRisk.NONE

    def _database_risk(self, words: Words, command: str) -> CommandRisk:
        uses_client = any(_name(word) == DATABASE_CLIENT for word in words)
        names_book = any(_name(word) == self.live_database.name for word in words)
        if uses_client and names_book and DATABASE_WRITE.search(command):
            return CommandRisk.LIVE
        return CommandRisk.NONE
