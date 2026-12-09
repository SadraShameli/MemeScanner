lazy from dataclasses import replace

lazy from meme_scanner.domain.catalyst import Catalyst, CatalystKind
lazy from meme_scanner.eventstudy.reaction import EventReaction, ReactionMetric
lazy from meme_scanner.eventstudy.summary import (
    MIN_CONFIRMING_EVENTS,
    GroupSummary,
    SellTheNewsVerdict,
    SummaryTask,
    summarise_group,
)
lazy from tests.builders import catalyst, identity

EVENTS = tuple(catalyst(key) for key in ("trailer_1", "trailer_2", "extended_look", "launch_trailer"))


def reaction(event: Catalyst, run_up: float, after: float, baseline: float = -0.02) -> EventReaction:
    return EventReaction(
        catalyst=event,
        token=identity(),
        run_up=run_up,
        event_day=0.0,
        after_short=after / 2,
        after_hold=after,
        baseline_run_up=baseline,
        baseline_hold=baseline,
        peak_offset_days=-1,
    )


def summarise(reactions: list[EventReaction]) -> GroupSummary:
    task = SummaryTask(
        title="t",
        kind=CatalystKind.SCHEDULED_HYPE,
        catalysts=EVENTS,
        reactions=tuple(reactions),
        bootstrap_samples=2_000,
        seed=7,
    )
    return summarise_group(task)


def across(events: tuple[Catalyst, ...], run_up: float, after: float) -> list[EventReaction]:
    return [reaction(e, run_up + i / 100, after - i / 100) for e in events for i in range(6)]


def test_consistent_run_up_then_underperformance_across_events_confirms_sell_the_news() -> None:
    assert summarise(across(EVENTS, 0.3, -0.3)).verdict is SellTheNewsVerdict.CONFIRMED


def test_one_event_can_never_confirm_a_pattern() -> None:
    summary = summarise(across(EVENTS[:1], 0.3, -0.3) * 4)
    assert summary.event_count == 1 < MIN_CONFIRMING_EVENTS
    assert summary.verdict is SellTheNewsVerdict.LEANS_YES


def test_selloff_without_run_up_is_reported_separately() -> None:
    assert summarise(across(EVENTS, -0.1, -0.3)).verdict is SellTheNewsVerdict.FADED_WITHOUT_RUN_UP


def test_falling_less_than_normal_is_not_sell_the_news() -> None:
    reactions = [reaction(e, 0.1, -0.01, baseline=-0.2) for e in EVENTS for _ in range(5)]
    assert summarise(reactions).verdict is SellTheNewsVerdict.NOT_SUPPORTED


def test_small_samples_are_inconclusive() -> None:
    assert summarise([reaction(EVENTS[0], 0.3, -0.3)] * 3).verdict is SellTheNewsVerdict.INSUFFICIENT_DATA


def test_correlated_tokens_within_one_event_widen_the_interval() -> None:
    crowded = [reaction(EVENTS[0], 0.1, -0.4) for _ in range(30)]
    others = [reaction(e, 0.1, 0.3) for e in EVENTS[1:3] for _ in range(2)]
    summary = summarise(crowded + others)
    after = summary.metrics[ReactionMetric.ABNORMAL_AFTER]
    assert after.median < 0
    assert after.ci_high > 0
    assert summary.verdict is not SellTheNewsVerdict.CONFIRMED


def test_bootstrap_interval_brackets_the_median() -> None:
    reactions = [
        replace(reaction(EVENTS[i % 4], 0.1 * i, -0.05 * i), token=identity(f"T{i}")) for i in range(1, 30)
    ]
    after = summarise(reactions).metrics[ReactionMetric.AFTER_HOLD]
    assert after.ci_low <= after.median <= after.ci_high
    assert after.count == len(reactions)
