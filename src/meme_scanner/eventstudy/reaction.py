lazy from dataclasses import dataclass
lazy from enum import StrEnum

lazy from meme_scanner.domain.candles import CandleHistory
lazy from meme_scanner.domain.catalyst import Catalyst
lazy from meme_scanner.domain.market import TokenIdentity
lazy from meme_scanner.eventstudy.track import PriceTrack

RUN_UP_DAYS = 7
SHORT_HOLD_DAYS = 3
HOLD_DAYS = 7
PEAK_RADIUS_DAYS = 14
ACTIVITY_RADIUS_DAYS = 3
BASELINE_LOOKBACK_DAYS = 60
BASELINE_GAP_DAYS = PEAK_RADIUS_DAYS + 1
BASELINE_MIN_CHANGES = 14
SETTLE_DAYS = HOLD_DAYS + 1
HISTORY_LEAD_DAYS = BASELINE_LOOKBACK_DAYS + 1


def _excess(value: float | None, baseline: float | None) -> float | None:
    if value is None or baseline is None:
        return None
    return value - baseline


@dataclass(frozen=True, slots=True)
class EventReaction:
    catalyst: Catalyst
    token: TokenIdentity
    run_up: float | None
    event_day: float | None
    after_short: float | None
    after_hold: float | None
    baseline_run_up: float | None
    baseline_hold: float | None
    peak_offset_days: int | None

    @property
    def abnormal_run_up(self) -> float | None:
        return _excess(self.run_up, self.baseline_run_up)

    @property
    def abnormal_after(self) -> float | None:
        return _excess(self.after_hold, self.baseline_hold)

    @property
    def sold_the_news(self) -> bool | None:
        run_up = self.abnormal_run_up
        after = self.abnormal_after
        if run_up is None or after is None:
            return None
        return run_up > 0 > after


class ReactionMetric(StrEnum):
    RUN_UP = "run_up"
    ABNORMAL_RUN_UP = "abnormal_run_up"
    EVENT_DAY = "event_day"
    AFTER_SHORT = "after_short"
    AFTER_HOLD = "after_hold"
    ABNORMAL_AFTER = "abnormal_after"

    @property
    def label(self) -> str:
        match self:
            case ReactionMetric.RUN_UP:
                return f"Run-up {RUN_UP_DAYS}d"
            case ReactionMetric.ABNORMAL_RUN_UP:
                return "Run-up vs normal"
            case ReactionMetric.EVENT_DAY:
                return "Event day"
            case ReactionMetric.AFTER_SHORT:
                return f"+{SHORT_HOLD_DAYS}d"
            case ReactionMetric.AFTER_HOLD:
                return f"+{HOLD_DAYS}d"
            case ReactionMetric.ABNORMAL_AFTER:
                return f"+{HOLD_DAYS}d vs normal"

    def of(self, reaction: EventReaction) -> float | None:
        match self:
            case ReactionMetric.RUN_UP:
                return reaction.run_up
            case ReactionMetric.ABNORMAL_RUN_UP:
                return reaction.abnormal_run_up
            case ReactionMetric.EVENT_DAY:
                return reaction.event_day
            case ReactionMetric.AFTER_SHORT:
                return reaction.after_short
            case ReactionMetric.AFTER_HOLD:
                return reaction.after_hold
            case ReactionMetric.ABNORMAL_AFTER:
                return reaction.abnormal_after


@dataclass(frozen=True, slots=True)
class ReactionTask:
    history: CandleHistory
    catalysts: tuple[Catalyst, ...]
    as_of_day: int
    min_event_volume_usd: float


def _measure(track: PriceTrack, catalyst: Catalyst, token: TokenIdentity) -> EventReaction:
    day = catalyst.day_index
    anchor = day - 1
    baseline_start = day - BASELINE_LOOKBACK_DAYS
    baseline_end = day - BASELINE_GAP_DAYS
    return EventReaction(
        catalyst=catalyst,
        token=token,
        run_up=track.change(anchor - RUN_UP_DAYS, anchor),
        event_day=track.change(anchor, day),
        after_short=track.change(anchor, day + SHORT_HOLD_DAYS),
        after_hold=track.change(anchor, day + HOLD_DAYS),
        baseline_run_up=track.median_change(RUN_UP_DAYS, baseline_start, baseline_end, BASELINE_MIN_CHANGES),
        baseline_hold=track.median_change(HOLD_DAYS + 1, baseline_start, baseline_end, BASELINE_MIN_CHANGES),
        peak_offset_days=track.peak_offset(day, PEAK_RADIUS_DAYS),
    )


def measure_reactions(task: ReactionTask) -> tuple[EventReaction, ...]:
    track = PriceTrack.from_history(task.history, task.as_of_day)
    if track is None:
        return ()
    token = task.history.subject.token
    reactions: list[EventReaction] = []
    for catalyst in task.catalysts:
        day = catalyst.day_index
        if track.first_day >= day:
            continue
        activity = track.volume_between(day - ACTIVITY_RADIUS_DAYS, day + ACTIVITY_RADIUS_DAYS)
        if activity < task.min_event_volume_usd:
            continue
        reactions.append(_measure(track, catalyst, token))
    return tuple(reactions)
