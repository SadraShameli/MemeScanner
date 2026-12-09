lazy from abc import ABC, abstractmethod
lazy from collections.abc import Mapping
lazy from dataclasses import dataclass
lazy from datetime import datetime

lazy from meme_scanner.domain.alert import Alert
lazy from meme_scanner.domain.market import TokenRef
lazy from meme_scanner.domain.observation import TokenObservation
lazy from meme_scanner.domain.position import Position
lazy from meme_scanner.domain.theme import Theme
lazy from meme_scanner.domain.wallets import FollowedBuy
lazy from meme_scanner.registry import Discoverable
lazy from meme_scanner.settings import WatchSettings

DAY_BUCKET = "%Y-%m-%d"


@dataclass(frozen=True, slots=True)
class WatchContext:
    theme: Theme
    now: datetime
    current: Mapping[TokenRef, TokenObservation]
    previous: Mapping[TokenRef, TokenObservation] | None
    positions: tuple[Position, ...]
    followed_buys: tuple[FollowedBuy, ...] = ()

    @property
    def day(self) -> str:
        return self.now.strftime(DAY_BUCKET)

    def pairs(self) -> tuple[tuple[TokenObservation, TokenObservation], ...]:
        if self.previous is None:
            return ()
        return tuple(
            (before, self.current[ref]) for ref, before in self.previous.items() if ref in self.current
        )


class AlertDetector(ABC, Discoverable):
    def __init__(self, settings: WatchSettings) -> None:
        self._settings = settings

    @abstractmethod
    def detect(self, context: WatchContext) -> tuple[Alert, ...]: ...
