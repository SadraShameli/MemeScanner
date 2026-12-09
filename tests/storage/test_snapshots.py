lazy from datetime import timedelta

lazy from meme_scanner.domain.chain import Chain
lazy from meme_scanner.domain.market import TokenRef
lazy from meme_scanner.domain.observation import TokenObservation
lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.snapshots import SnapshotArchive
lazy from tests.builders import NOW, identity, market, risk, screened

TOKEN = identity("DACITY", "Dacity Coin")


def observation(score: float | None) -> TokenObservation:
    return screened(market(), risk()).observe(score)


async def test_runs_build_a_registry_and_a_timeline_per_token(database: Database) -> None:
    archive = SnapshotArchive(database)
    seen = (identity(), TOKEN)

    first = await archive.record("gta6", NOW, seen, (observation(61.0),))
    second = await archive.record("gta6", NOW + timedelta(hours=6), seen[:1], (observation(None),))

    assert second == first + 1
    assert set(await archive.remembered("gta6")) == {TokenRef(chain=t.chain, address=t.address) for t in seen}
    assert await archive.remembered("other") == ()
    assert await archive.identity(TOKEN.ref) == TOKEN
    assert await archive.identity(TokenRef(chain=Chain.BASE, address=TOKEN.address)) is None
    timeline = await archive.timeline(identity())
    assert [s.captured_at for s in timeline] == [NOW, NOW + timedelta(hours=6)]
    assert [s.score for s in timeline] == [61.0, None]
    assert timeline[0].holders == 8_000
