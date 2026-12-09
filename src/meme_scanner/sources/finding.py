lazy import asyncio
lazy import logging
lazy from abc import abstractmethod
lazy from collections.abc import Awaitable, Sequence
lazy from typing import override

lazy from meme_scanner.domain.market import TokenRef
lazy from meme_scanner.sources.http import HttpGatewayError
lazy from meme_scanner.sources.ports import FinderResult, TokenFinder

logger = logging.getLogger(__name__)


class LookupFinder(TokenFinder):
    @override
    async def find(self, queries: Sequence[str]) -> FinderResult:
        outcomes = await asyncio.gather(*(self._guarded(lookup) for lookup in self._lookups(queries)))
        refs: dict[TokenRef, None] = {}
        for outcome in outcomes:
            if outcome is not None:
                refs.update(dict.fromkeys(outcome))
        return FinderResult(refs=tuple(refs), failed_requests=sum(1 for o in outcomes if o is None))

    async def _guarded(self, lookup: Awaitable[tuple[TokenRef, ...]]) -> tuple[TokenRef, ...] | None:
        try:
            return await lookup
        except HttpGatewayError as error:
            logger.warning("%s lookup failed, continuing without it: %s", type(self).__name__, error)
            return None

    @abstractmethod
    def _lookups(self, queries: Sequence[str]) -> Sequence[Awaitable[tuple[TokenRef, ...]]]: ...
