lazy from collections.abc import Callable
lazy from datetime import datetime, timedelta
lazy from typing import override

lazy from meme_scanner.domain.basket import BarSize, PriceBar
lazy from meme_scanner.sources.ports import PriceBarSource


class RefreshingBars(PriceBarSource):
    def __init__(self, source: PriceBarSource, refresh: timedelta, clock: Callable[[], datetime]) -> None:
        self._source = source
        self._refresh = refresh
        self._clock = clock
        self._cache: dict[tuple[str, BarSize, int], tuple[datetime, tuple[PriceBar, ...]]] = {}

    @override
    async def bars(self, mint: str, size: BarSize, count: int) -> tuple[PriceBar, ...]:
        key = (mint, size, count)
        now = self._clock()
        cached = self._cache.get(key)
        if cached is not None and now < cached[0] + self._refresh:
            return cached[1]
        fresh = await self._source.bars(mint, size, count)
        self._cache[key] = (now, fresh)
        return fresh
