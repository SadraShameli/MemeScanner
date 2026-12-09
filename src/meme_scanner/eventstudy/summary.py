lazy from collections import defaultdict
lazy from collections.abc import Mapping, Sequence
lazy from dataclasses import dataclass
lazy from enum import StrEnum

lazy import numpy as np
lazy import numpy.typing as npt

lazy from meme_scanner.domain.catalyst import Catalyst, CatalystKind
lazy from meme_scanner.eventstudy.reaction import EventReaction, ReactionMetric

MIN_CONFIDENT_SAMPLE = 8
MIN_CONFIRMING_EVENTS = 3
CONFIDENCE_BOUNDS = (2.5, 97.5)


@dataclass(frozen=True, slots=True)
class MetricSummary:
    count: int
    median: float
    ci_low: float
    ci_high: float
    share_positive: float


class SellTheNewsVerdict(StrEnum):
    CONFIRMED = "confirmed"
    FADED_WITHOUT_RUN_UP = "faded_without_run_up"
    LEANS_YES = "leans_yes"
    NOT_SUPPORTED = "not_supported"
    INSUFFICIENT_DATA = "insufficient_data"

    @property
    def label(self) -> str:
        match self:
            case SellTheNewsVerdict.CONFIRMED:
                return (
                    f"Yes: beat normal going in, lagged it after, across {MIN_CONFIRMING_EVENTS}+ events "
                    "(CI below zero)"
                )
            case SellTheNewsVerdict.FADED_WITHOUT_RUN_UP:
                return f"Sold off after across {MIN_CONFIRMING_EVENTS}+ events, but no run-up to sell into"
            case SellTheNewsVerdict.LEANS_YES:
                return (
                    "Leans yes: lagged normal after the event, not conclusive "
                    f"(needs {MIN_CONFIRMING_EVENTS}+ events)"
                )
            case SellTheNewsVerdict.NOT_SUPPORTED:
                return "No: did not lag a normal period after the event"
            case SellTheNewsVerdict.INSUFFICIENT_DATA:
                return "Not enough data to judge"


@dataclass(frozen=True, slots=True)
class GroupSummary:
    title: str
    kind: CatalystKind
    catalysts: tuple[Catalyst, ...]
    sample_size: int
    event_count: int
    metrics: Mapping[ReactionMetric, MetricSummary]
    median_peak_offset_days: float | None
    share_peaked_by_event: float | None
    share_sold_the_news: float | None

    @property
    def verdict(self) -> SellTheNewsVerdict:
        after = self.metrics.get(ReactionMetric.ABNORMAL_AFTER)
        run_up = self.metrics.get(ReactionMetric.ABNORMAL_RUN_UP)
        if after is None or after.count < MIN_CONFIDENT_SAMPLE:
            return SellTheNewsVerdict.INSUFFICIENT_DATA
        if after.ci_high < 0 and self.event_count >= MIN_CONFIRMING_EVENTS:
            if run_up is not None and run_up.median > 0:
                return SellTheNewsVerdict.CONFIRMED
            return SellTheNewsVerdict.FADED_WITHOUT_RUN_UP
        if after.median < 0:
            return SellTheNewsVerdict.LEANS_YES
        return SellTheNewsVerdict.NOT_SUPPORTED


@dataclass(frozen=True, slots=True)
class SummaryTask:
    title: str
    kind: CatalystKind
    catalysts: tuple[Catalyst, ...]
    reactions: tuple[EventReaction, ...]
    bootstrap_samples: int
    seed: int


def _cluster_bootstrap_median(
    clusters: Sequence[npt.NDArray[np.float64]], samples: int, rng: np.random.Generator
) -> tuple[float, float]:
    medians = np.empty(samples)
    for index in range(samples):
        picked = rng.integers(0, len(clusters), size=len(clusters))
        drawn = [rng.choice(clusters[c], size=len(clusters[c]), replace=True) for c in picked]
        medians[index] = np.median(np.concatenate(drawn))
    low, high = np.percentile(medians, CONFIDENCE_BOUNDS)
    return float(low), float(high)


def _summarise_metric(
    metric: ReactionMetric, reactions: Sequence[EventReaction], samples: int, rng: np.random.Generator
) -> MetricSummary | None:
    by_event: dict[Catalyst, list[float]] = defaultdict(list)
    for reaction in reactions:
        value = metric.of(reaction)
        if value is not None:
            by_event[reaction.catalyst].append(value)
    if not by_event:
        return None
    clusters = [np.asarray(values, dtype=np.float64) for values in by_event.values()]
    pooled = np.concatenate(clusters)
    low, high = _cluster_bootstrap_median(clusters, samples, rng)
    return MetricSummary(
        count=len(pooled),
        median=float(np.median(pooled)),
        ci_low=low,
        ci_high=high,
        share_positive=float(np.mean(pooled > 0)),
    )


def _share(flags: list[bool]) -> float | None:
    return sum(flags) / len(flags) if flags else None


def summarise_group(task: SummaryTask) -> GroupSummary:
    streams = np.random.SeedSequence(task.seed).spawn(len(ReactionMetric))
    metrics: dict[ReactionMetric, MetricSummary] = {}
    for metric, stream in zip(ReactionMetric, streams, strict=True):
        summary = _summarise_metric(
            metric, task.reactions, task.bootstrap_samples, np.random.default_rng(stream)
        )
        if summary is not None:
            metrics[metric] = summary
    peaks = [p for r in task.reactions if (p := r.peak_offset_days) is not None]
    sold = [s for r in task.reactions if (s := r.sold_the_news) is not None]
    return GroupSummary(
        title=task.title,
        kind=task.kind,
        catalysts=task.catalysts,
        sample_size=len(task.reactions),
        event_count=len({r.catalyst for r in task.reactions}),
        metrics=metrics,
        median_peak_offset_days=float(np.median(peaks)) if peaks else None,
        share_peaked_by_event=_share([p <= 0 for p in peaks]),
        share_sold_the_news=_share(sold),
    )
