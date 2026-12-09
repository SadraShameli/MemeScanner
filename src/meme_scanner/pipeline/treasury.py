lazy from meme_scanner.domain.trading import Conversion, Currency, Parking, Quote
lazy from meme_scanner.pipeline.trader import TradeMessenger
lazy from meme_scanner.settings import TradeSettings
lazy from meme_scanner.sources.ports import SwapVenue, TradeWallet


class ParkAmountError(Exception):
    def __init__(self, usd: float) -> None:
        super().__init__(f"cannot park {usd:,.2f} USDC: the amount must be above zero")


class NotEnoughUsdcError(Exception):
    def __init__(self, usd: float, held: float) -> None:
        super().__init__(f"cannot park {usd:,.2f} USDC: the wallet holds {held:,.2f} USDC")


class Treasury:
    def __init__(
        self, venue: SwapVenue, wallet: TradeWallet, messenger: TradeMessenger, settings: TradeSettings
    ) -> None:
        self._venue = venue
        self._wallet = wallet
        self._messenger = messenger
        self._settings = settings

    async def fund(self, usd: float) -> Conversion:
        return await self.settle(usd, await self.quote(usd))

    async def quote(self, usd: float) -> Quote:
        return await self._venue.quote(
            Currency.USDC,
            Currency.SOL,
            Currency.USDC.raw(usd),
            slippage_bps=self._settings.stable_slippage_bps,
        )

    async def settle(self, usd: float, quote: Quote) -> Conversion:
        settled = await self._wallet.settle(quote)
        funded = Conversion(usd=usd, sol=Currency.SOL.amount(settled.received), signature=settled.signature)
        await self._messenger.say(
            f"FUND: {usd:,.2f} USDC for {funded.sol:.3f} SOL{settled.note}", funded.signature
        )
        return funded

    async def usdc(self) -> int | None:
        return await self._wallet.token_balance(Currency.USDC)

    async def sweep(self) -> Conversion | None:
        reserve = self._settings.sol_reserve
        held = await self._wallet.lamports()
        if held is None:
            await self._messenger.say(
                f"SWEEP: would swap every SOL above {reserve:.3f} SOL back to USDC; "
                "a paper wallet holds no SOL to measure, so nothing was swapped"
            )
            return None
        spare = held - Currency.SOL.raw(reserve)
        if spare <= 0:
            await self._messenger.say(
                f"SWEEP: the wallet holds {Currency.SOL.amount(held):.3f} SOL, "
                f"no more than the {reserve:.3f} SOL fee reserve; nothing swept"
            )
            return None
        quote = await self._venue.quote(
            Currency.SOL, Currency.USDC, spare, slippage_bps=self._settings.stable_slippage_bps
        )
        settled = await self._wallet.settle(quote)
        swept = Conversion(
            usd=Currency.USDC.amount(settled.received),
            sol=Currency.SOL.amount(spare),
            signature=settled.signature,
        )
        await self._messenger.say(
            f"SWEEP: {swept.sol:.3f} SOL for {swept.usd:,.2f} USDC{settled.note}, "
            f"{reserve:.3f} SOL kept for fees",
            swept.signature,
        )
        return swept

    async def park(self, usd: float) -> Parking:
        if usd <= 0:
            raise ParkAmountError(usd)
        held = await self.usdc()
        if held is not None and held < Currency.USDC.raw(usd):
            raise NotEnoughUsdcError(usd, Currency.USDC.amount(held))
        quote = await self._venue.quote(
            Currency.USDC,
            Currency.JL_USDC,
            Currency.USDC.raw(usd),
            slippage_bps=self._settings.stable_slippage_bps,
        )
        settled = await self._wallet.settle(quote)
        parked = Parking(
            usdc=usd, shares=Currency.JL_USDC.amount(settled.received), signature=settled.signature
        )
        await self._messenger.say(
            f"PARK: {usd:,.2f} USDC for {parked.shares:,.2f} jlUSDC in Jupiter Lend{settled.note}",
            parked.signature,
        )
        return parked

    async def unpark(self) -> Parking | None:
        held = await self._wallet.token_balance(Currency.JL_USDC)
        if held is None:
            await self._messenger.say(
                "UNPARK: would swap every jlUSDC back to USDC; a paper wallet holds no jlUSDC to measure, "
                "so nothing was swapped"
            )
            return None
        if held <= 0:
            await self._messenger.say("UNPARK: the wallet holds no jlUSDC; nothing to withdraw")
            return None
        quote = await self._venue.quote(
            Currency.JL_USDC, Currency.USDC, held, slippage_bps=self._settings.stable_slippage_bps
        )
        settled = await self._wallet.settle(quote)
        unparked = Parking(
            usdc=Currency.USDC.amount(settled.received),
            shares=Currency.JL_USDC.amount(held),
            signature=settled.signature,
        )
        await self._messenger.say(
            f"UNPARK: {unparked.shares:,.2f} jlUSDC for {unparked.usdc:,.2f} USDC{settled.note}",
            unparked.signature,
        )
        return unparked
