lazy from collections.abc import Sequence
lazy from dataclasses import dataclass
lazy from pathlib import Path

lazy import lightgbm as lgb
lazy import numpy as np

lazy from meme_scanner.model.features import FEATURES, FeatureRow
lazy from meme_scanner.model.training import Evaluation, Target

BOOSTER_SUFFIX = ".txt"
EVALUATION_SUFFIX = ".json"


@dataclass(frozen=True, slots=True)
class TrainedModel:
    target: Target
    booster: lgb.Booster
    evaluation: Evaluation

    def predict(self, rows: Sequence[FeatureRow]) -> np.ndarray:
        if not rows:
            return np.array([])
        return self.predict_matrix(
            np.array([r.values for r in rows], dtype=float).reshape(len(rows), len(FEATURES))
        )

    def predict_matrix(self, features: np.ndarray) -> np.ndarray:
        return np.asarray(self.booster.predict(features), dtype=float)


class ModelStore:
    def __init__(self, directory: Path) -> None:
        self._directory = directory

    def _booster_path(self, target: Target) -> Path:
        return self._directory / f"{target.value}{BOOSTER_SUFFIX}"

    def _evaluation_path(self, target: Target) -> Path:
        return self._directory / f"{target.value}{EVALUATION_SUFFIX}"

    def save(self, model: TrainedModel) -> None:
        self._directory.mkdir(parents=True, exist_ok=True)
        model.booster.save_model(str(self._booster_path(model.target)))
        self._evaluation_path(model.target).write_text(model.evaluation.model_dump_json(indent=2))

    def load(self, target: Target) -> TrainedModel | None:
        booster, evaluation = self._booster_path(target), self._evaluation_path(target)
        if not booster.exists() or not evaluation.exists():
            return None
        return TrainedModel(
            target=target,
            booster=lgb.Booster(model_file=str(booster)),
            evaluation=Evaluation.model_validate_json(evaluation.read_text()),
        )
