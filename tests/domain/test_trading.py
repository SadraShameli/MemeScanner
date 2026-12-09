lazy from dataclasses import replace
lazy from datetime import UTC, datetime, timedelta

lazy import pytest

lazy from meme_scanner.domain.trading import (
    Currency,
    CurveLaunch,
    EmptyQuoteError,
    ExitReason,
    Holding,
    LaunchedCoin,
    LaunchEntry,
    PlannedExit,
    Quote,
    Strategy,
    TradePlan,
    TradeRules,
    TrailingStop,
    WatchedLaunch,
)
lazy from tests.builders import LIVE_SELL_AT, live_sell

NOW = datetime(2026, 11, 13, tzinfo=UTC)
TRAIL_FROM = NOW + timedelta(days=2)
TRAIL = TrailingStop(start=TRAIL_FROM, drop=0.15, crash_drop=0.30, check_every=timedelta(hours=1))
RULES = TradeRules(
    take_profit_multiple=1.4,
    take_profit_share=0.5,
    stop_multiple=0.7,
    exit_by=NOW + timedelta(days=6),
    max_price_impact=0.03,
    trail=TRAIL,
)
FIXED = replace(RULES, trail=None)
HELD = Holding("Mint", "GATO", 6, 1_000, 1.0, 1.0, NOW, took_profit=False, live=False)
MOMENTUM = TradeRules(
    take_profit_multiple=3.0,
    take_profit_share=1.0,
    stop_multiple=None,
    exit_by=NOW + timedelta(days=5),
    max_price_impact=0.05,
    max_hold=timedelta(hours=24),
)


def test_before_the_trail_starts_the_plan_takes_half_at_profit_once_and_stops_losses() -> None:
    assert HELD.review(1.2, NOW, RULES).planned is None
    assert HELD.review(1.4, NOW, RULES).planned == PlannedExit(ExitReason.TAKE_PROFIT, 0.5)
    assert replace(HELD, took_profit=True).review(2.0, NOW, RULES).planned is None
    assert HELD.review(0.7, NOW, RULES).planned == PlannedExit(ExitReason.STOP, 1.0)
    assert HELD.review(1.2, NOW, RULES).holding == HELD


def test_from_the_trail_start_the_take_profit_and_the_fixed_stop_no_longer_apply() -> None:
    assert HELD.review(1.4, TRAIL_FROM, RULES).planned is None
    assert HELD.review(0.5, TRAIL_FROM, RULES).planned is None


def test_the_first_price_at_the_trail_start_begins_the_peak() -> None:
    before = HELD.review(1.3, TRAIL_FROM - timedelta(minutes=1), RULES).holding
    started = HELD.review(1.3, TRAIL_FROM, RULES).holding

    assert (before.peak_price_usd, before.trail_checked_at) == (None, None)
    assert (started.peak_price_usd, started.trail_checked_at) == (1.3, TRAIL_FROM)


def test_the_trailing_stop_sells_everything_at_the_hourly_check_after_a_15_percent_drop() -> None:
    tracked = HELD.review(2.0, TRAIL_FROM, RULES).holding
    an_hour = TRAIL_FROM + timedelta(hours=1)

    assert tracked.review(1.71, an_hour, RULES).planned is None
    assert tracked.review(1.70, an_hour, RULES).planned == PlannedExit(ExitReason.TRAILING_STOP, 1.0)


def test_minute_noise_between_hourly_checks_neither_sells_nor_raises_the_peak() -> None:
    tracked = HELD.review(2.0, TRAIL_FROM, RULES).holding
    minute = TRAIL_FROM + timedelta(minutes=30)

    dip = tracked.review(1.5, minute, RULES)
    spike = tracked.review(3.0, minute, RULES)

    assert dip.planned is None
    assert dip.holding == tracked
    assert spike.holding.peak_price_usd == 2.0


def test_the_peak_rises_at_each_hourly_check_and_never_falls() -> None:
    first = HELD.review(2.0, TRAIL_FROM, RULES).holding
    higher = first.review(2.6, TRAIL_FROM + timedelta(hours=1), RULES).holding
    lower = higher.review(2.4, TRAIL_FROM + timedelta(hours=2), RULES).holding

    assert (higher.peak_price_usd, lower.peak_price_usd) == (2.6, 2.6)
    assert lower.trail_checked_at == TRAIL_FROM + timedelta(hours=2)


def test_a_30_percent_crash_from_the_peak_sells_on_any_cycle() -> None:
    tracked = HELD.review(2.0, TRAIL_FROM, RULES).holding
    minute = TRAIL_FROM + timedelta(minutes=5)

    assert tracked.review(1.41, minute, RULES).planned is None
    assert tracked.review(1.40, minute, RULES).planned == PlannedExit(ExitReason.CRASH, 1.0)


def test_everything_is_sold_at_the_final_exit_after_the_release() -> None:
    tracked = HELD.review(2.0, TRAIL_FROM, RULES).holding

    assert tracked.review(5.0, RULES.exit_by, RULES).planned == PlannedExit(ExitReason.DEADLINE, 1.0)
    assert tracked.review(None, RULES.exit_by, RULES).planned == PlannedExit(ExitReason.DEADLINE, 1.0)


def test_a_partial_sale_keeps_the_rest_and_remembers_the_profit_was_taken() -> None:
    half = HELD.after_sale(HELD.amount_for(0.5), ExitReason.TAKE_PROFIT)

    assert half is not None
    assert (half.tokens, half.took_profit) == (500, True)
    assert HELD.after_sale(HELD.amount_for(1.0), ExitReason.STOP) is None


def test_a_momentum_buy_sells_all_at_3x_has_no_stop_and_is_sold_after_a_day() -> None:
    bought = replace(HELD, strategy=Strategy.MOMENTUM)

    assert bought.review(0.01, NOW + timedelta(hours=1), MOMENTUM).planned is None
    assert bought.review(2.99, NOW + timedelta(hours=1), MOMENTUM).planned is None
    assert bought.review(3.0, NOW + timedelta(hours=1), MOMENTUM).planned == PlannedExit(
        ExitReason.TAKE_PROFIT, 1.0
    )
    assert bought.review(1.0, NOW + timedelta(hours=24), MOMENTUM).planned == PlannedExit(
        ExitReason.HOLD_LIMIT, 1.0
    )


def test_the_stake_of_a_holding_is_its_cost_in_dollars() -> None:
    assert replace(HELD, tokens=40_000_000_000_000, entry_price_usd=0.000_001).stake_usd == pytest.approx(
        40.0
    )


def test_a_launch_triggers_once_it_trades_at_the_entry_multiple_of_its_first_price() -> None:
    entry = LaunchEntry(multiple=5.0, buy_until=NOW + timedelta(days=4))
    launch = WatchedLaunch(LaunchedCoin("Mint", "GTAX", "GTA X", NOW, authorities_revoked=True), 0.000_01)

    assert not entry.triggered(launch, 0.000_049)
    assert entry.triggered(launch, 0.000_05)
    assert entry.open(NOW)
    assert not entry.open(entry.buy_until)


def test_a_launch_that_already_ran_past_the_ceiling_is_not_bought() -> None:
    entry = LaunchEntry(multiple=1.0, buy_until=NOW + timedelta(days=4), ceiling=1.5)
    launch = WatchedLaunch(
        LaunchedCoin("Mint", "GTAFY", "GTAFICATION", NOW, authorities_revoked=True), 0.000_01
    )

    assert not entry.triggered(launch, 0.000_009_9)
    assert entry.triggered(launch, 0.000_01)
    assert entry.triggered(launch, 0.000_015)
    assert not entry.triggered(launch, 0.000_118)
    assert "between 1x and 1.5x their first price" in entry.describe()


def test_the_plan_describes_the_trail_the_final_exit_and_the_momentum_rule() -> None:
    entry = LaunchEntry(multiple=5.0, buy_until=NOW + timedelta(days=4))

    text = TradePlan(RULES, MOMENTUM, entry).describe()

    assert "release run-up: take 50% at 1.40x, stop at 0.70x" in text
    assert "from Sun 15 Nov 00:00 UTC sell all 15% below the peak (checked every 1h)" in text
    assert "or 30% below it at any time" in text
    assert "everything sold by Thu 19 Nov 00:00 UTC" in text
    assert "launch momentum: buy theme launches at 5x their first price, none after Tue 17 Nov" in text
    assert "take 100% at 3.00x, no stop, sell after 24h" in text


def test_a_quote_that_returns_nothing_is_refused() -> None:
    with pytest.raises(EmptyQuoteError):
        Quote(Currency.SOL, "Mint", 1_000, 0, 0.0, b"{}")


def test_currencies_convert_between_whole_and_raw_amounts() -> None:
    assert Currency.USDC.raw(1_100.0) == 1_100_000_000
    assert Currency.SOL.amount(600_000_000) == 0.6


VICE = LaunchedCoin("ViceMint", "VICE", "GTA Vice", NOW, authorities_revoked=True)
SOL_USD = 80.0


def test_a_curve_launch_is_priced_at_its_creators_buy_or_at_the_curve_when_nobody_bought() -> None:
    bought = CurveLaunch(VICE, 0.790123455, 27_534_883.660147, 30.79, 1.0e9)
    bare = CurveLaunch(VICE, 0.0, 0.0, 30.0, 1_073_000_000.0)

    assert bought.launch_price_sol == pytest.approx(2.8696e-8, rel=1e-4)
    assert bare.launch_price_sol == pytest.approx(30 / 1_073_000_000)
    assert bare.watched(SOL_USD).coin == VICE
    assert bare.watched(SOL_USD).launch_price_usd == pytest.approx(30 / 1_073_000_000 * SOL_USD)


def test_a_curve_trade_is_priced_from_the_reserves_it_leaves_and_knows_its_age() -> None:
    trade = live_sell("ViceMint")

    assert trade.price_sol == pytest.approx(34.631630334 / 929_497_101.182043)
    assert trade.sol == pytest.approx(1.011457127)
    assert trade.lag(LIVE_SELL_AT + timedelta(seconds=1.5)) == timedelta(seconds=1.5)


def test_a_watched_launch_reports_its_multiple_of_the_launch_price() -> None:
    launch = WatchedLaunch(VICE, 0.000_01)

    assert launch.multiple(0.000_052) == pytest.approx(5.2)
