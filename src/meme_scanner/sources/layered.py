lazy import logging
lazy from collections.abc import Sequence
lazy from typing import override

lazy from meme_scanner.domain.candles import DailyCandle, HistoryEnd, PoolFetch, StudySubject
lazy from meme_scanner.domain.chain import Chain
lazy from meme_scanner.sources.http import HttpGatewayError
lazy from meme_scanner.sources.ports import TokenCandleSource

logger = logging.getLogger(__name__)

LAYER_JOIN = "+"


class LayeredCharts(TokenCandleSource):
    def __init__(self, layers: Sequence[TokenCandleSource]) -> None:
        self._layers = tuple(layers)

    @property
    @override
    def series(self) -> str:
        return LAYER_JOIN.join(layer.series for layer in self._layers)

    @override
    def supports(self, chain: Chain) -> bool:
        return any(layer.supports(chain) for layer in self._layers)

    @override
    async def fetch(self, subject: StudySubject, stop_day: int) -> PoolFetch:
        merged: dict[int, DailyCandle] = {}
        end: HistoryEnd | None = None
        failures: list[HttpGatewayError] = []
        for layer in (layer for layer in self._layers if layer.supports(subject.token.chain)):
            try:
                result = await layer.fetch(subject, stop_day)
            except HttpGatewayError as error:
                logger.warning(
                    "%s chart for %s failed: %s", type(layer).__name__, subject.token.symbol, error
                )
                failures.append(error)
                continue
            merged = {c.day: c for c in result.candles} | merged
            end = result.end
            if result.candles and end is not HistoryEnd.HORIZON:
                break
        if end is None:
            raise failures[-1]
        return PoolFetch(candles=tuple(merged[day] for day in sorted(merged)), end=end)
