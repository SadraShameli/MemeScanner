lazy import asyncio
lazy import threading
lazy from collections.abc import Callable, Sequence
lazy from enum import StrEnum

lazy from joblib import Parallel, delayed


class Workload(StrEnum):
    LIGHT = "light"
    HEAVY = "heavy"


class CpuPool:
    def __init__(self, workers: int, light_batch_minimum: int) -> None:
        self._workers = workers
        self._light_batch_minimum = light_batch_minimum
        self._lock = threading.Lock()

    def map[T, R](self, function: Callable[[T], R], items: Sequence[T], workload: Workload) -> list[R]:
        if not items:
            return []
        if workload is Workload.LIGHT and len(items) < self._light_batch_minimum:
            return [function(item) for item in items]
        with self._lock:
            return Parallel(n_jobs=self._workers, backend="loky")(delayed(function)(item) for item in items)

    async def map_async[T, R](
        self, function: Callable[[T], R], items: Sequence[T], workload: Workload
    ) -> list[R]:
        return await asyncio.to_thread(lambda: self.map(function, items, workload))
