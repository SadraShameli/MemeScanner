lazy from abc import ABC, abstractmethod


class NotifierError(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(f"alert could not be delivered: {reason}")


class Notifier(ABC):
    @abstractmethod
    async def send(self, text: str) -> None: ...
