lazy from datetime import timedelta

lazy import pytest

lazy from meme_scanner.domain.upcoming import (
    DEADLINE_ADVICE,
    EventSource,
    EventWindow,
    TradeTiming,
    UpcomingEvent,
)
lazy from tests.builders import NOW

WINDOW = EventWindow(run_up_starts=timedelta(days=28), sell_by=timedelta(days=7))


@pytest.mark.parametrize(
    ("days", "timing"),
    [
        (60, TradeTiming.TOO_EARLY),
        (28, TradeTiming.RUN_UP),
        (8, TradeTiming.RUN_UP),
        (7, TradeTiming.SELL),
        (1, TradeTiming.SELL),
        (-1, TradeTiming.PASSED),
    ],
)
def test_the_window_follows_what_past_scheduled_events_did(days: int, timing: TradeTiming) -> None:
    assert WINDOW.timing(timedelta(days=days)) is timing


def test_only_a_dated_event_gets_timing_advice_and_market_deadlines_get_the_surprise_rule() -> None:
    release = UpcomingEvent(EventSource.THEME, "GTA VI unlock", NOW + timedelta(days=5), None)
    deadline = UpcomingEvent(EventSource.POLYMARKET, "GTA 6 postponed again?", NOW + timedelta(days=5), 1e6)

    assert release.advice(NOW, WINDOW) == TradeTiming.SELL.advice
    assert deadline.advice(NOW, WINDOW) == DEADLINE_ADVICE


def test_the_run_up_advice_does_not_promise_a_rise_that_only_gta_coins_showed() -> None:
    assert "gamble" in TradeTiming.RUN_UP.advice
    assert "do not hold" in TradeTiming.SELL.advice
