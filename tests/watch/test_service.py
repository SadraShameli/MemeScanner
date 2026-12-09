lazy from dataclasses import dataclass, field, replace
lazy from datetime import datetime, timedelta
lazy from typing import override

lazy from meme_scanner.domain.market import TokenRef
lazy from meme_scanner.notify.ports import Notifier, NotifierError
lazy from meme_scanner.pipeline.discovery import DiscoveryResult
lazy from meme_scanner.pipeline.model import ModelVerdicts
lazy from meme_scanner.pipeline.run import RunReport, ScanRunner
lazy from meme_scanner.pipeline.scan import ScanResult
lazy from meme_scanner.scoring.factor import ScoringContext, ScoringTask
lazy from meme_scanner.scoring.scorer import Scorer
lazy from meme_scanner.settings import ScoringSettings, ScreeningThresholds, WatchSettings
lazy from meme_scanner.storage.alerts import StoredAlertLog
lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.ports import SnapshotRepository
lazy from meme_scanner.storage.positions import StoredPositionBook
lazy from meme_scanner.storage.snapshots import SnapshotArchive
lazy from meme_scanner.watch.detectors import DETECTOR_TYPES
lazy from meme_scanner.watch.service import WatchService
lazy from tests.builders import GTA_THEME, NOW, PairSpec, identity, market, pair, risk, screened

SCORER = Scorer.build(ScoringContext(scoring=ScoringSettings(), thresholds=ScreeningThresholds()))
QUIET = NOW - timedelta(days=30)


class ScriptedRunner(ScanRunner):
    def __init__(self, archive: SnapshotArchive, symbols_per_run: list[list[str]]) -> None:
        self._archive = archive
        self._runs = iter(symbols_per_run)

    @property
    @override
    def snapshots(self) -> SnapshotRepository:
        return self._archive

    @override
    async def run(self, now: datetime, *, include_study: bool, held: tuple[TokenRef, ...] = ()) -> RunReport:
        tokens = [
            screened(market(pair(PairSpec(token=identity(s, f"GTA {s}")))), risk()) for s in next(self._runs)
        ]
        scan = ScanResult(
            ranked=tuple(SCORER.score(ScoringTask(token=t, now=now)) for t in tokens), rejected=()
        )
        seen = tuple(t.market.token for t in tokens)
        run_id = await self._archive.record(GTA_THEME.key, now, seen, scan.observations())
        found = DiscoveryResult(
            markets=(),
            search_hits=0,
            off_theme_tokens=0,
            pinned_found=0,
            remembered_found=0,
            finder_found=0,
            failed_requests=0,
        )
        return RunReport(
            generated_at=now,
            theme=GTA_THEME,
            offline=False,
            run_id=run_id,
            discovery=found,
            scan=scan,
            study=None,
            study_failure=None,
            model=ModelVerdicts.untrained(),
        )


@dataclass
class RecordingNotifier(Notifier):
    failing: bool = False
    sent: list[str] = field(default_factory=list)

    @override
    async def send(self, text: str) -> None:
        if self.failing:
            raise NotifierError(text)
        self.sent.append(text)


def service(
    database: Database, runs: list[list[str]], notifier: Notifier, clock_at: list[datetime]
) -> WatchService:
    settings = WatchSettings()
    return WatchService(
        application=ScriptedRunner(SnapshotArchive(database), runs),
        alerts=StoredAlertLog(database),
        positions=StoredPositionBook(database),
        notifier=notifier,
        detectors=tuple(kind(settings) for kind in DETECTOR_TYPES),
        settings=settings,
        clock=lambda: clock_at.pop(0),
    )


async def test_alerts_are_sent_once_and_the_first_cycle_only_seeds(database: Database) -> None:
    notifier = RecordingNotifier()
    times = [QUIET, QUIET + timedelta(minutes=5), QUIET + timedelta(minutes=10)]
    watch = service(database, [["A"], ["A", "B"], ["A", "B"]], notifier, times)

    seeded = await watch.cycle()
    announced = await watch.cycle()
    repeated = await watch.cycle()

    assert (len(seeded.sent), len(announced.sent), len(repeated.sent)) == (0, 1, 0)
    assert len(notifier.sent) == 1
    assert "GTA B" in notifier.sent[0]


async def test_undelivered_alerts_are_retried_next_cycle(database: Database) -> None:
    notifier = RecordingNotifier(failing=True)
    times = [QUIET, QUIET + timedelta(minutes=5), QUIET + timedelta(minutes=10)]
    watch = service(database, [["A"], ["A", "B"], ["A", "B"]], notifier, times)

    await watch.cycle()
    failed = await watch.cycle()
    retried_with = replace(watch, notifier=RecordingNotifier())
    retried = await retried_with.cycle()

    assert failed.undelivered == 1
    assert len(retried.sent) == 1
