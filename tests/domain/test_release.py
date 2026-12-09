lazy from datetime import UTC, datetime

lazy from tests.builders import GTA_THEME


def test_amsterdam_unlocks_at_local_midnight_which_is_2300_utc_the_day_before() -> None:
    release = GTA_THEME.release
    assert release is not None
    unlock = release.reference_unlock
    assert unlock.region.label == "Amsterdam"
    assert unlock.instant == datetime(2026, 11, 18, 23, 0, tzinfo=UTC)
    assert (unlock.local_time.hour, unlock.local_time.day) == (0, 19)


def test_rollout_starts_in_new_zealand_and_ends_in_new_york() -> None:
    release = GTA_THEME.release
    assert release is not None
    unlocks = release.unlocks()
    assert unlocks[0].instant == datetime(2026, 11, 18, 11, 0, tzinfo=UTC)
    assert unlocks[-1].instant == datetime(2026, 11, 19, 5, 0, tzinfo=UTC)
    assert release.unlocks()[0].region.zone_name == "Pacific/Auckland"


def test_release_joins_the_timeline_at_the_reference_unlock() -> None:
    release = GTA_THEME.release
    assert release is not None
    last = GTA_THEME.timeline()[-1]
    assert last.key == "release"
    assert last.instant == release.reference_unlock.instant


def test_only_settled_catalysts_are_studied() -> None:
    settled = {c.key for c in GTA_THEME.settled(datetime(2026, 11, 11, 12, 0, tzinfo=UTC), settle_days=8)}
    assert "launch_trailer" in settled
    assert "preload" not in settled
    assert "release" not in settled
