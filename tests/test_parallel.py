lazy import asyncio
lazy import os

lazy from meme_scanner.parallel import CpuPool, Workload

POOL = CpuPool(workers=2, light_batch_minimum=4)


def square(value: int) -> int:
    return value * value


def process_id(_: int) -> int:
    return os.getpid()


async def test_heavy_work_maps_in_order_on_worker_processes() -> None:
    assert await POOL.map_async(square, list(range(8)), Workload.HEAVY) == [v * v for v in range(8)]
    assert os.getpid() not in await POOL.map_async(process_id, [1, 2], Workload.HEAVY)


async def test_small_light_batches_stay_in_this_process() -> None:
    assert set(await POOL.map_async(process_id, [1, 2, 3], Workload.LIGHT)) == {os.getpid()}


async def test_concurrent_callers_share_the_pool_safely() -> None:
    first, second = await asyncio.gather(
        POOL.map_async(square, list(range(20)), Workload.HEAVY),
        POOL.map_async(square, list(range(20, 40)), Workload.HEAVY),
    )
    assert first + second == [v * v for v in range(40)]


def test_empty_input_skips_the_pool() -> None:
    assert POOL.map(square, [], Workload.HEAVY) == []
