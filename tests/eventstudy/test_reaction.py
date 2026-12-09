lazy import pytest

lazy from meme_scanner.eventstudy.reaction import (
    BASELINE_GAP_DAYS,
    BASELINE_LOOKBACK_DAYS,
    HOLD_DAYS,
    ReactionTask,
    measure_reactions,
)
lazy from tests.builders import catalyst, history

EVENT = catalyst("extended_look")
DAY = EVENT.day_index
DRIFT = 0.99


def task(closes: dict[int, float], volume: float = 50_000.0) -> ReactionTask:
    return ReactionTask(
        history=history(closes, volume=volume),
        catalysts=(EVENT,),
        as_of_day=DAY + 60,
        min_event_volume_usd=1_000.0,
    )


def pump_and_dump() -> dict[int, float]:
    closes = {DAY + o: 1.0 for o in range(-120, -8)}
    closes |= {DAY + o: 1.0 + 0.1 * (o + 9) for o in range(-8, 0)}
    return closes | {DAY + o: 1.8 * (0.9**o) for o in range(30)}


def test_pump_into_the_event_then_dump_is_sold_the_news() -> None:
    (reaction,) = measure_reactions(task(pump_and_dump()))
    assert reaction.run_up is not None
    assert reaction.run_up > 0
    assert reaction.after_hold is not None
    assert reaction.after_hold < 0
    assert reaction.sold_the_news is True


def test_after_windows_start_before_the_event_so_the_event_day_counts() -> None:
    closes = {DAY + o: 1.0 for o in range(-120, 0)} | {DAY + o: 0.5 for o in range(30)}
    (reaction,) = measure_reactions(task(closes))
    assert reaction.event_day == pytest.approx(-0.5)
    assert reaction.after_hold == pytest.approx(-0.5)


def test_the_baseline_ignores_everything_after_the_event() -> None:
    before = {DAY + o: DRIFT ** (o + 120) for o in range(-120, 0)}
    collapse = {DAY + o: before[DAY - 1] * (0.5 ** (o + 1)) for o in range(40)}
    (reaction,) = measure_reactions(task(before | collapse))
    expected = DRIFT ** (HOLD_DAYS + 1) - 1
    assert reaction.baseline_hold == pytest.approx(expected)


def test_a_history_that_ends_at_the_event_has_no_after_returns() -> None:
    closes = {DAY + o: 1.0 for o in range(-120, 1)}
    (reaction,) = measure_reactions(task(closes))
    assert reaction.after_hold is None
    assert reaction.after_short is None


def test_baseline_needs_enough_pre_event_history() -> None:
    closes = {DAY + o: 1.0 for o in range(-(BASELINE_GAP_DAYS + 3), 20)}
    (reaction,) = measure_reactions(task(closes))
    assert reaction.baseline_hold is None
    assert BASELINE_LOOKBACK_DAYS > BASELINE_GAP_DAYS


def test_tokens_born_after_the_event_are_skipped() -> None:
    closes = {DAY + d: 1.0 for d in range(1, 20)}
    assert measure_reactions(task(closes)) == ()


def test_tokens_without_trading_around_the_event_are_skipped() -> None:
    assert measure_reactions(task(pump_and_dump(), volume=10.0)) == ()
