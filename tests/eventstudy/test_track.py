lazy import pytest

lazy from meme_scanner.eventstudy.track import PriceTrack
lazy from tests.builders import history


def test_gaps_inside_the_data_carry_the_last_close_forward() -> None:
    track = PriceTrack.from_history(history({10: 1.0, 13: 2.0}), as_of_day=15)
    assert track is not None
    assert [track.close(d) for d in range(10, 14)] == [1.0, 1.0, 1.0, 2.0]
    assert track.close(9) is None


def test_prices_are_never_invented_after_the_last_real_candle() -> None:
    track = PriceTrack.from_history(history({10: 1.0, 13: 2.0}), as_of_day=40)
    assert track is not None
    assert track.last_day == 13
    assert track.close(14) is None
    assert track.change(13, 20) is None


def test_change_and_peak() -> None:
    closes = {d: 1.0 + d for d in range(30)} | {20: 100.0}
    track = PriceTrack.from_history(history(closes), as_of_day=29)
    assert track is not None
    assert track.change(0, 1) == pytest.approx(1.0)
    assert track.peak_offset(18, radius=5) == 2
    assert track.peak_offset(3, radius=5) is None


def test_median_change_uses_only_the_requested_window() -> None:
    closes = {d: 2.0**d for d in range(20)} | dict.fromkeys(range(20, 60), 2.0**19)
    track = PriceTrack.from_history(history(closes), as_of_day=59)
    assert track is not None
    assert track.median_change(1, 0, 19, minimum=10) == pytest.approx(1.0)
    assert track.median_change(1, 25, 59, minimum=10) == pytest.approx(0.0)
    assert track.median_change(1, 0, 5, minimum=10) is None


def test_candles_after_the_cutoff_are_ignored() -> None:
    track = PriceTrack.from_history(history({5: 1.0, 6: 1.5, 9: 3.0}), as_of_day=7)
    assert track is not None
    assert track.last_day == 6
