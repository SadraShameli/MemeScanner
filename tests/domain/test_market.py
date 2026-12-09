lazy from dataclasses import replace
lazy from datetime import timedelta

lazy from meme_scanner.domain.market import PairSide, TokenMarket, TradeCount, TradeWindow
lazy from tests.builders import NOW, PairSpec, identity, pair

TOKEN = identity()


def test_price_and_market_cap_come_from_the_deepest_base_side_pair() -> None:
    base = replace(pair(PairSpec(token=TOKEN, liquidity=50_000)), pair_address="Base")
    quote = replace(
        pair(PairSpec(token=TOKEN, liquidity=900_000, market_cap=None)),
        pair_address="Quote",
        side=PairSide.QUOTE,
    )
    market = TokenMarket(token=TOKEN, pairs=(base, quote))
    assert market.primary.pair_address == "Base"
    assert market.liquidity_usd == 950_000


def test_market_cap_falls_back_to_fdv() -> None:
    market = TokenMarket(token=TOKEN, pairs=(pair(PairSpec(market_cap=None, fdv=2_000_000.0)),))
    assert market.market_cap_usd == 2_000_000.0


def test_volumes_and_trades_add_up_across_pairs() -> None:
    first = replace(pair(PairSpec(volume_24h=100.0, trades_6h=TradeCount(buys=3, sells=1))), pair_address="A")
    second = replace(pair(PairSpec(volume_24h=50.0, trades_6h=TradeCount(buys=1, sells=3))), pair_address="B")
    market = TokenMarket(token=TOKEN, pairs=(first, second))
    assert market.volume(TradeWindow.H24) == 150.0
    assert market.trade_count(TradeWindow.H6) == TradeCount(buys=4, sells=4)
    assert market.trade_count(TradeWindow.H6).buy_share == 0.5
    assert TradeCount(buys=0, sells=0).buy_share is None


def test_history_reads_the_current_pool_and_the_launch_pool() -> None:
    launch = replace(pair(PairSpec(liquidity=1_000, age=timedelta(days=400))), pair_address="Launch")
    current = replace(pair(PairSpec(liquidity=500_000, age=timedelta(days=30))), pair_address="Current")
    market = TokenMarket(token=TOKEN, pairs=(launch, current))
    assert market.history_pools == ("Current", "Launch")
    assert market.created_at == NOW - timedelta(days=400)
    assert TokenMarket(token=TOKEN, pairs=(current,)).history_pools == ("Current",)
