from collections.abc import Callable, Iterable

class DelayedCall[R]: ...

def delayed[**P, R](function: Callable[P, R]) -> Callable[P, DelayedCall[R]]: ...

class Parallel:
    def __init__(
        self,
        n_jobs: int | None = ...,
        backend: str | None = ...,
        batch_size: int | str = ...,
    ) -> None: ...
    def __call__[R](self, iterable: Iterable[DelayedCall[R]]) -> list[R]: ...
