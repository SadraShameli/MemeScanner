lazy from collections.abc import Sequence
lazy from datetime import UTC, date, datetime
lazy from typing import override

lazy from meme_scanner.domain.candles import SECONDS_PER_DAY, DailyCandle, HistoryEnd, PoolFetch, StudySubject
lazy from meme_scanner.domain.chain import Chain
lazy from meme_scanner.domain.dataset import CoinProfile, CurveProfile, Graduation, ResolvedEvent
lazy from meme_scanner.pipeline.dataset import DatasetBuilder, DatasetSources, DatasetStep
lazy from meme_scanner.settings import DatasetSettings
lazy from meme_scanner.sources.ports import (
    CurveSource,
    GraduationSource,
    ProfileSource,
    ResolvedEventSource,
    TokenCandleSource,
)
lazy from meme_scanner.storage.candles import CandleStore
lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.dataset import StoredDataset

START = date(2025, 1, 1)
FIRST = (START - date(1970, 1, 1)).days
SETTINGS = DatasetSettings(start=START, full_day_coins=2, curve_coins_per_day=1, min_candles=1)
JUNK = "LpMintWithoutProfile"


def at(day: int) -> datetime:
    return datetime.fromtimestamp(day * SECONDS_PER_DAY + 600, UTC)


def now() -> datetime:
    return at(FIRST + 3)


class Sampler(GraduationSource):
    def __init__(self) -> None:
        self.days: list[int] = []

    @override
    async def sample(self, day: int) -> tuple[Graduation, ...]:
        self.days.append(day)
        return (
            Graduation(f"Coin{day}a", at(day)),
            Graduation(f"Coin{day}b", at(day)),
            Graduation(f"{JUNK}{day}", at(day)),
        )


class Profiles(ProfileSource):
    @override
    async def lookup(self, mints: Sequence[str]) -> tuple[CoinProfile, ...]:
        return tuple(
            CoinProfile(
                mint=m,
                name=m,
                symbol=m[:4],
                has_twitter=False,
                has_telegram=False,
                has_website=False,
                launchpad=None,
                creator=None,
            )
            for m in mints
            if JUNK not in m
        )


class Charts(TokenCandleSource):
    @property
    @override
    def series(self) -> str:
        return "jupiter"

    @override
    def supports(self, chain: Chain) -> bool:
        return True

    @override
    async def fetch(self, subject: StudySubject, stop_day: int) -> PoolFetch:
        return PoolFetch(
            tuple(DailyCandle(stop_day + i, 1.0, 9.0) for i in range(5)), HistoryEnd.NO_OLDER_DATA
        )


class Curves(CurveSource):
    @override
    async def profile(self, graduation: Graduation) -> CurveProfile | None:
        return CurveProfile(
            mint=graduation.mint,
            curve_txs=10,
            failed_share=0.1,
            minutes_to_graduate=5.0,
            txs_per_minute=2.0,
            txs_first_slots=3,
            distinct_slots_share=0.8,
            sample_buyers=7,
            sample_sellers=2,
            creator_buy_share=0.1,
            creator_sold=False,
            sniper_share=0.2,
            top1_buyer_share=0.3,
            top5_buyer_share=0.6,
            max_buyers_in_one_slot=2,
            sample_sol_spent=4.0,
            creator="Dev",
        )


class History(ResolvedEventSource):
    @override
    async def resolved(self) -> tuple[ResolvedEvent, ...]:
        return (ResolvedEvent("e1", "Fed decision", at(FIRST), 2e7, 0.1),)


async def test_every_step_fills_the_dataset_and_a_rerun_skips_finished_days(database: Database) -> None:
    sampler = Sampler()
    sources = DatasetSources(sampler, Profiles(), Charts(), Curves(), History())
    builder = DatasetBuilder(sources, StoredDataset(database), CandleStore(database), SETTINGS, now)

    for step in DatasetStep:
        await builder.build(step)
    status = await builder.status()
    await builder.build(DatasetStep.GRADUATIONS)

    assert sorted(set(sampler.days)) == [FIRST, FIRST + 1, FIRST + 2]
    assert len(sampler.days) == 3
    assert (status.graduations, status.days_sampled, status.profiles) == (9, 3, 6)
    assert status.charts == 6
    assert status.curve_profiles == 3
    assert status.resolved_events == 1
