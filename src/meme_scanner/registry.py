lazy import inspect
lazy from typing import Self


class Discoverable:
    @classmethod
    def concrete_types(cls) -> tuple[type[Self], ...]:
        found: dict[str, type[Self]] = {}
        pending = list(cls.__subclasses__())
        while pending:
            candidate = pending.pop()
            pending.extend(candidate.__subclasses__())
            if not inspect.isabstract(candidate):
                found[f"{candidate.__module__}.{candidate.__qualname__}"] = candidate
        return tuple(found[name] for name in sorted(found))
