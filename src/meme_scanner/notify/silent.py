lazy from typing import override

lazy from meme_scanner.notify.ports import Notifier


class SilentNotifier(Notifier):
    @override
    async def send(self, text: str) -> None:
        return
