lazy from collections.abc import Mapping, Sequence
lazy from dataclasses import dataclass, replace
lazy from datetime import datetime, timedelta
lazy from typing import override

lazy import pytest

lazy from meme_scanner.domain.basket import BarSize, BasketRound, DipRule, PriceBar, RoundOutcome
lazy from meme_scanner.domain.trading import Currency, FillSource, Quote, Settlement, TradeSide
lazy from meme_scanner.pipeline.basket import BasketParts, BasketRunner
lazy from meme_scanner.pipeline.trader import AutoTrader, TradeMessenger, TradeParts
lazy from meme_scanner.pipeline.treasury import Treasury
lazy from meme_scanner.settings import TradeSettings
lazy from meme_scanner.sources.http import HttpGatewayError
lazy from meme_scanner.sources.ports import DailyChangeSource, PriceBarSource, SpotPriceSource, TradeWallet
lazy from meme_scanner.sources.swap import PaperWallet, SwapUnconfirmedError
lazy from meme_scanner.storage.baskets import StoredBasketBook
lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.trades import StoredTradeBook
lazy from tests.builders import Inbox, TradeMarket
lazy from tests.domain.test_basket import BASKET, DIP, FIRST, SECOND, bars
lazy from tests.pipeline.test_trader import PLAN

CALM = {c.address: 10.0 for c in BASKET.coins}
CRASH = DipRule(
    ema_hours=2, below_ema=0.2, volume_hours=1, volume_ratio=0.0, until=SECOND, bar=BarSize.MINUTE
)
DIP_BASKET = replace(BASKET, rounds=(FIRST,), entries=(DIP, CRASH))
CRASHING = bars([1.0] * 330 + [0.7] * 30, [100.0] * 360)
FLAT = bars([1.0] * 72, [100.0] * 72)
DIPPING = bars([1.0] * 66 + [0.9] * 6, [100.0] * 66 + [300.0] * 6)


class Charts(DailyChangeSource, PriceBarSource, SpotPriceSource):
    def __init__(
        self, changes: Mapping[str, float], dips: dict[str, tuple[PriceBar, ...]] | None = None
    ) -> None:
        self.changes_pct = dict(changes)
        self.dips = dips
        self.crashes: dict[str, tuple[PriceBar, ...]] = {}
        self.live: dict[str, float] = {}
        self.unreachable: set[str] = set()

    @override
    async def changes(self, mints: Sequence[str]) -> dict[str, float]:
        return {m: self.changes_pct[m] for m in mints if m in self.changes_pct}

    @override
    async def prices(self, mints: Sequence[str]) -> dict[str, float]:
        return {m: self.live[m] for m in mints if m in self.live}

    @override
    async def bars(self, mint: str, size: BarSize, count: int) -> tuple[PriceBar, ...]:
        if mint in self.unreachable:
            message = f"no chart for {mint}"
            raise HttpGatewayError(message)
        shapes = self.crashes if size is BarSize.MINUTE else self.dips or {}
        return shapes.get(mint, FLAT)[-count:]


class PowerCutError(Exception):
    pass


class FailingMarket(TradeMarket):
    def __init__(self, cut_at: str) -> None:
        super().__init__()
        self._cut_at = cut_at

    @override
    async def quote(self, input_mint: str, output_mint: str, amount: int, *, slippage_bps: int) -> Quote:
        if output_mint == self._cut_at:
            raise PowerCutError(output_mint)
        return await super().quote(input_mint, output_mint, amount, slippage_bps=slippage_bps)


UNCONFIRMED = "Unconfirmed"


class Ledger(TradeWallet):
    def __init__(self, usdc: float) -> None:
        self.balances: dict[str, int] = {Currency.USDC: Currency.USDC.raw(usdc), Currency.SOL: 0}
        self.lands = True
        self.confirms = True

    @property
    @override
    def address(self) -> str:
        return "ledger"

    @property
    @override
    def live(self) -> bool:
        return False

    @override
    async def settle(self, quote: Quote) -> Settlement:
        if self.lands:
            self.balances[quote.input_mint] = self.balances.get(quote.input_mint, 0) - quote.in_amount
            self.balances[quote.output_mint] = self.balances.get(quote.output_mint, 0) + quote.out_amount
        if not self.confirms:
            raise SwapUnconfirmedError(UNCONFIRMED)
        return quote.settled_as_quoted(None, FillSource.PAPER)

    @override
    async def available(self, mint: str, recorded: int) -> int:
        return recorded

    @override
    async def lamports(self) -> int | None:
        return self.balances[Currency.SOL]

    @override
    async def token_balance(self, mint: str) -> int | None:
        return self.balances.get(mint, 0)


class CutBeforeSaving(StoredBasketBook):
    def __init__(self, database: Database, outcome: RoundOutcome) -> None:
        super().__init__(database, live=False)
        self._outcome = outcome

    @override
    async def save(self, basket_round: BasketRound) -> None:
        if basket_round.outcome is self._outcome:
            raise PowerCutError(basket_round.outcome)
        await super().save(basket_round)


@dataclass(frozen=True, slots=True)
class Faults:
    wallet: TradeWallet
    rounds: StoredBasketBook | None = None


def runner_at(
    database: Database,
    market: TradeMarket,
    inbox: Inbox,
    clock: list[datetime],
    changes: Charts,
    faults: Faults | None = None,
) -> BasketRunner:
    messenger = TradeMessenger(inbox, live=False)
    wallet = PaperWallet() if faults is None else faults.wallet
    rounds = None if faults is None else faults.rounds
    trades = StoredTradeBook(database, live=False)
    settings = TradeSettings()
    trader = AutoTrader(TradeParts(market, wallet, trades, messenger), PLAN, settings, lambda: clock[0])
    parts = BasketParts(
        trader=trader,
        treasury=Treasury(market, wallet, messenger, settings),
        changes=changes,
        bars=changes,
        spot=changes,
        rounds=rounds or StoredBasketBook(database, live=False),
        trades=trades,
        messenger=messenger,
    )
    basket = BASKET if changes.dips is None else DIP_BASKET
    return BasketRunner(parts, basket, settings, lambda: clock[0])


def fundings(market: TradeMarket) -> int:
    return market.quotes.count((Currency.USDC, Currency.SOL))


async def bought(database: Database) -> dict[str, float]:
    fills = await StoredTradeBook(database, live=False).fills()
    return {f.symbol: f.sol for f in fills if f.side is TradeSide.BUY}


async def test_each_round_funds_its_share_and_buys_every_coin_by_weight(database: Database) -> None:
    market, inbox, clock = TradeMarket(), Inbox(), [FIRST - timedelta(minutes=1)]
    runner = runner_at(database, market, inbox, clock, Charts(CALM))

    await runner.step()
    early = fundings(market)
    clock[0] = FIRST
    await runner.step()
    first = await bought(database)
    clock[0] = SECOND + timedelta(minutes=5)
    await runner.step()

    assert early == 0
    assert first == pytest.approx(
        {"GTA6": 3.3, "GATO": 2.75, "DacityCoin": 1.65, "Dacity": 1.65, "CYBERLEEK": 1.65}
    )
    assert fundings(market) == 2
    rounds = await StoredBasketBook(database, live=False).rounds()
    assert [(r.outcome, r.funded_usd) for r in rounds] == [(RoundOutcome.DONE, 1_100.0)] * 2
    assert await runner.finished()


async def test_a_coin_up_more_than_half_in_a_day_is_skipped_and_its_weight_shared(database: Database) -> None:
    market, inbox, clock = TradeMarket(), Inbox(), [FIRST]
    runner = runner_at(database, market, inbox, clock, Charts(CALM | {"GatoMint": 80.0}))

    await runner.step()

    assert await bought(database) == pytest.approx(
        {"GTA6": 4.4, "DacityCoin": 2.2, "Dacity": 2.2, "CYBERLEEK": 2.2}
    )
    assert any("GATO" in m and "skipped" in m for m in inbox.messages)


async def test_when_every_coin_pumped_the_money_stays_usdc_and_rolls_to_the_next_round(
    database: Database,
) -> None:
    market, inbox, clock = TradeMarket(), Inbox(), [FIRST]
    changes = Charts(dict.fromkeys(CALM, 120.0))
    runner = runner_at(database, market, inbox, clock, changes)

    await runner.step()
    skipped = fundings(market)
    changes.changes_pct = dict(CALM)
    clock[0] = SECOND
    await runner.step()

    assert skipped == 0
    rounds = await StoredBasketBook(database, live=False).rounds()
    assert [(r.outcome, r.funded_usd) for r in rounds] == [
        (RoundOutcome.SKIPPED, 0.0),
        (RoundOutcome.DONE, 2_200.0),
    ]


async def test_a_round_more_than_30_minutes_late_is_missed_and_its_money_rolls_forward(
    database: Database,
) -> None:
    market, inbox, clock = TradeMarket(), Inbox(), [FIRST + timedelta(minutes=31)]
    runner = runner_at(database, market, inbox, clock, Charts(CALM))

    await runner.step()
    missed = fundings(market)
    clock[0] = SECOND + timedelta(minutes=30)
    await runner.step()

    assert missed == 0
    rounds = await StoredBasketBook(database, live=False).rounds()
    assert [(r.outcome, r.funded_usd) for r in rounds] == [
        (RoundOutcome.MISSED, 0.0),
        (RoundOutcome.DONE, 2_200.0),
    ]


async def test_a_restart_mid_round_neither_funds_again_nor_buys_a_coin_twice(database: Database) -> None:
    broken, healthy, inbox, clock = FailingMarket("DacityMint"), TradeMarket(), Inbox(), [FIRST]

    with pytest.raises(PowerCutError):
        await runner_at(database, broken, inbox, clock, Charts(CALM)).step()
    before = await bought(database)
    clock[0] = FIRST + timedelta(minutes=2)
    await runner_at(database, healthy, inbox, clock, Charts(CALM)).step()

    assert sorted(before) == ["DacityCoin", "GATO", "GTA6"]
    assert fundings(broken) + fundings(healthy) == 1
    fills = await StoredTradeBook(database, live=False).fills()
    assert sorted(f.symbol for f in fills) == ["CYBERLEEK", "Dacity", "DacityCoin", "GATO", "GTA6"]
    (done,) = await StoredBasketBook(database, live=False).rounds()
    assert done.outcome is RoundOutcome.DONE


async def test_a_coin_that_cannot_be_bought_is_given_up_after_the_lateness_window(database: Database) -> None:
    market, inbox, clock = TradeMarket(), Inbox(), [FIRST]
    market.dead.add("LeekMint")
    runner = runner_at(database, market, inbox, clock, Charts(CALM))

    await runner.step()
    (open_round,) = await StoredBasketBook(database, live=False).rounds()
    clock[0] = FIRST + timedelta(minutes=30)
    await runner.step()

    assert open_round.outcome is RoundOutcome.FUNDED
    (closed,) = await StoredBasketBook(database, live=False).rounds()
    assert closed.outcome is RoundOutcome.DONE
    assert "CYBERLEEK" not in await bought(database)
    assert any("gave up on CYBERLEEK" in m for m in inbox.messages)


FIVE = ["CYBERLEEK", "Dacity", "DacityCoin", "GATO", "GTA6"]


async def test_a_crash_right_after_the_funding_swap_does_not_fund_the_round_again(database: Database) -> None:
    market, inbox, clock, wallet = TradeMarket(), Inbox(), [FIRST], Ledger(2_200.0)
    cut = CutBeforeSaving(database, RoundOutcome.FUNDED)

    with pytest.raises(PowerCutError):
        await runner_at(database, market, inbox, clock, Charts(CALM), Faults(wallet, cut)).step()
    clock[0] = FIRST + timedelta(minutes=5)
    await runner_at(database, market, inbox, clock, Charts(CALM), Faults(wallet)).step()

    assert fundings(market) == 1
    assert wallet.balances[Currency.USDC] == Currency.USDC.raw(1_100.0)
    assert sorted(await bought(database)) == FIVE


async def test_an_unconfirmed_funding_swap_that_landed_is_not_repeated(database: Database) -> None:
    market, inbox, clock, wallet = TradeMarket(), Inbox(), [FIRST], Ledger(2_200.0)
    wallet.confirms = False
    runner = runner_at(database, market, inbox, clock, Charts(CALM), Faults(wallet))

    await runner.step()
    wallet.confirms = True
    clock[0] = FIRST + timedelta(minutes=1)
    await runner.step()
    waiting = await bought(database)
    clock[0] = FIRST + timedelta(minutes=4)
    await runner.step()

    assert waiting == {}
    assert fundings(market) == 1
    assert wallet.balances[Currency.USDC] == Currency.USDC.raw(1_100.0)
    assert sorted(await bought(database)) == FIVE
    (done,) = await StoredBasketBook(database, live=False).rounds()
    assert done.outcome is RoundOutcome.DONE


async def test_an_unconfirmed_funding_swap_that_never_landed_is_retried_after_the_grace(
    database: Database,
) -> None:
    market, inbox, clock, wallet = TradeMarket(), Inbox(), [FIRST], Ledger(2_200.0)
    wallet.lands, wallet.confirms = False, False
    runner = runner_at(database, market, inbox, clock, Charts(CALM), Faults(wallet))

    await runner.step()
    wallet.lands, wallet.confirms = True, True
    clock[0] = FIRST + timedelta(minutes=4)
    await runner.step()

    assert fundings(market) == 2
    assert wallet.balances[Currency.USDC] == Currency.USDC.raw(1_100.0)
    assert sorted(await bought(database)) == FIVE


async def test_with_a_dip_rule_each_coin_is_bought_only_once_it_dips(database: Database) -> None:
    market, inbox, clock = TradeMarket(), Inbox(), [FIRST]
    charts = Charts(CALM, {"GtaMint": DIPPING})
    runner = runner_at(database, market, inbox, clock, charts)

    await runner.step()
    first = await bought(database)
    charts.dips = {"GatoMint": DIPPING}
    clock[0] = FIRST + timedelta(hours=1)
    await runner.step()

    assert fundings(market) == 1
    assert first == pytest.approx({"GTA6": 6.6})
    assert await bought(database) == pytest.approx({"GTA6": 6.6, "GATO": 5.5})
    assert any("GTA6 is 5% below its 24h average on 1h bars" in m for m in inbox.messages)
    (waiting,) = await StoredBasketBook(database, live=False).rounds()
    assert waiting.outcome is RoundOutcome.FUNDED


async def test_coins_that_never_dip_are_bought_when_the_dip_window_ends(database: Database) -> None:
    market, inbox, clock = TradeMarket(), Inbox(), [FIRST]
    charts = Charts(CALM, {})
    charts.unreachable.add("LeekMint")
    runner = runner_at(database, market, inbox, clock, charts)

    await runner.step()
    before = await bought(database)
    clock[0] = FIRST + timedelta(hours=2)
    await runner.step()
    still = await bought(database)
    clock[0] = SECOND
    await runner.step()

    assert before == still == {}
    assert sorted(await bought(database)) == FIVE
    (done,) = await StoredBasketBook(database, live=False).rounds()
    assert done.outcome is RoundOutcome.DONE
    assert await runner.finished()


async def test_a_coin_is_bought_when_any_of_the_dip_rules_fires(database: Database) -> None:
    market, inbox, clock = TradeMarket(), Inbox(), [FIRST]
    charts = Charts(CALM, {})
    charts.crashes = {"LeekMint": CRASHING}
    runner = runner_at(database, market, inbox, clock, charts)

    await runner.step()

    assert await bought(database) == pytest.approx({"CYBERLEEK": 3.3})
    assert any("CYBERLEEK is 20% below its 2h average on 1m bars:" in m for m in inbox.messages)


async def test_a_crash_in_the_live_price_is_bought_before_the_candle_shows_it(database: Database) -> None:
    market, inbox, clock = TradeMarket(), Inbox(), [FIRST]
    charts = Charts(CALM, {})
    charts.crashes = {"GatoMint": bars([1.0] * 360, [100.0] * 360)}
    charts.live = {"GatoMint": 0.7}
    runner = runner_at(database, market, inbox, clock, charts)

    await runner.step()

    assert await bought(database) == pytest.approx({"GATO": 5.5})
    assert any("GATO is 20% below its 2h average on 1m bars:" in m for m in inbox.messages)
