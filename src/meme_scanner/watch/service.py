lazy import asyncio
lazy import logging
lazy from collections.abc import Callable
lazy from dataclasses import dataclass
lazy from datetime import datetime

lazy from meme_scanner.domain.alert import QueuedAlert
lazy from meme_scanner.domain.market import TokenRef
lazy from meme_scanner.domain.observation import TokenObservation
lazy from meme_scanner.notify.ports import Notifier, NotifierError
lazy from meme_scanner.pipeline.discovery import DiscoveryFailedError
lazy from meme_scanner.pipeline.run import RunReport, ScanRunner
lazy from meme_scanner.settings import WatchSettings
lazy from meme_scanner.sources.http import HttpGatewayError
lazy from meme_scanner.storage.ports import AlertLog, PositionBook
lazy from meme_scanner.watch.detector import AlertDetector, WatchContext
lazy from meme_scanner.watch.follow import WalletFollower

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class CycleOutcome:
    run_id: int | None
    detected: int
    sent: tuple[QueuedAlert, ...]
    undelivered: int


def by_token(observations: tuple[TokenObservation, ...]) -> dict[TokenRef, TokenObservation]:
    return {o.token.ref: o for o in observations}


@dataclass(frozen=True, slots=True)
class WatchService:
    application: ScanRunner
    alerts: AlertLog
    positions: PositionBook
    notifier: Notifier
    detectors: tuple[AlertDetector, ...]
    settings: WatchSettings
    clock: Callable[[], datetime]
    follower: WalletFollower | None = None

    async def cycle(self) -> CycleOutcome:
        now = self.clock()
        held = await self.positions.all()
        report = await self.application.run(now, include_study=False, held=tuple(p.token for p in held))
        previous = await self._previous(report)
        context = WatchContext(
            theme=report.theme,
            now=now,
            current=by_token(report.scan.observations()),
            previous=previous,
            positions=held,
            followed_buys=await self.follower.buys(now) if self.follower is not None else (),
        )
        found = tuple(alert for detector in self.detectors for alert in detector.detect(context))
        await self.alerts.enqueue(found, now)
        sent: list[QueuedAlert] = []
        pending = await self.alerts.pending()
        for alert in pending:
            try:
                await self.notifier.send(alert.text)
            except NotifierError:
                logger.exception("could not deliver %s; it stays queued for the next cycle", alert.key)
                continue
            await self.alerts.mark_sent(alert.key, now)
            sent.append(alert)
        return CycleOutcome(
            run_id=report.run_id, detected=len(found), sent=tuple(sent), undelivered=len(pending) - len(sent)
        )

    async def run_until(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                outcome = await self.cycle()
                logger.info(
                    "cycle %s: %d alerts sent, %d undelivered",
                    outcome.run_id,
                    len(outcome.sent),
                    outcome.undelivered,
                )
            except DiscoveryFailedError, HttpGatewayError:
                logger.exception("watch cycle failed; retrying after the interval")
            try:
                await asyncio.wait_for(stop.wait(), timeout=self.settings.interval.total_seconds())
            except TimeoutError:
                continue

    async def _previous(self, report: RunReport) -> dict[TokenRef, TokenObservation] | None:
        if report.run_id is None:
            return None
        snapshots = self.application.snapshots
        previous_run = await snapshots.previous_run(report.theme.key, report.run_id)
        if previous_run is None:
            return None
        return by_token(await snapshots.observations(previous_run))
