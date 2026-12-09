lazy from collections.abc import Sequence
lazy from dataclasses import replace
lazy from typing import override

lazy import pytest

lazy from meme_scanner.domain.chain import Chain
lazy from meme_scanner.domain.market import PairSnapshot, TokenRef
lazy from meme_scanner.pipeline.discovery import DiscoveryFailedError, TokenDiscovery
lazy from meme_scanner.sources.http import OfflineMissError
lazy from meme_scanner.sources.ports import FinderResult, PairDirectory, TokenFinder
lazy from tests.builders import GTA_THEME, PairSpec, identity, pair

THEMED = pair(PairSpec(token=identity("DACITY", "Dacity Coin")))
OFF_THEME = pair(PairSpec(token=identity("BONK", "Bonk")))
EXCLUDED = pair(PairSpec(token=identity("JASON", "Jason Derulo")))
STEALTH = replace(pair(PairSpec(token=identity("XQZ", "Quiet Launch"))), pair_address="StealthPair")
FADED = replace(pair(PairSpec(token=identity("LUCIA", "Lucia Caminos"))), pair_address="FadedPair")
DROPPED = replace(pair(PairSpec(token=identity("DERULO", "Jason Derulo GTA"))), pair_address="DroppedPair")


class InMemoryDirectory(PairDirectory):
    def __init__(self) -> None:
        self.detailed: list[str] = []

    @override
    async def search(self, query: str) -> tuple[PairSnapshot, ...]:
        return (THEMED, OFF_THEME, EXCLUDED) if query == GTA_THEME.queries[0] else ()

    @override
    async def pairs_for_tokens(self, chain: Chain, addresses: Sequence[str]) -> tuple[PairSnapshot, ...]:
        self.detailed.extend(addresses)
        known = {p.token.address: p for p in (THEMED, STEALTH, FADED, DROPPED)}
        return tuple(known[a] for a in addresses if a in known and chain is Chain.SOLANA)


async def test_discovery_keeps_themed_and_pinned_tokens_only() -> None:
    theme = replace(GTA_THEME, pinned=(TokenRef(chain=Chain.SOLANA, address=STEALTH.token.address),))
    directory = InMemoryDirectory()
    result = await TokenDiscovery(directory, (), theme, frozenset({Chain.SOLANA}), batch_size=30).discover(())

    symbols = sorted(m.token.symbol for m in result.markets)
    assert symbols == ["DACITY", "XQZ"]
    assert result.pinned_found == 1
    assert result.off_theme_tokens == 2
    assert sorted(directory.detailed) == sorted([THEMED.token.address, STEALTH.token.address])


async def test_tokens_from_earlier_runs_are_recalled_if_they_still_match_the_theme() -> None:
    remembered = tuple(
        TokenRef(chain=Chain.SOLANA, address=p.token.address) for p in (THEMED, FADED, DROPPED)
    )
    result = await TokenDiscovery(
        InMemoryDirectory(), (), GTA_THEME, frozenset({Chain.SOLANA}), batch_size=30
    ).discover(remembered)

    assert sorted(m.token.symbol for m in result.markets) == ["DACITY", "LUCIA"]
    assert result.remembered_found == 1


class FlakyDirectory(InMemoryDirectory):
    @override
    async def search(self, query: str) -> tuple[PairSnapshot, ...]:
        if query != GTA_THEME.queries[0]:
            raise OfflineMissError(query)
        return await super().search(query)


class DeadDirectory(InMemoryDirectory):
    @override
    async def search(self, query: str) -> tuple[PairSnapshot, ...]:
        raise OfflineMissError(query)


async def test_failed_searches_are_skipped_and_counted() -> None:
    result = await TokenDiscovery(
        FlakyDirectory(), (), GTA_THEME, frozenset({Chain.SOLANA}), batch_size=30
    ).discover(())

    assert [m.token.symbol for m in result.markets] == ["DACITY"]
    assert result.failed_requests == len(GTA_THEME.queries) - 1


async def test_discovery_fails_loudly_when_every_search_fails() -> None:
    with pytest.raises(DiscoveryFailedError):
        await TokenDiscovery(
            DeadDirectory(), (), GTA_THEME, frozenset({Chain.SOLANA}), batch_size=30
        ).discover(())


class TwoChainDirectory(InMemoryDirectory):
    @override
    async def search(self, query: str) -> tuple[PairSnapshot, ...]:
        on_base = replace(THEMED, token=replace(THEMED.token, chain=Chain.BASE), pair_address="BasePair")
        return (THEMED, on_base) if query == GTA_THEME.queries[0] else ()


async def test_the_same_address_on_two_chains_stays_two_tokens() -> None:
    chains = frozenset({Chain.SOLANA, Chain.BASE})
    result = await TokenDiscovery(TwoChainDirectory(), (), GTA_THEME, chains, batch_size=30).discover(())

    assert sorted(m.token.chain for m in result.markets) == [Chain.BASE, Chain.SOLANA]


class ListedFinder(TokenFinder):
    def __init__(self, refs: tuple[TokenRef, ...], failed: int = 0) -> None:
        self._result = FinderResult(refs=refs, failed_requests=failed)

    @override
    async def find(self, queries: Sequence[str]) -> FinderResult:
        return self._result


def ref_of(snapshot: PairSnapshot) -> TokenRef:
    return snapshot.token.ref


async def test_tokens_found_by_other_sources_are_kept_only_when_their_name_matches() -> None:
    finder = ListedFinder((ref_of(STEALTH), ref_of(FADED)), failed=2)
    directory = InMemoryDirectory()

    result = await TokenDiscovery(
        directory, (finder,), GTA_THEME, frozenset({Chain.SOLANA}), batch_size=30
    ).discover(())

    assert sorted(m.token.symbol for m in result.markets) == ["DACITY", "LUCIA"]
    assert result.finder_found == 1
    assert result.failed_requests == 2
    assert STEALTH.token.address in directory.detailed


async def test_other_sources_keep_discovery_alive_when_every_search_fails() -> None:
    result = await TokenDiscovery(
        DeadDirectory(),
        (ListedFinder((ref_of(FADED),)),),
        GTA_THEME,
        frozenset({Chain.SOLANA}),
        batch_size=30,
    ).discover(())

    assert [m.token.symbol for m in result.markets] == ["LUCIA"]
