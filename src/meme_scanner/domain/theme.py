lazy from dataclasses import dataclass
lazy from datetime import datetime

lazy from unidecode import unidecode

lazy from meme_scanner.domain.basket import Basket
lazy from meme_scanner.domain.catalyst import Catalyst, CatalystKind
lazy from meme_scanner.domain.market import TokenRef
lazy from meme_scanner.domain.official import OfficialPresence
lazy from meme_scanner.domain.release import ReleaseSchedule

PREFIX_MARKER = "*"
WORD_BREAK = " "


def words(raw: str) -> tuple[str, ...]:
    transliterated = unidecode(raw).lower()
    return tuple("".join(c if c.isalnum() else WORD_BREAK for c in transliterated).split())


@dataclass(frozen=True, slots=True)
class Keyword:
    words: tuple[str, ...]
    prefix: bool

    @classmethod
    def parse(cls, raw: str) -> Keyword:
        return cls(words=words(raw.removesuffix(PREFIX_MARKER)), prefix=raw.endswith(PREFIX_MARKER))

    def found_in(self, text: tuple[str, ...]) -> bool:
        size = len(self.words)
        if size == 0:
            return False
        return any(self._at(text[start : start + size]) for start in range(len(text) - size + 1))

    def _at(self, window: tuple[str, ...]) -> bool:
        *leading, last = self.words
        if list(window[:-1]) != leading:
            return False
        return window[-1].startswith(last) if self.prefix else window[-1] == last


class ThemeMatcher:
    def __init__(self, include: tuple[str, ...], exclude: tuple[str, ...]) -> None:
        self._include = tuple(Keyword.parse(k) for k in include)
        self._exclude = tuple(Keyword.parse(k) for k in exclude)

    def matches(self, name: str, symbol: str) -> bool:
        text = words(f"{name} {symbol}")
        if any(k.found_in(text) for k in self._exclude):
            return False
        return any(k.found_in(text) for k in self._include)


@dataclass(frozen=True, slots=True)
class Theme:
    key: str
    title: str
    queries: tuple[str, ...]
    include: tuple[str, ...]
    exclude: tuple[str, ...]
    official: OfficialPresence
    pinned: tuple[TokenRef, ...]
    release: ReleaseSchedule | None
    catalysts: tuple[Catalyst, ...]
    basket: Basket | None = None

    def matcher(self) -> ThemeMatcher:
        return ThemeMatcher(self.include, self.exclude)

    def timeline(self) -> tuple[Catalyst, ...]:
        events = list(self.catalysts)
        if self.release is not None:
            events.append(
                Catalyst(
                    key="release",
                    title=self.release.title,
                    instant=self.release.reference_unlock.instant,
                    kind=CatalystKind.SCHEDULED_HYPE,
                )
            )
        return tuple(sorted(events, key=lambda c: c.instant))

    def settled(self, now: datetime, settle_days: int) -> tuple[Catalyst, ...]:
        return tuple(c for c in self.timeline() if c.has_settled(now, settle_days))
