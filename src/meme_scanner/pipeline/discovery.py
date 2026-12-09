lazy import asyncio
lazy import logging
lazy from collections import defaultdict
lazy from collections.abc import Iterable, Sequence
lazy from dataclasses import dataclass

lazy from meme_scanner.domain.chain import Chain
lazy from meme_scanner.domain.market import PairSnapshot, TokenIdentity, TokenMarket, TokenRef
lazy from meme_scanner.domain.theme import Theme
lazy from meme_scanner.sources.http import HttpGatewayError
lazy from meme_scanner.sources.ports import PairDirectory, TokenFinder

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class DiscoveryResult:
    markets: tuple[TokenMarket, ...]
    search_hits: int
    off_theme_tokens: int
    pinned_found: int
    remembered_found: int
    finder_found: int
    failed_requests: int


class DiscoveryFailedError(Exception):
    def __init__(self, failures: list[HttpGatewayError]) -> None:
        reasons = "; ".join(str(f) for f in failures)
        super().__init__(f"every discovery source failed: {reasons}")


class TokenDiscovery:
    def __init__(
        self,
        directory: PairDirectory,
        finders: Sequence[TokenFinder],
        theme: Theme,
        chains: frozenset[Chain],
        batch_size: int,
    ) -> None:
        self._directory = directory
        self._finders = tuple(finders)
        self._theme = theme
        self._matcher = theme.matcher()
        self._chains = chains
        self._batch_size = batch_size

    async def discover(
        self, remembered: tuple[TokenRef, ...], held: tuple[TokenRef, ...] = ()
    ) -> DiscoveryResult:
        queries = self._theme.queries
        outcomes, found = await asyncio.gather(
            asyncio.gather(*(self._search(q) for q in queries)),
            asyncio.gather(*(finder.find(queries) for finder in self._finders)),
        )
        batches = [o for o in outcomes if not isinstance(o, HttpGatewayError)]
        failures = [o for o in outcomes if isinstance(o, HttpGatewayError)]
        if not batches and not any(result.refs for result in found):
            raise DiscoveryFailedError(failures)
        hits = [pair for batch in batches for pair in batch if pair.token.chain in self._chains]
        identities = {pair.token.ref: pair.token for pair in hits}
        themed = {ref: t for ref, t in identities.items() if self._matcher.matches(t.name, t.symbol)}
        searched = frozenset(themed)
        pinned = frozenset(p for p in (*self._theme.pinned, *held) if p.chain in self._chains)
        recalled = frozenset(r for r in remembered if r.chain in self._chains) - searched
        elsewhere = (
            frozenset(ref for result in found for ref in result.refs if ref.chain in self._chains)
            - searched
            - recalled
        )
        detailed, failed_batches = await self._detail([*themed, *pinned, *recalled, *elsewhere])
        for pair in detailed:
            token = pair.token
            if token.ref in pinned or (
                token.ref in recalled | elsewhere and self._matcher.matches(token.name, token.symbol)
            ):
                themed.setdefault(token.ref, token)
        logger.info("discovered %d themed tokens from %d search hits", len(themed), len(hits))
        return DiscoveryResult(
            markets=self._assemble(themed, (*hits, *detailed)),
            search_hits=len(hits),
            off_theme_tokens=len(identities) - len(searched),
            pinned_found=len(pinned & themed.keys()),
            remembered_found=len((recalled & themed.keys()) - pinned),
            finder_found=len((elsewhere & themed.keys()) - pinned),
            failed_requests=len(failures) + failed_batches + sum(r.failed_requests for r in found),
        )

    async def _search(self, query: str) -> tuple[PairSnapshot, ...] | HttpGatewayError:
        try:
            return await self._directory.search(query)
        except HttpGatewayError as error:
            logger.warning("search for %r failed, continuing without it: %s", query, error)
            return error

    async def _detail(self, tokens: Iterable[TokenRef]) -> tuple[tuple[PairSnapshot, ...], int]:
        by_chain: dict[Chain, list[str]] = defaultdict(list)
        for token in dict.fromkeys(tokens):
            by_chain[token.chain].append(token.address)
        size = self._batch_size
        requests = [
            self._batch(chain, addresses[i : i + size])
            for chain, addresses in by_chain.items()
            for i in range(0, len(addresses), size)
        ]
        outcomes = await asyncio.gather(*requests)
        pairs = tuple(pair for batch in outcomes if not isinstance(batch, HttpGatewayError) for pair in batch)
        return pairs, sum(1 for o in outcomes if isinstance(o, HttpGatewayError))

    async def _batch(
        self, chain: Chain, addresses: Sequence[str]
    ) -> tuple[PairSnapshot, ...] | HttpGatewayError:
        try:
            return await self._directory.pairs_for_tokens(chain, addresses)
        except HttpGatewayError as error:
            logger.warning(
                "pair lookup for %d %s tokens failed, using search pairs only: %s",
                len(addresses),
                chain,
                error,
            )
            return error

    @staticmethod
    def _assemble(
        themed: dict[TokenRef, TokenIdentity], pairs: Iterable[PairSnapshot]
    ) -> tuple[TokenMarket, ...]:
        latest: dict[tuple[TokenRef, str], PairSnapshot] = {}
        for pair in pairs:
            if pair.token.ref in themed:
                latest[(pair.token.ref, pair.pair_address)] = pair
        grouped: dict[TokenRef, list[PairSnapshot]] = defaultdict(list)
        for (ref, _), pair in latest.items():
            grouped[ref].append(pair)
        return tuple(TokenMarket(token=themed[ref], pairs=tuple(group)) for ref, group in grouped.items())
