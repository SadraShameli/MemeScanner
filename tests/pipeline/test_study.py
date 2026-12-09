lazy from dataclasses import replace
lazy from datetime import timedelta
lazy from typing import override

lazy from meme_scanner.domain.candles import CandleHistory, StudySubject
lazy from meme_scanner.domain.chain import Chain
lazy from meme_scanner.domain.market import TokenMarket
lazy from meme_scanner.parallel import CpuPool
lazy from meme_scanner.pipeline.study import SETTLE_DAYS, EventStudy
lazy from meme_scanner.settings import StudySettings
lazy from meme_scanner.sources.ports import CandleArchive
lazy from meme_scanner.theme_file import load_theme, locate_theme
lazy from tests.builders import GTA_THEME, NOW, PairSpec, identity, pair


class RecordingArchive(CandleArchive):
    def __init__(self) -> None:
        self.subjects: list[StudySubject] = []
        self.since_days: list[int] = []

    @override
    async def daily_history(self, subject: StudySubject, since_day: int) -> CandleHistory:
        self.subjects.append(subject)
        self.since_days.append(since_day)
        return CandleHistory(subject=subject, candles=(), truncated=False)


async def test_migrated_tokens_are_studied_across_their_launch_and_current_pools() -> None:
    token = identity("GTA6", "GTA 6 Coin")
    launch = replace(
        pair(PairSpec(token=token, liquidity=2_000, age=timedelta(days=700))), pair_address="LaunchPool"
    )
    dust = replace(
        pair(PairSpec(token=token, liquidity=900, age=timedelta(days=40))), pair_address="DustPool"
    )
    current = replace(
        pair(PairSpec(token=token, liquidity=400_000, age=timedelta(days=200))), pair_address="CurrentPool"
    )
    market = TokenMarket(token=token, pairs=(current, dust, launch))
    archive = RecordingArchive()
    study = EventStudy(
        archive,
        CpuPool(workers=1, light_batch_minimum=256),
        StudySettings(bootstrap_samples=100),
        frozenset({Chain.SOLANA}),
        replace(GTA_THEME, catalysts=tuple(c for c in GTA_THEME.catalysts if not c.is_analog)),
    )

    await study.run((market,), NOW)

    assert [s.pools for s in archive.subjects] == [("CurrentPool", "LaunchPool")]
    assert archive.since_days[0] < min(c.day_index for c in GTA_THEME.catalysts)


async def test_comparable_events_are_pooled_apart_from_the_themes_own_tokens() -> None:
    events = load_theme(locate_theme("events"))
    study = EventStudy(
        RecordingArchive(),
        CpuPool(workers=1, light_batch_minimum=256),
        StudySettings(bootstrap_samples=100),
        frozenset(Chain),
        events,
    )

    result = await study.run((), NOW)

    settled = events.settled(NOW, SETTLE_DAYS)
    assert result.by_kind == ()
    assert {g.kind for g in result.analogs_by_kind} == {c.kind for c in settled}
    assert len(result.by_catalyst) == len(settled)
