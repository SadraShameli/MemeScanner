lazy import json

lazy from meme_scanner.domain.chain import Chain
lazy from meme_scanner.domain.market import PairSide, TradeWindow, utc_from_millis
lazy from meme_scanner.domain.promotion import PromotionKind
lazy from meme_scanner.sources.dexscreener import DexOrders, DexPair, DexSearchResponse
lazy from tests.builders import fixture_bytes


def test_search_payload_maps_to_snapshots_and_skips_unsupported_chains() -> None:
    response = DexSearchResponse.model_validate_json(fixture_bytes("dexscreener_search.json"))
    raw_pairs = response.pairs or []
    snapshots = [s for p in raw_pairs if (s := p.snapshot(PairSide.BASE)) is not None]

    assert len(raw_pairs) == 3
    assert len(snapshots) == 2
    first = snapshots[0]
    assert first.token.chain is Chain.SOLANA
    assert first.token.symbol == "GTA6"
    assert first.liquidity_usd > 0
    assert first.volume(TradeWindow.H24) > 0
    assert first.trade_count(TradeWindow.H24).total > 0
    assert first.created_at is not None
    assert any("rockstargames" in link.lower() for link in first.links)


def test_a_token_on_the_quote_side_is_credited_without_the_base_price() -> None:
    raw = (DexSearchResponse.model_validate_json(fixture_bytes("dexscreener_search.json")).pairs or [])[0]
    base, quote = raw.snapshot(PairSide.BASE), raw.snapshot(PairSide.QUOTE)
    assert base is not None
    assert quote is not None

    (credited,) = raw.snapshots_for(frozenset({raw.quote_token.address}))

    assert credited.token.address == raw.quote_token.address
    assert credited.side is PairSide.QUOTE
    assert credited.liquidity_usd == base.liquidity_usd
    assert (credited.price_usd, credited.market_cap_usd, credited.links) == (None, None, ())
    assert credited.trade_count(TradeWindow.H24) == base.trade_count(TradeWindow.H24).mirrored()


def _pair(**changes: object) -> DexPair:
    data = json.loads(fixture_bytes("dexscreener_search.json"))["pairs"][0]
    data.update(changes)
    return DexPair.model_validate(data)


def test_a_backed_pool_keeps_its_reported_liquidity() -> None:
    pair = _pair()
    snapshot = pair.snapshot(PairSide.BASE)
    assert snapshot is not None
    assert pair.liquidity is not None
    assert snapshot.liquidity_usd == pair.liquidity.usd


def test_a_pool_whose_quote_side_backs_almost_nothing_counts_no_liquidity() -> None:
    pair = _pair(
        priceUsd="0.02139",
        priceNative="0.02139",
        liquidity={"usd": 21117842.11, "base": 987250407, "quote": 49.1737},
    )
    snapshot = pair.snapshot(PairSide.BASE)
    assert snapshot is not None
    assert snapshot.liquidity_usd == 0.0


def test_a_token_credited_on_the_quote_side_needs_a_backed_base_side() -> None:
    pair = _pair(
        priceUsd="0.0000001",
        priceNative="0.0000001",
        liquidity={"usd": 5000000.0, "base": 1000.0, "quote": 2500000.0},
    )
    snapshot = pair.snapshot(PairSide.QUOTE)
    assert snapshot is not None
    assert snapshot.liquidity_usd == 0.0


def test_a_pool_without_side_amounts_keeps_its_reported_liquidity() -> None:
    pair = _pair(liquidity={"usd": 1234.5})
    snapshot = pair.snapshot(PairSide.BASE)
    assert snapshot is not None
    assert snapshot.liquidity_usd == 1234.5


def _orders() -> DexOrders:
    return DexOrders.model_validate_json(fixture_bytes("dexscreener_orders.json"))


def test_paid_orders_map_to_promotions_skipping_unapproved_and_unknown_types() -> None:
    kinds = sorted(p.kind for p in _orders().to_promotion().payments)
    assert kinds == sorted(
        [
            PromotionKind.AD,
            PromotionKind.AD,
            PromotionKind.TAKEOVER,
            PromotionKind.PROFILE,
            PromotionKind.BOOST,
        ]
    )


def test_only_boosts_and_ads_count_as_bought_attention() -> None:
    since = utc_from_millis(1794268800000)
    bought = _orders().to_promotion().attention_bought_since(since)
    assert sorted(p.kind for p in bought) == sorted([PromotionKind.AD, PromotionKind.AD, PromotionKind.BOOST])
