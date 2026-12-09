lazy import asyncio
lazy import base64
lazy import json
lazy import logging
lazy import math
lazy from collections.abc import Sequence
lazy from datetime import timedelta
lazy from typing import override

lazy from pydantic import BaseModel, ConfigDict, Field, JsonValue, TypeAdapter
lazy from solders.compute_budget import ID as COMPUTE_BUDGET
lazy from solders.compute_budget import set_compute_unit_limit
lazy from solders.instruction import CompiledInstruction
lazy from solders.keypair import Keypair
lazy from solders.message import MessageV0, VersionedMessage
lazy from solders.transaction import VersionedTransaction

lazy from meme_scanner.domain.trading import FillSource, Quote, Settlement, TokenPrice
lazy from meme_scanner.settings import ApiHost, TradeSettings
lazy from meme_scanner.sources.helius import SETTLED_STATES, SolanaRpc
lazy from meme_scanner.sources.http import HttpGatewayError
lazy from meme_scanner.sources.ports import JsonFetcher, SwapVenue, TradeWallet

logger = logging.getLogger(__name__)

QUOTE_PATH = "/swap/v1/quote"
SWAP_PATH = "/swap/v1/swap"
PRICE_PATH = "/price/v3"
FRESH = timedelta(0)
PAPER_ADDRESS = "paper"
COMPUTE_UNIT_LIMIT_TAG = 2
COMPUTE_UNIT_LIMIT_SIZE = 5
MAX_COMPUTE_UNITS = 1_400_000
KEPT_LIMIT_WARNING = "signing a %s swap with Jupiter's own compute limit"


class _Schema(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True)


class QuoteFields(_Schema):
    input_mint: str = Field(alias="inputMint")
    output_mint: str = Field(alias="outputMint")
    in_amount: str = Field(alias="inAmount")
    out_amount: str = Field(alias="outAmount")
    price_impact: str = Field(alias="priceImpactPct")


class SwapRequest(_Schema):
    quote_response: dict[str, JsonValue] = Field(alias="quoteResponse")
    user_public_key: str = Field(alias="userPublicKey")
    wrap_and_unwrap_sol: bool = Field(default=True, alias="wrapAndUnwrapSol")
    dynamic_compute_unit_limit: bool = Field(default=True, alias="dynamicComputeUnitLimit")
    prioritization_fee_lamports: str = Field(default="auto", alias="prioritizationFeeLamports")


class SwapReply(_Schema):
    swap_transaction: str = Field(alias="swapTransaction")


class PriceEntry(_Schema):
    usd_price: float | None = Field(default=None, alias="usdPrice")
    decimals: int


_QUOTE = TypeAdapter(dict[str, JsonValue])
_SWAP = TypeAdapter(SwapReply)
_PRICES = TypeAdapter(dict[str, PriceEntry | None])


def _with_compute_headroom(message: VersionedMessage, headroom: float) -> VersionedMessage:
    if not isinstance(message, MessageV0):
        logger.warning(KEPT_LIMIT_WARNING, type(message).__name__)
        return message
    keys = message.account_keys
    instructions = [
        _raised_limit(instruction, headroom)
        if keys[instruction.program_id_index] == COMPUTE_BUDGET
        else instruction
        for instruction in message.instructions
    ]
    return MessageV0(
        message.header, keys, message.recent_blockhash, instructions, message.address_table_lookups
    )


def _raised_limit(instruction: CompiledInstruction, headroom: float) -> CompiledInstruction:
    data = bytes(instruction.data)
    if data[:1] != bytes((COMPUTE_UNIT_LIMIT_TAG,)):
        return instruction
    if len(data) != COMPUTE_UNIT_LIMIT_SIZE:
        raise MalformedComputeLimitError(data)
    units = min(math.ceil(int.from_bytes(data[1:], "little") * headroom), MAX_COMPUTE_UNITS)
    return CompiledInstruction(
        instruction.program_id_index, bytes(set_compute_unit_limit(units).data), bytes(instruction.accounts)
    )


class JupiterSwap(SwapVenue):
    def __init__(self, gateway: JsonFetcher) -> None:
        self._gateway = gateway

    @override
    async def quote(self, input_mint: str, output_mint: str, amount: int, *, slippage_bps: int) -> Quote:
        params = {
            "inputMint": input_mint,
            "outputMint": output_mint,
            "amount": str(amount),
            "slippageBps": str(slippage_bps),
        }
        raw = await self._gateway.get(ApiHost.JUPITER_SWAP, QUOTE_PATH, params, FRESH, _QUOTE)
        fields = QuoteFields.model_validate(raw)
        return Quote(
            input_mint=fields.input_mint,
            output_mint=fields.output_mint,
            in_amount=int(fields.in_amount),
            out_amount=int(fields.out_amount),
            price_impact=float(fields.price_impact),
            raw=json.dumps(raw).encode(),
        )

    @override
    async def transaction(self, quote: Quote, owner: str) -> bytes:
        request = SwapRequest(quote_response=_QUOTE.validate_json(quote.raw), user_public_key=owner)
        reply = await self._gateway.post(ApiHost.JUPITER_SWAP, SWAP_PATH, request, FRESH, _SWAP)
        return base64.b64decode(reply.swap_transaction)

    @override
    async def prices(self, mints: Sequence[str]) -> dict[str, TokenPrice]:
        found = await self._gateway.get(
            ApiHost.JUPITER_SWAP, PRICE_PATH, {"ids": ",".join(mints)}, FRESH, _PRICES
        )
        return {
            m: TokenPrice(usd=p.usd_price, decimals=p.decimals)
            for m, p in found.items()
            if p is not None and p.usd_price is not None
        }


class PaperWallet(TradeWallet):
    @property
    @override
    def address(self) -> str:
        return PAPER_ADDRESS

    @property
    @override
    def live(self) -> bool:
        return False

    @override
    async def settle(self, quote: Quote) -> Settlement:
        return quote.settled_as_quoted(None, FillSource.PAPER)

    @override
    async def available(self, mint: str, recorded: int) -> int:
        return recorded

    @override
    async def lamports(self) -> int | None:
        return None

    @override
    async def token_balance(self, mint: str) -> int | None:
        return None


class LiveWallet(TradeWallet):
    def __init__(self, keypair: Keypair, venue: SwapVenue, rpc: SolanaRpc, settings: TradeSettings) -> None:
        self._keypair = keypair
        self._venue = venue
        self._rpc = rpc
        self._settings = settings

    @property
    @override
    def address(self) -> str:
        return str(self._keypair.pubkey())

    @property
    @override
    def live(self) -> bool:
        return True

    @override
    async def settle(self, quote: Quote) -> Settlement:
        unsigned = VersionedTransaction.from_bytes(await self._venue.transaction(quote, self.address))
        message = _with_compute_headroom(unsigned.message, self._settings.compute_limit_headroom)
        signed = VersionedTransaction(message, [self._keypair])
        signature = await self._rpc.send(bytes(signed))
        for _ in range(self._settings.confirm_attempts):
            status = await self._rpc.status(signature)
            if status is not None and status.err is not None:
                raise SwapFailedError(signature, str(status.err))
            if status is not None and status.confirmation in SETTLED_STATES:
                return await self._measured(quote, signature)
            await asyncio.sleep(self._settings.confirm_wait.total_seconds())
        raise SwapUnconfirmedError(signature)

    async def _measured(self, quote: Quote, signature: str) -> Settlement:
        for _ in range(self._settings.fill_reads):
            try:
                landed = await self._rpc.landed(signature)
            except HttpGatewayError as error:
                logger.warning("reading the fill of %s failed: %s", signature, error)
                landed = None
            received = None if landed is None else landed.received(self.address, quote.output_mint)
            if received is not None and received > 0:
                return Settlement(signature, received, quote.out_amount, FillSource.CHAIN)
            await asyncio.sleep(self._settings.confirm_wait.total_seconds())
        logger.warning("the fill of %s could not be read on chain; recording the quoted amount", signature)
        return quote.settled_as_quoted(signature, FillSource.QUOTE)

    @override
    async def available(self, mint: str, recorded: int) -> int:
        return await self._rpc.token_amount(self.address, mint)

    @override
    async def lamports(self) -> int | None:
        return await self._rpc.lamports(self.address)

    @override
    async def token_balance(self, mint: str) -> int | None:
        return await self._rpc.token_amount(self.address, mint)


class SwapFailedError(HttpGatewayError):
    def __init__(self, signature: str, reason: str) -> None:
        super().__init__(f"swap {signature} failed on chain: {reason}")


class SwapUnconfirmedError(HttpGatewayError):
    def __init__(self, signature: str) -> None:
        super().__init__(f"swap {signature} was not confirmed in time; check it on solscan.io/tx/{signature}")


class MalformedComputeLimitError(HttpGatewayError):
    def __init__(self, data: bytes) -> None:
        super().__init__(
            f"the swap's compute limit carries {len(data)} bytes instead of {COMPUTE_UNIT_LIMIT_SIZE}; "
            "not signed"
        )
