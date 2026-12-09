lazy import asyncio
lazy import time

lazy from meme_scanner.settings import HostBudget
lazy from meme_scanner.sources.http import RateLimiter

PER_MINUTE = 1_200
INTERVAL = 60 / PER_MINUTE
TOLERANCE = 0.8


async def test_requests_are_spaced_by_the_budget() -> None:
    limiter = RateLimiter(HostBudget(requests_per_minute=PER_MINUTE, max_concurrency=4))
    started = time.monotonic()
    for _ in range(4):
        async with limiter:
            pass
    assert time.monotonic() - started >= 3 * INTERVAL * TOLERANCE


async def test_concurrency_is_capped() -> None:
    limiter = RateLimiter(HostBudget(requests_per_minute=60_000, max_concurrency=1))
    active: list[int] = []
    peak: list[int] = []

    async def hold() -> None:
        async with limiter:
            active.append(1)
            peak.append(len(active))
            await asyncio.sleep(0.01)
            active.pop()

    await asyncio.gather(*(hold() for _ in range(5)))
    assert max(peak) == 1


async def test_deferring_pushes_the_next_slot_back() -> None:
    limiter = RateLimiter(HostBudget(requests_per_minute=60_000, max_concurrency=1))
    limiter.defer(0.05)
    started = time.monotonic()
    async with limiter:
        pass
    assert time.monotonic() - started >= 0.05 * TOLERANCE
