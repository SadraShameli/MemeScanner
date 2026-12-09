lazy import asyncio
lazy from collections.abc import Callable, Mapping, Sequence
lazy from dataclasses import replace
lazy from datetime import UTC, datetime, timedelta
lazy from typing import override

lazy import pytest

lazy from meme_scanner.domain.trading import (
    ExitReason,
    FillSource,
    LaunchedCoin,
    LaunchEntry,
    Quote,
    Settlement,
    Strategy,
    TradePlan,
    TradeRules,
    TradeSide,
    TrailingStop,
)
lazy from meme_scanner.pipeline.trader import (
    AutoTrader,
    LaunchWatch,
    MomentumScout,
    PriceImpactTooHighError,
    TradeMessenger,
    TradeParts,
)
lazy from meme_scanner.settings import MomentumSettings, TradeSettings
lazy from meme_scanner.sources.ports import LaunchSource, TradeWallet
lazy from meme_scanner.sources.swap import PaperWallet
lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.launches import StoredLaunchWatchBook
lazy from meme_scanner.storage.trades import StoredTradeBook
lazy from tests.builders import COIN_DECIMALS, DEFAULT_COIN_USD, GTA_THEME, SOL_USD, Inbox, TradeMarket

START = datetime(2026, 11, 13, tzinfo=UTC)
TRAIL_FROM = START + timedelta(days=2)
MINT = "GatoMint"
RELEASE_RUN = TradeRules(
    take_profit_multiple=1.4,
    take_profit_share=0.5,
    stop_multiple=0.7,
    exit_by=START + timedelta(days=6),
    max_price_impact=0.03,
    trail=TrailingStop(start=TRAIL_FROM, drop=0.15, crash_drop=0.30, check_every=timedelta(hours=1)),
)
MOMENTUM = TradeRules(
    take_profit_multiple=3.0,
    take_profit_share=1.0,
    stop_multiple=None,
    exit_by=START + timedelta(days=5),
    max_price_impact=0.05,
    max_hold=timedelta(hours=24),
)
PLAN = TradePlan(RELEASE_RUN, MOMENTUM, LaunchEntry(multiple=5.0, buy_until=START + timedelta(days=4)))
STAKE_USD = 40.0
LAUNCH_USD = 0.000_01


def trader_at(
    database: Database,
    market: TradeMarket,
    inbox: Inbox,
    clock: list[datetime],
    scout: MomentumScout | None = None,
    *,
    wallet: TradeWallet | None = None,
) -> AutoTrader:
    parts = TradeParts(
        market,
        PaperWallet() if wallet is None else wallet,
        StoredTradeBook(database, live=False),
        TradeMessenger(inbox, live=False),
        scout,
    )
    return AutoTrader(parts, PLAN, TradeSettings(), lambda: clock[0])


class ShortChangedWallet(PaperWallet):
    @override
    async def available(self, mint: str, recorded: int) -> int:
        return recorded * 999 // 1000


async def test_a_full_sell_closes_the_holding_when_the_wallet_received_less_than_quoted(
    database: Database,
) -> None:
    market, inbox, clock = TradeMarket(), Inbox(), [START]
    parts = TradeParts(
        market, ShortChangedWallet(), StoredTradeBook(database, live=False), TradeMessenger(inbox, live=False)
    )
    trader = AutoTrader(parts, PLAN, TradeSettings(), lambda: clock[0])

    await trader.buy(MINT, "GATO", 1.0)
    await trader.sell(MINT)

    assert await StoredTradeBook(database, live=False).holdings() == ()


async def test_a_trader_without_a_launch_budget_does_not_announce_the_momentum_rule(
    database: Database,
) -> None:
    market, inbox, clock = TradeMarket(), Inbox(), [START]
    stop = asyncio.Event()
    stop.set()

    await trader_at(database, market, inbox, clock).run_until(stop)

    (started,) = inbox.messages
    assert "not buying launches" in started
    assert "launch momentum" not in started
    assert "release run-up" in started


async def test_the_trader_takes_half_at_profit_then_sells_the_rest_at_the_final_exit(
    database: Database,
) -> None:
    market, inbox, clock = TradeMarket(), Inbox(), [START]
    trader = trader_at(database, market, inbox, clock)

    await trader.buy(MINT, "GATO", 1.0)
    market.usd[MINT] = 0.015
    profit = await trader.step()
    again = await trader.step()
    clock[0] = RELEASE_RUN.exit_by
    final = await trader.step()

    book = StoredTradeBook(database, live=False)
    assert [f.reason for f in profit] == [ExitReason.TAKE_PROFIT]
    assert again == ()
    assert [f.reason for f in final] == [ExitReason.DEADLINE]
    assert await book.holdings() == ()
    fills = await book.fills()
    assert [f.side for f in fills] == [TradeSide.BUY, TradeSide.SELL, TradeSide.SELL]
    assert sum(f.sol for f in fills if f.side is TradeSide.SELL) == pytest.approx(1.5)
    assert any("take profit hit" in m for m in inbox.messages)


async def test_a_stop_sells_everything_and_a_thin_market_refuses_the_buy(database: Database) -> None:
    market, inbox, clock = TradeMarket(), Inbox(), [START]
    trader = trader_at(database, market, inbox, clock)

    await trader.buy(MINT, "GATO", 1.0)
    market.usd[MINT] = 0.006
    stopped = await trader.step()
    market.impact = 0.2

    assert [f.reason for f in stopped] == [ExitReason.STOP]
    with pytest.raises(PriceImpactTooHighError):
        await trader.buy(MINT, "GATO", 50.0)


async def test_the_trailing_peak_is_stored_each_cycle_and_survives_a_restart(database: Database) -> None:
    market, inbox, clock = TradeMarket(), Inbox(), [START]
    await trader_at(database, market, inbox, clock).buy(MINT, "GATO", 1.0)
    clock[0] = TRAIL_FROM
    market.usd[MINT] = 0.02

    tracked = await trader_at(database, market, inbox, clock).step()
    (held,) = await StoredTradeBook(database, live=False).holdings()
    clock[0] = TRAIL_FROM + timedelta(hours=1)
    market.usd[MINT] = 0.016
    sold = await trader_at(database, market, inbox, clock).step()

    assert tracked == ()
    assert (held.peak_price_usd, held.trail_checked_at) == (0.02, TRAIL_FROM)
    assert [f.reason for f in sold] == [ExitReason.TRAILING_STOP]
    assert sold[0].sol == pytest.approx(1.6)


async def test_a_crash_from_the_peak_sells_between_hourly_checks(database: Database) -> None:
    market, inbox, clock = TradeMarket(), Inbox(), [TRAIL_FROM]
    trader = trader_at(database, market, inbox, clock)
    await trader.buy(MINT, "GATO", 1.0)
    market.usd[MINT] = 0.02
    await trader.step()

    clock[0] = TRAIL_FROM + timedelta(minutes=10)
    market.usd[MINT] = 0.015
    dipped = await trader.step()
    market.usd[MINT] = 0.0139
    crashed = await trader.step()

    assert dipped == ()
    assert [f.reason for f in crashed] == [ExitReason.CRASH]


async def test_a_trailing_sale_that_cannot_be_quoted_is_retried_on_the_next_cycle(database: Database) -> None:
    market, inbox, clock = TradeMarket(), Inbox(), [TRAIL_FROM]
    trader = trader_at(database, market, inbox, clock)
    await trader.buy(MINT, "GATO", 1.0)
    await trader.step()

    clock[0] = TRAIL_FROM + timedelta(hours=1)
    market.usd[MINT] = 0.008
    market.no_bids.add(MINT)
    failed = await trader.step()
    (kept,) = await StoredTradeBook(database, live=False).holdings()
    clock[0] += timedelta(minutes=1)
    market.usd[MINT] = 0.0084
    market.no_bids.clear()
    retried = await trader.step()

    assert failed == ()
    assert kept.trail_checked_at == TRAIL_FROM
    assert [f.reason for f in retried] == [ExitReason.TRAILING_STOP]


async def test_an_empty_sell_quote_is_never_recorded_as_a_sale_at_zero(database: Database) -> None:
    market, inbox, clock = TradeMarket(), Inbox(), [START]
    trader = trader_at(database, market, inbox, clock)
    await trader.buy(MINT, "GATO", 1.0)
    market.usd[MINT] = 0.006
    market.no_bids.add(MINT)

    failed = await trader.step()
    held = await StoredTradeBook(database, live=False).holdings()
    market.no_bids.clear()
    sold = await trader.step()

    assert failed == ()
    assert [h.tokens for h in held] == [10_000_000_000]
    assert any("could not sell GATO" in m for m in inbox.messages)
    assert [(f.reason, f.sol) for f in sold] == [(ExitReason.STOP, pytest.approx(0.6))]


async def test_a_coin_with_a_price_but_no_buyers_is_reported_once_then_written_off(
    database: Database,
) -> None:
    market, inbox, clock = TradeMarket(), Inbox(), [START]
    trader = trader_at(database, market, inbox, clock)
    await trader.buy(MINT, "GTAX", 0.25, Strategy.MOMENTUM)
    market.no_bids.add(MINT)
    clock[0] = START + timedelta(hours=24)
    attempts = TradeSettings().sell_failures_before_write_off

    stuck = [await trader.step() for _ in range(attempts - 1)]
    gave_up = await trader.step()

    assert all(fills == () for fills in stuck)
    assert sum("could not sell GTAX" in m for m in inbox.messages) == 1
    assert [(f.reason, f.sol) for f in gave_up] == [(ExitReason.WRITTEN_OFF, 0.0)]
    assert await StoredTradeBook(database, live=False).holdings() == ()


async def test_a_coin_that_dies_while_held_is_written_off_at_its_hold_limit(database: Database) -> None:
    market, inbox, clock = TradeMarket(), Inbox(), [START]
    trader = trader_at(database, market, inbox, clock)
    await trader.buy(MINT, "GTAX", 0.25, Strategy.MOMENTUM)
    market.dead.add(MINT)

    early = await trader.step()
    clock[0] = START + timedelta(hours=24)
    late = await trader.step()

    assert early == ()
    assert [(f.reason, f.sol) for f in late] == [(ExitReason.WRITTEN_OFF, 0.0)]
    assert await StoredTradeBook(database, live=False).holdings() == ()


POOL_USD = 8_000.0
SLICE_TOLERANCE = 1.05


def impact_of(tokens: int) -> float:
    value = tokens / 10**COIN_DECIMALS * DEFAULT_COIN_USD
    return value / (POOL_USD + value)


async def test_a_final_exit_sells_a_thin_pool_in_slices_and_keeps_the_rest_held(database: Database) -> None:
    market, inbox, clock = TradeMarket(), Inbox(), [START]
    trader = trader_at(database, market, inbox, clock)
    book = StoredTradeBook(database, live=False)
    await trader.buy(MINT, "GATO", 1.0)
    (bought,) = await book.holdings()
    market.depth_usd[MINT] = POOL_USD
    clock[0] = RELEASE_RUN.exit_by

    first = await trader.step()
    (kept,) = await book.holdings()
    rest = [await trader.step() for _ in range(TradeSettings().max_slices)]
    sold = [f for fills in (first, *rest) for f in fills]

    assert [f.reason for f in first] == [ExitReason.DEADLINE]
    assert 0 < first[0].tokens < bought.tokens
    assert kept.tokens == bought.tokens - first[0].tokens
    assert sum(f.tokens for f in sold) == bought.tokens
    assert max(impact_of(f.tokens) for f in sold) <= TradeSettings().slice_impact * SLICE_TOLERANCE
    assert await book.holdings() == ()
    assert set(market.slippage_caps[1:]) == {TradeSettings().patient_slippage_bps}


def no_buyers(market: TradeMarket) -> None:
    market.no_bids.add(MINT)


def no_price_and_no_route(market: TradeMarket) -> None:
    market.dead.add(MINT)


@pytest.mark.parametrize("break_market", [no_buyers, no_price_and_no_route])
async def test_a_final_exit_slice_that_fails_is_retried_and_never_written_off(
    database: Database, break_market: Callable[[TradeMarket], None]
) -> None:
    market, inbox, clock = TradeMarket(), Inbox(), [START]
    trader = trader_at(database, market, inbox, clock)
    await trader.buy(MINT, "GATO", 1.0)
    break_market(market)
    clock[0] = RELEASE_RUN.exit_by
    attempts = TradeSettings().sell_failures_before_write_off

    stuck = [await trader.step() for _ in range(attempts + 1)]

    assert all(fills == () for fills in stuck)
    assert len(await StoredTradeBook(database, live=False).holdings()) == 1
    assert sum("could not sell" in m for m in inbox.messages) == 1


class MeasuredWallet(PaperWallet):
    def __init__(self, held: int) -> None:
        super().__init__()
        self.held = held

    @override
    async def token_balance(self, mint: str) -> int | None:
        return self.held


@pytest.mark.parametrize("break_market", [no_buyers, no_price_and_no_route])
async def test_after_the_patience_window_a_coin_still_in_the_wallet_is_retried_and_never_written_off(
    database: Database, break_market: Callable[[TradeMarket], None]
) -> None:
    market, inbox, clock = TradeMarket(), Inbox(), [START]
    trader = trader_at(database, market, inbox, clock, wallet=MeasuredWallet(held=1))
    await trader.buy(MINT, "GATO", 1.0)
    break_market(market)
    clock[0] = RELEASE_RUN.exit_by + TradeSettings().patience
    attempts = TradeSettings().sell_failures_before_write_off

    stuck = [await trader.step() for _ in range(attempts + 1)]

    assert all(fills == () for fills in stuck)
    assert len(await StoredTradeBook(database, live=False).holdings()) == 1
    assert sum("not written off" in m for m in inbox.messages) == 1


async def test_a_dead_coin_the_wallet_no_longer_holds_is_written_off(database: Database) -> None:
    market, inbox, clock = TradeMarket(), Inbox(), [START]
    trader = trader_at(database, market, inbox, clock, wallet=MeasuredWallet(held=0))
    await trader.buy(MINT, "GATO", 1.0)
    market.dead.add(MINT)
    clock[0] = RELEASE_RUN.exit_by + TradeSettings().patience

    (gone,) = await trader.step()

    assert (gone.reason, gone.sol) == (ExitReason.WRITTEN_OFF, 0.0)
    assert await StoredTradeBook(database, live=False).holdings() == ()


async def test_after_the_patience_window_a_final_exit_sells_the_rest_in_one_swap(database: Database) -> None:
    market, inbox, clock = TradeMarket(), Inbox(), [START]
    trader = trader_at(database, market, inbox, clock)
    book = StoredTradeBook(database, live=False)
    await trader.buy(MINT, "GATO", 1.0)
    (bought,) = await book.holdings()
    market.depth_usd[MINT] = POOL_USD
    clock[0] = RELEASE_RUN.exit_by + TradeSettings().patience

    (sold,) = await trader.step()

    assert sold.tokens == bought.tokens
    assert await book.holdings() == ()
    assert market.slippage_caps[-1] == TradeSettings().slippage_bps


async def test_a_hand_sale_is_one_swap_at_the_wide_cap_even_through_a_thin_pool(database: Database) -> None:
    market, inbox, clock = TradeMarket(), Inbox(), [START]
    trader = trader_at(database, market, inbox, clock)
    await trader.buy(MINT, "GATO", 1.0)
    (bought,) = await StoredTradeBook(database, live=False).holdings()
    market.depth_usd[MINT] = POOL_USD

    sold = await trader.sell(MINT)

    assert sold.tokens == bought.tokens
    assert market.slippage_caps == [TradeSettings().slippage_bps] * 2


class SlippedWallet(PaperWallet):
    @override
    async def settle(self, quote: Quote) -> Settlement:
        return Settlement("Sig", quote.out_amount * 99 // 100, quote.out_amount, FillSource.CHAIN)


async def test_a_trade_records_what_arrived_and_says_how_far_it_landed_from_the_quote(
    database: Database,
) -> None:
    market, inbox, clock = TradeMarket(), Inbox(), [START]
    parts = TradeParts(
        market, SlippedWallet(), StoredTradeBook(database, live=False), TradeMessenger(inbox, live=False)
    )
    trader = AutoTrader(parts, PLAN, TradeSettings(), lambda: clock[0])

    bought = await trader.buy(MINT, "GATO", 1.0)
    sold = await trader.sell(MINT)

    assert bought.tokens == 9_900_000_000
    assert sold.sol == pytest.approx(0.99 * 0.99)
    assert sum("-1.00% vs quote" in m for m in inbox.messages) == 2


class Launches(LaunchSource):
    def __init__(self, coins: Sequence[LaunchedCoin], first_prices: Mapping[str, float]) -> None:
        self._coins = tuple(coins)
        self._first_prices = dict(first_prices)

    @override
    async def search(self, queries: Sequence[str]) -> tuple[LaunchedCoin, ...]:
        return self._coins

    @override
    async def launch_price(self, coin: LaunchedCoin) -> float | None:
        return self._first_prices.get(coin.mint)


def launch(mint: str, name: str, age: timedelta, *, revoked: bool = True) -> LaunchedCoin:
    return LaunchedCoin(mint, mint.upper(), name, START - age, authorities_revoked=revoked)


def scout_of(
    database: Database, coins: Sequence[LaunchedCoin], settings: MomentumSettings | None = None
) -> MomentumScout:
    first = {c.mint: LAUNCH_USD for c in coins}
    watch = LaunchWatch(Launches(coins, first), StoredLaunchWatchBook(database))
    return MomentumScout(watch, GTA_THEME, settings or MomentumSettings(), STAKE_USD)


async def test_young_theme_launches_are_bought_once_at_5x_their_first_price(database: Database) -> None:
    coins = (
        launch("Rocket", "GTA Rocket", timedelta(minutes=20)),
        launch("Slow", "GTA Slow", timedelta(minutes=20)),
        launch("Late", "GTA Late", timedelta(hours=2)),
        launch("Cat", "Just a cat", timedelta(minutes=20)),
        launch("Frozen", "GTA Frozen", timedelta(minutes=20), revoked=False),
    )
    market, inbox, clock = TradeMarket(), Inbox(), [START]
    market.usd |= {"Rocket": 5 * LAUNCH_USD, "Slow": 4.9 * LAUNCH_USD, "Late": 9 * LAUNCH_USD}
    market.usd |= {"Cat": 9 * LAUNCH_USD, "Frozen": 9 * LAUNCH_USD}
    trader = trader_at(database, market, inbox, clock, scout_of(database, coins))

    await trader.discover_launches()
    bought = await trader.buy_launches()
    again = await trader.buy_launches()

    assert [(f.mint, f.sol) for f in bought] == [("Rocket", pytest.approx(0.4))]
    assert again == ()
    (held,) = await StoredTradeBook(database, live=False).holdings()
    assert (held.strategy, held.stake_usd) == (Strategy.MOMENTUM, pytest.approx(STAKE_USD))
    assert any("launch momentum" in m for m in inbox.messages)


async def test_a_launch_found_young_is_bought_when_it_reaches_5x_within_its_watch(database: Database) -> None:
    coins = (launch("Rocket", "GTA R", timedelta(0)), launch("Sleeper", "GTA S", timedelta(0)))
    market, inbox, clock = TradeMarket(), Inbox(), [START]
    market.usd |= {"Rocket": 2 * LAUNCH_USD, "Sleeper": 2 * LAUNCH_USD}
    trader = trader_at(database, market, inbox, clock, scout_of(database, coins))

    await trader.discover_launches()
    early = await trader.buy_launches()
    clock[0] = START + timedelta(hours=5)
    market.usd["Rocket"] = 6 * LAUNCH_USD
    bought = await trader.buy_launches()
    clock[0] = START + timedelta(hours=6, minutes=1)
    market.usd["Sleeper"] = 6 * LAUNCH_USD
    expired = await trader.buy_launches()

    assert (early, expired) == ((), ())
    assert [f.mint for f in bought] == ["Rocket"]


async def test_open_momentum_stakes_stop_at_the_dollar_cap(database: Database) -> None:
    coins = tuple(launch(m, f"GTA {m}", timedelta(minutes=10)) for m in ("One", "Two", "Three"))
    market, inbox, clock = TradeMarket(), Inbox(), [START]
    market.usd |= {c.mint: 6 * LAUNCH_USD for c in coins}
    capped = replace(MomentumSettings(), max_open_usd=2 * STAKE_USD)
    trader = trader_at(database, market, inbox, clock, scout_of(database, coins, capped))

    await trader.discover_launches()
    bought = await trader.buy_launches()

    assert len(bought) == 2


async def test_no_launch_is_bought_after_the_momentum_cutoff_or_through_a_thin_market(
    database: Database,
) -> None:
    coins = (launch("Rocket", "GTA Rocket", timedelta(minutes=10)),)
    market, inbox, clock = TradeMarket(), Inbox(), [PLAN.momentum_entry.buy_until]
    market.usd["Rocket"] = 6 * LAUNCH_USD
    trader = trader_at(database, market, inbox, clock, scout_of(database, coins))

    await trader.discover_launches()
    late = await trader.buy_launches()
    clock[0] = START
    market.impact = 0.06
    await trader.discover_launches()
    thin = await trader.buy_launches()

    assert (late, thin) == ((), ())


async def test_watched_launches_survive_a_restart_of_the_trader(database: Database) -> None:
    coins = (launch("Rocket", "GTA Rocket", timedelta(minutes=10)),)
    market, inbox, clock = TradeMarket(), Inbox(), [START]
    market.usd["Rocket"] = 2 * LAUNCH_USD
    first = trader_at(database, market, inbox, clock, scout_of(database, coins))

    await first.discover_launches()
    early = await first.buy_launches()
    clock[0] = START + timedelta(hours=2)
    market.usd["Rocket"] = 6 * LAUNCH_USD
    restarted = trader_at(database, market, inbox, clock, scout_of(database, coins))
    await restarted.discover_launches()
    bought = await restarted.buy_launches()

    assert early == ()
    assert [f.mint for f in bought] == ["Rocket"]


async def test_the_stream_and_the_price_poll_racing_for_one_launch_buy_it_once(database: Database) -> None:
    coins = (launch("Rocket", "GTA Rocket", timedelta(minutes=10)),)
    market, inbox, clock = TradeMarket(), Inbox(), [START]
    market.usd["Rocket"] = 6 * LAUNCH_USD
    trader = trader_at(database, market, inbox, clock, scout_of(database, coins))
    (watched,) = await trader.discover_launches()

    polled, streamed = await asyncio.gather(
        trader.buy_launches(), trader.buy_launch(watched, 6 * LAUNCH_USD, SOL_USD)
    )

    fills = await StoredTradeBook(database, live=False).fills()
    assert [f.mint for f in fills] == ["Rocket"]
    assert len(polled) + (streamed is not None) == 1


async def test_a_streamed_trigger_is_refused_once_bought_below_5x_or_after_the_cutoff(
    database: Database,
) -> None:
    coins = (launch("Rocket", "GTA Rocket", timedelta(minutes=10)),)
    market, inbox, clock = TradeMarket(), Inbox(), [START]
    market.usd["Rocket"] = 6 * LAUNCH_USD
    trader = trader_at(database, market, inbox, clock, scout_of(database, coins))
    (watched,) = await trader.discover_launches()

    low = await trader.buy_launch(watched, 4 * LAUNCH_USD, SOL_USD)
    bought = await trader.buy_launch(watched, 6 * LAUNCH_USD, SOL_USD)
    again = await trader.buy_launch(watched, 7 * LAUNCH_USD, SOL_USD)
    clock[0] = PLAN.momentum_entry.buy_until

    assert (low, again) == (None, None)
    assert bought is not None
    assert bought.sol == pytest.approx(STAKE_USD / SOL_USD)
    assert await trader.awaiting_entry() == ()
