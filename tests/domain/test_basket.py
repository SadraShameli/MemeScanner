lazy from dataclasses import replace
lazy from datetime import UTC, datetime, timedelta

lazy import pytest

lazy from meme_scanner.domain.basket import (
    BarSize,
    Basket,
    BasketCoin,
    BasketOrder,
    BasketRound,
    DipRule,
    PriceBar,
    RoundOutcome,
)
lazy from meme_scanner.domain.trading import TradeFill, TradeSide

FIRST = datetime(2026, 11, 13, 21, tzinfo=UTC)
SECOND = datetime(2026, 11, 14, 6, tzinfo=UTC)
BASKET = Basket(
    budget_usd=2_200.0,
    rounds=(FIRST, SECOND),
    coins=(
        BasketCoin("GtaMint", "GTA6", 0.30),
        BasketCoin("GatoMint", "GATO", 0.25),
        BasketCoin("DacityCoinMint", "DacityCoin", 0.15),
        BasketCoin("DacityMint", "Dacity", 0.15),
        BasketCoin("LeekMint", "CYBERLEEK", 0.15),
    ),
)

DIP = DipRule(ema_hours=24, below_ema=0.05, volume_hours=6, volume_ratio=1.5, until=SECOND)


def fill(mint: str, at: datetime, side: TradeSide = TradeSide.BUY) -> TradeFill:
    return TradeFill(at, mint, mint, side, 1.0, 1, None, None, live=False)


def test_each_round_funds_the_remaining_budget_over_the_remaining_rounds() -> None:
    funded = BasketRound(FIRST, RoundOutcome.FUNDED, 1_100.0, 5.0, FIRST, ())

    assert BASKET.share_usd(()) == 1_100.0
    assert BASKET.share_usd((funded,)) == 1_100.0


def test_a_missed_or_skipped_round_rolls_its_money_into_the_next() -> None:
    assert BASKET.share_usd((BasketRound(FIRST, RoundOutcome.MISSED),)) == 2_200.0
    assert BASKET.share_usd((BasketRound(FIRST, RoundOutcome.SKIPPED),)) == 2_200.0


def test_coins_up_more_than_the_limit_in_a_day_are_skipped_and_unknown_ones_are_kept() -> None:
    changes = {"GtaMint": 12.0, "GatoMint": 50.0, "DacityCoinMint": 50.1, "DacityMint": -20.0}

    kept = BASKET.kept(changes, 50.0)

    assert [c.symbol for c in kept] == ["GTA6", "GATO", "Dacity", "CYBERLEEK"]


def test_a_skipped_coins_weight_is_shared_among_the_rest() -> None:
    kept = (BASKET.coins[0], BASKET.coins[1])

    orders = BASKET.orders(kept, 11.0)

    assert [o.mint for o in orders] == ["GtaMint", "GatoMint"]
    assert [o.sol for o in orders] == pytest.approx([6.0, 5.0])


def test_an_order_counts_as_bought_once_a_buy_of_its_coin_follows_the_funding() -> None:
    orders = (BasketOrder("GtaMint", "GTA6", 6.0), BasketOrder("GatoMint", "GATO", 5.0))
    funded = BasketRound(FIRST, RoundOutcome.FUNDED, 1_100.0, 11.0, FIRST, orders)
    fills = (
        fill("GatoMint", FIRST - timedelta(minutes=1)),
        fill("GtaMint", FIRST + timedelta(minutes=1)),
        fill("GatoMint", FIRST + timedelta(minutes=2), TradeSide.SELL),
    )

    assert funded.pending(fills) == (orders[1],)


def test_a_funded_round_is_overdue_once_the_lateness_window_has_passed() -> None:
    funded = BasketRound(FIRST, RoundOutcome.FUNDED, 1_100.0, 11.0, FIRST, ())

    assert not BASKET.overdue(funded, FIRST + timedelta(minutes=29), timedelta(minutes=30))
    assert BASKET.overdue(funded, FIRST + timedelta(minutes=30), timedelta(minutes=30))


def test_a_round_waiting_for_dips_is_overdue_only_after_the_dip_window() -> None:
    funded = BasketRound(FIRST, RoundOutcome.FUNDED, 2_200.0, 22.0, FIRST, ())
    dips = replace(BASKET, entries=(DIP,))

    assert not dips.overdue(funded, SECOND + timedelta(minutes=29), timedelta(minutes=30))
    assert dips.overdue(funded, SECOND + timedelta(minutes=30), timedelta(minutes=30))


def bars(closes: list[float], volumes: list[float]) -> tuple[PriceBar, ...]:
    return tuple(PriceBar(c, v) for c, v in zip(closes, volumes, strict=True))


def test_a_coin_dips_when_it_is_below_its_average_with_rising_volume() -> None:
    flat = [1.0] * 66
    quiet = [100.0] * 66

    assert DIP.dipping(bars([*flat, *[0.9] * 6], [*quiet, *[300.0] * 6]))
    assert not DIP.dipping(bars([*flat, *[0.97] * 6], [*quiet, *[300.0] * 6]))
    assert not DIP.dipping(bars([*flat, *[0.9] * 6], [*quiet, *[100.0] * 6]))
    assert not DIP.dipping(bars([0.9] * 10, [300.0] * 10))


def test_a_quarter_hour_rule_counts_its_windows_in_quarter_hour_bars() -> None:
    rule = replace(DIP, ema_hours=48, below_ema=0.15, volume_ratio=1.0, bar=BarSize.QUARTER_HOUR)
    flat = [1.0] * 552
    quiet = [100.0] * 552

    assert rule.history_bars == 576
    assert rule.dipping(bars([*flat, *[0.8] * 24], [*quiet, *[100.0] * 24]))
    assert not rule.dipping(bars([*flat, *[0.9] * 24], [*quiet, *[100.0] * 24]))
    assert not rule.dipping(bars([*flat, *[0.8] * 24], [*quiet, *[50.0] * 24]))
    assert not rule.dipping(bars([0.5] * 100, [100.0] * 100))


def test_every_dip_rule_is_awaited_until_the_latest_window_ends() -> None:
    crash = replace(
        DIP,
        ema_hours=2,
        below_ema=0.2,
        volume_ratio=0.0,
        bar=BarSize.MINUTE,
        until=SECOND + timedelta(hours=1),
    )
    both = replace(BASKET, entries=(DIP, crash))
    funded = BasketRound(FIRST, RoundOutcome.FUNDED, 2_200.0, 22.0, FIRST, ())

    assert both.waiting(SECOND) == (crash,)
    assert both.waiting(SECOND + timedelta(hours=1)) == ()
    assert not both.overdue(funded, SECOND + timedelta(minutes=89), timedelta(minutes=30))
    assert both.overdue(funded, SECOND + timedelta(minutes=90), timedelta(minutes=30))
    assert crash.history_bars == 360
    assert crash.describe() == "20% below its 2h average on 1m bars"
    assert "1h bars with 6h volume at least 1.5x its 24h average or 20% below" in both.describe()


def test_the_live_price_replaces_the_close_of_the_unfinished_candle() -> None:
    crash = replace(DIP, ema_hours=2, below_ema=0.2, volume_ratio=0.0, bar=BarSize.MINUTE)
    calm = bars([1.0] * 360, [100.0] * 360)

    assert not crash.dipping(calm)
    assert crash.dipping(calm, live_price=0.7)
    assert not crash.dipping(calm, live_price=0.9)


def test_dips_are_awaited_until_the_window_ends() -> None:
    assert DIP.waiting(SECOND - timedelta(seconds=1))
    assert not DIP.waiting(SECOND)
    assert DIP.history_bars == 72


def test_the_basket_is_finished_once_every_round_is_closed() -> None:
    done = BasketRound(FIRST, RoundOutcome.DONE, 1_100.0, 11.0, FIRST, ())
    funded = BasketRound(SECOND, RoundOutcome.FUNDED, 1_100.0, 11.0, SECOND, ())

    assert not BASKET.finished((done,))
    assert not BASKET.finished((done, funded))
    assert BASKET.finished((done, BasketRound(SECOND, RoundOutcome.MISSED)))


def test_a_round_still_funding_keeps_the_basket_open() -> None:
    done = BasketRound(FIRST, RoundOutcome.DONE, 1_100.0, 11.0, FIRST, ())
    funding = BasketRound(SECOND, RoundOutcome.FUNDING, 1_100.0, 11.0, SECOND, (), usdc_before=1_100_000_000)

    assert not BASKET.finished((done, funding))


def test_a_funding_swap_counts_as_landed_once_the_usdc_left_the_wallet() -> None:
    funding = BasketRound(FIRST, RoundOutcome.FUNDING, 1_100.0, 11.0, FIRST, (), usdc_before=2_200_000_000)

    assert funding.landed(1_100_000_000)
    assert not funding.landed(2_200_000_000)
    assert not funding.landed(None)
