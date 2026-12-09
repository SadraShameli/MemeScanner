lazy import math
lazy from pathlib import Path

lazy import numpy as np

lazy from meme_scanner.domain.candles import DailyCandle
lazy from meme_scanner.model.features import FEATURES, CoinFacts, EventIndex, FeatureBuilder
lazy from meme_scanner.model.store import ModelStore, TrainedModel
lazy from meme_scanner.model.training import ModelTrainer, Panel, Target
lazy from meme_scanner.settings import ModelSettings

DAY = 20_000
QUICK = ModelSettings(
    min_volume_usd=1_000.0,
    rounds=30,
    min_leaf_rows=20,
    min_training_rows=200,
    min_positive_rows=10,
    warmup_months=1,
    min_coins_per_day=5,
)
NO_EVENTS = EventIndex.build((), big_volume=1.0)


def coin(start: int, closes: list[float]) -> tuple[DailyCandle, ...]:
    return tuple(DailyCandle(day=start + i, close=c, volume_usd=5_000.0) for i, c in enumerate(closes))


def test_a_coin_that_stops_trading_is_labelled_at_its_last_price() -> None:
    dying = coin(DAY, [10.0, 9.0, 8.0])
    panel = Panel.assemble(
        {"Dying": dying},
        {"Dying": CoinFacts(DAY, None, None)},
        FeatureBuilder(NO_EVENTS, QUICK),
        QUICK,
        today=DAY + 30,
    )

    assert list(panel.days) == [DAY, DAY + 1, DAY + 2]
    assert math.isclose(panel.forward[0], math.log(8.0 / 10.0))
    assert panel.features.shape == (3, len(FEATURES))


def test_the_median_target_compares_coins_on_the_same_day() -> None:
    forward = np.array([0.1, -0.2, 0.3, -0.5])
    days = np.array([1, 1, 2, 2])
    assert list(Target.BEAT_MEDIAN.labels(forward, days, QUICK)) == [1, 0, 1, 0]
    assert list(Target.BIG_WEEK.labels(np.array([0.1, 0.5]), np.array([1, 1]), QUICK)) == [0, 1]


def synthetic_panel() -> Panel:
    rng = np.random.default_rng(7)
    rows, days = 3_000, rng.integers(DAY, DAY + 150, size=3_000)
    features = rng.normal(size=(rows, len(FEATURES)))
    forward = 0.3 * features[:, 0] + rng.normal(scale=0.3, size=rows)
    return Panel(
        features=features,
        forward=forward,
        days=days,
        coins=tuple(f"c{i % 300}" for i in range(rows)),
        volumes=np.full(rows, 2e6),
    )


def test_walk_forward_finds_a_real_signal_and_reports_baskets_after_costs() -> None:
    evaluation = ModelTrainer(QUICK).evaluate(synthetic_panel(), Target.BEAT_MEDIAN)

    assert evaluation.tested_rows > 0
    assert evaluation.auc > 0.6
    assert evaluation.rank_correlation > 0.2
    assert evaluation.importance[0][0] == FEATURES[0].value
    assert len(evaluation.baskets) == len(QUICK.volume_floors)


def test_a_stored_model_predicts_the_same_after_loading(tmp_path: Path) -> None:
    panel = synthetic_panel()
    trainer = ModelTrainer(QUICK)
    model = TrainedModel(
        Target.BEAT_MEDIAN,
        trainer.fit(panel, Target.BEAT_MEDIAN),
        trainer.evaluate(panel, Target.BEAT_MEDIAN),
    )
    store = ModelStore(tmp_path)

    store.save(model)
    loaded = store.load(Target.BEAT_MEDIAN)

    assert loaded is not None
    assert loaded.evaluation == model.evaluation
    sample = panel.features[:5]
    assert np.allclose(loaded.predict_matrix(sample), model.predict_matrix(sample))
    assert store.load(Target.BIG_WEEK) is None
