lazy from collections.abc import Sequence

lazy import numpy as np


def pick[T](rng: np.random.Generator, items: Sequence[T], count: int) -> list[T]:
    chosen = rng.choice(len(items), size=min(count, len(items)), replace=False)
    return [items[int(i)] for i in sorted(chosen)]
