lazy from dataclasses import dataclass
lazy from datetime import datetime
lazy from enum import StrEnum

lazy from meme_scanner.domain.candles import SECONDS_PER_DAY, StudySubject


class CatalystKind(StrEnum):
    SCHEDULED_HYPE = "scheduled_hype"
    SURPRISE_HYPE = "surprise_hype"
    NEGATIVE_SURPRISE = "negative_surprise"

    @property
    def label(self) -> str:
        match self:
            case CatalystKind.SCHEDULED_HYPE:
                return "Scheduled hype (announced in advance, like a release)"
            case CatalystKind.SURPRISE_HYPE:
                return "Surprise hype (dropped without warning)"
            case CatalystKind.NEGATIVE_SURPRISE:
                return "Negative surprise (delay or bad news)"


@dataclass(frozen=True, slots=True)
class Catalyst:
    key: str
    title: str
    instant: datetime
    kind: CatalystKind
    subjects: tuple[StudySubject, ...] = ()

    @property
    def is_analog(self) -> bool:
        return bool(self.subjects)

    @property
    def day_index(self) -> int:
        return int(self.instant.timestamp()) // SECONDS_PER_DAY

    def has_settled(self, now: datetime, settle_days: int) -> bool:
        return self.day_index <= int(now.timestamp()) // SECONDS_PER_DAY - settle_days
