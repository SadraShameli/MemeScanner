lazy from datetime import UTC, datetime, timedelta
lazy from typing import override

lazy from meme_scanner.domain.basket import BarSize, PriceBar
lazy from meme_scanner.sources.bars import RefreshingBars
lazy from meme_scanner.sources.ports import PriceBarSource

START = datetime(2026, 11, 13, 19, tzinfo=UTC)


class CountingBars(PriceBarSource):
    def __init__(self) -> None:
        self.calls = 0

    @override
    async def bars(self, mint: str, size: BarSize, count: int) -> tuple[PriceBar, ...]:
        self.calls += 1
        return (PriceBar(float(self.calls), 1.0),)


async def test_bars_are_fetched_again_only_once_the_refresh_has_passed() -> None:
    source, clock = CountingBars(), [START]
    cached = RefreshingBars(source, timedelta(minutes=1), lambda: clock[0])

    first = await cached.bars("Mint", BarSize.MINUTE, 360)
    clock[0] = START + timedelta(seconds=59)
    again = await cached.bars("Mint", BarSize.MINUTE, 360)
    other = await cached.bars("Mint", BarSize.QUARTER_HOUR, 576)
    clock[0] = START + timedelta(minutes=1)
    fresh = await cached.bars("Mint", BarSize.MINUTE, 360)

    assert first == again == (PriceBar(1.0, 1.0),)
    assert other == (PriceBar(2.0, 1.0),)
    assert fresh == (PriceBar(3.0, 1.0),)
    assert source.calls == 3
