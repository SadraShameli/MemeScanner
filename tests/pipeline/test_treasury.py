lazy from typing import override

lazy import pytest

lazy from meme_scanner.domain.trading import Conversion, Currency, FillSource, Quote, Settlement
lazy from meme_scanner.pipeline.trader import TradeMessenger
lazy from meme_scanner.pipeline.treasury import NotEnoughUsdcError, ParkAmountError, Treasury
lazy from meme_scanner.settings import TradeSettings
lazy from meme_scanner.sources.helius import TokenBalanceUnknownError
lazy from meme_scanner.sources.ports import TradeWallet
lazy from meme_scanner.sources.swap import PaperWallet
lazy from tests.builders import Inbox, TradeMarket

SIGNATURE = "Sig"


class HeldWallet(TradeWallet):
    def __init__(self, sol: float, shares: float = 0.0, usdc: float = 0.0) -> None:
        self._lamports = Currency.SOL.raw(sol)
        self._balances = {
            Currency.JL_USDC: Currency.JL_USDC.raw(shares),
            Currency.USDC: Currency.USDC.raw(usdc),
        }

    @property
    @override
    def address(self) -> str:
        return "Owner"

    @property
    @override
    def live(self) -> bool:
        return True

    @override
    async def settle(self, quote: Quote) -> Settlement:
        return quote.settled_as_quoted(SIGNATURE, FillSource.PAPER)

    @override
    async def available(self, mint: str, recorded: int) -> int:
        return recorded

    @override
    async def lamports(self) -> int | None:
        return self._lamports

    @override
    async def token_balance(self, mint: str) -> int | None:
        return self._balances.get(Currency(mint)) if mint in set(Currency) else None


class UnreadableWallet(HeldWallet):
    @override
    async def token_balance(self, mint: str) -> int | None:
        raise TokenBalanceUnknownError(self.address, mint, "Node is behind")


def treasury_of(wallet: TradeWallet, market: TradeMarket, inbox: Inbox) -> Treasury:
    return Treasury(market, wallet, TradeMessenger(inbox, live=wallet.live), TradeSettings())


async def test_funding_swaps_dollars_of_usdc_into_sol() -> None:
    market, inbox = TradeMarket(), Inbox()

    funded = await treasury_of(PaperWallet(), market, inbox).fund(150.0)

    assert funded == Conversion(usd=150.0, sol=1.5, signature=None)
    assert market.quotes == [(Currency.USDC, Currency.SOL)]
    assert market.slippage_caps == [TradeSettings().stable_slippage_bps]
    assert any("PAPER FUND: 150.00 USDC for 1.500 SOL" in m for m in inbox.messages)


async def test_a_sweep_swaps_every_sol_above_the_fee_reserve_back_to_usdc() -> None:
    market, inbox = TradeMarket(), Inbox()

    swept = await treasury_of(HeldWallet(3.6), market, inbox).sweep()

    assert swept is not None
    assert (swept.usd, swept.sol, swept.signature) == (pytest.approx(300.0), pytest.approx(3.0), SIGNATURE)
    assert market.quotes == [(Currency.SOL, Currency.USDC)]
    assert market.slippage_caps == [TradeSettings().stable_slippage_bps]
    assert any("0.600 SOL kept for fees" in m for m in inbox.messages)
    assert any(f"solscan.io/tx/{SIGNATURE}" in m for m in inbox.messages)


async def test_nothing_is_swept_when_the_wallet_holds_no_more_than_the_reserve() -> None:
    market, inbox = TradeMarket(), Inbox()

    swept = await treasury_of(HeldWallet(0.6), market, inbox).sweep()

    assert swept is None
    assert market.quotes == []


async def test_a_paper_sweep_says_what_it_would_do_without_a_balance_to_read() -> None:
    market, inbox = TradeMarket(), Inbox()

    swept = await treasury_of(PaperWallet(), market, inbox).sweep()

    assert swept is None
    assert market.quotes == []
    assert any("would swap every SOL above 0.600 SOL" in m for m in inbox.messages)


SHARE_USD = 1.07


async def test_parking_swaps_dollars_of_usdc_into_jupiter_lend_shares() -> None:
    market, inbox = TradeMarket(), Inbox()
    market.usd[Currency.JL_USDC] = SHARE_USD

    parked = await treasury_of(PaperWallet(), market, inbox).park(107.0)

    assert (parked.usdc, parked.shares, parked.signature) == (107.0, pytest.approx(100.0), None)
    assert market.quotes == [(Currency.USDC, Currency.JL_USDC)]
    assert market.slippage_caps == [TradeSettings().stable_slippage_bps]
    assert any("PAPER PARK: 107.00 USDC for 100.00 jlUSDC" in m for m in inbox.messages)


async def test_unparking_swaps_every_share_back_to_usdc() -> None:
    market, inbox = TradeMarket(), Inbox()
    market.usd[Currency.JL_USDC] = SHARE_USD

    unparked = await treasury_of(HeldWallet(0.6, shares=100.0), market, inbox).unpark()

    assert unparked is not None
    assert (unparked.usdc, unparked.shares, unparked.signature) == (pytest.approx(107.0), 100.0, SIGNATURE)
    assert market.quotes == [(Currency.JL_USDC, Currency.USDC)]
    assert market.slippage_caps == [TradeSettings().stable_slippage_bps]
    assert any(f"solscan.io/tx/{SIGNATURE}" in m for m in inbox.messages)


async def test_nothing_is_unparked_when_the_wallet_holds_no_shares() -> None:
    market, inbox = TradeMarket(), Inbox()

    unparked = await treasury_of(HeldWallet(0.6), market, inbox).unpark()

    assert unparked is None
    assert market.quotes == []
    assert any("holds no jlUSDC" in m for m in inbox.messages)


async def test_a_paper_unpark_says_what_it_would_do_without_a_balance_to_read() -> None:
    market, inbox = TradeMarket(), Inbox()

    unparked = await treasury_of(PaperWallet(), market, inbox).unpark()

    assert unparked is None
    assert market.quotes == []
    assert any("would swap every jlUSDC back to USDC" in m for m in inbox.messages)


async def test_parking_refuses_an_amount_that_is_not_above_zero() -> None:
    market, inbox = TradeMarket(), Inbox()

    with pytest.raises(ParkAmountError, match="above zero"):
        await treasury_of(HeldWallet(0.6, usdc=500.0), market, inbox).park(0.0)

    assert market.quotes == []


async def test_parking_refuses_more_usdc_than_the_wallet_holds() -> None:
    market, inbox = TradeMarket(), Inbox()

    with pytest.raises(NotEnoughUsdcError, match=r"holds 50\.00 USDC"):
        await treasury_of(HeldWallet(0.6, usdc=50.0), market, inbox).park(107.0)

    assert market.quotes == []


async def test_an_unknown_share_balance_stops_the_unpark_before_any_swap() -> None:
    market, inbox = TradeMarket(), Inbox()

    with pytest.raises(TokenBalanceUnknownError):
        await treasury_of(UnreadableWallet(0.6, shares=100.0), market, inbox).unpark()

    assert market.quotes == []
