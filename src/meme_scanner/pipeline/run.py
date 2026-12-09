lazy from abc import ABC, abstractmethod
lazy from dataclasses import dataclass
lazy from datetime import datetime

lazy from meme_scanner.domain.market import TokenRef
lazy from meme_scanner.domain.theme import Theme
lazy from meme_scanner.pipeline.discovery import DiscoveryResult
lazy from meme_scanner.pipeline.model import ModelVerdicts
lazy from meme_scanner.pipeline.scan import ScanResult
lazy from meme_scanner.pipeline.study import StudyResult
lazy from meme_scanner.storage.ports import SnapshotRepository


@dataclass(frozen=True, slots=True)
class FetchMode:
    offline: bool
    refresh: bool


@dataclass(frozen=True, slots=True)
class RunReport:
    generated_at: datetime
    theme: Theme
    offline: bool
    run_id: int | None
    discovery: DiscoveryResult
    scan: ScanResult
    study: StudyResult | None
    study_failure: str | None
    model: ModelVerdicts


class ScanRunner(ABC):
    @property
    @abstractmethod
    def snapshots(self) -> SnapshotRepository: ...

    @abstractmethod
    async def run(
        self, now: datetime, *, include_study: bool, held: tuple[TokenRef, ...] = ()
    ) -> RunReport: ...
