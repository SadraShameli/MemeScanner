lazy from dataclasses import dataclass

lazy import numpy as np
lazy import numpy.typing as npt

lazy from meme_scanner.domain.candles import CandleHistory


@dataclass(frozen=True, slots=True)
class PriceTrack:
    first_day: int
    closes: npt.NDArray[np.float64]
    volumes: npt.NDArray[np.float64]

    @classmethod
    def from_history(cls, history: CandleHistory, as_of_day: int) -> PriceTrack | None:
        candles = [c for c in history.candles if c.day <= as_of_day and c.close > 0]
        if not candles:
            return None
        first_day = candles[0].day
        length = candles[-1].day - first_day + 1
        closes = np.full(length, np.nan)
        volumes = np.zeros(length)
        for candle in candles:
            closes[candle.day - first_day] = candle.close
            volumes[candle.day - first_day] = candle.volume_usd
        return cls(first_day=first_day, closes=_forward_fill(closes), volumes=volumes)

    @property
    def last_day(self) -> int:
        return self.first_day + len(self.closes) - 1

    def covers(self, start_day: int, end_day: int) -> bool:
        return self.first_day <= start_day and end_day <= self.last_day

    def close(self, day: int) -> float | None:
        if not self.covers(day, day):
            return None
        return float(self.closes[day - self.first_day])

    def change(self, from_day: int, to_day: int) -> float | None:
        start = self.close(from_day)
        end = self.close(to_day)
        if start is None or end is None:
            return None
        return end / start - 1

    def volume_between(self, start_day: int, end_day: int) -> float:
        lo = max(start_day, self.first_day) - self.first_day
        hi = min(end_day, self.last_day) - self.first_day
        if hi < lo:
            return 0.0
        return float(self.volumes[lo : hi + 1].sum())

    def median_change(self, horizon_days: int, start_day: int, end_day: int, minimum: int) -> float | None:
        lo = max(start_day, self.first_day) - self.first_day
        hi = min(end_day, self.last_day) - self.first_day
        window = self.closes[lo : hi + 1]
        if len(window) - horizon_days < minimum:
            return None
        changes = window[horizon_days:] / window[:-horizon_days] - 1
        return float(np.median(changes))

    def peak_offset(self, center_day: int, radius: int) -> int | None:
        if not self.covers(center_day - radius, center_day + radius):
            return None
        lo = center_day - radius - self.first_day
        window = self.closes[lo : lo + 2 * radius + 1]
        return int(np.argmax(window)) - radius


def _forward_fill(values: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
    present = ~np.isnan(values)
    index = np.where(present, np.arange(len(values)), 0)
    np.maximum.accumulate(index, out=index)
    return values[index]
