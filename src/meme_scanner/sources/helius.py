lazy import asyncio
lazy import base64
lazy import logging
lazy from abc import ABC, abstractmethod
lazy from bisect import bisect_left
lazy from collections import defaultdict
lazy from collections.abc import Callable, Sequence
lazy from dataclasses import dataclass
lazy from datetime import UTC, datetime
lazy from enum import StrEnum
lazy from typing import override

lazy import numpy as np
lazy from pydantic import BaseModel, ConfigDict, Field, JsonValue, TypeAdapter
lazy from solders.pubkey import Pubkey

lazy from meme_scanner.domain.candles import SECONDS_PER_DAY
lazy from meme_scanner.domain.dataset import CurveProfile, Graduation
lazy from meme_scanner.domain.trading import Currency
lazy from meme_scanner.domain.wallets import (
    EarlyBuy,
    EventPosition,
    EventRead,
    WalletBuy,
    WalletPosition,
    WalletWindow,
    WindowPosition,
)
lazy from meme_scanner.sampling import pick
lazy from meme_scanner.settings import ApiHost, DatasetSettings, WalletSettings
lazy from meme_scanner.sources.http import HttpGatewayError
lazy from meme_scanner.sources.ports import (
    CurveSource,
    EarlyBuyerSource,
    EventTradeSource,
    GraduationSource,
    JsonFetcher,
    PositionSource,
    WalletActivitySource,
    WalletHistorySource,
)

logger = logging.getLogger(__name__)

ROOT = "/"
PARSE_PATH = "/v0/transactions"
RPC_VERSION = "2.0"
PUMP_PROGRAM = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
PUMP_MIGRATOR = "39azUYFWPz3VHgKCf3VChUwbpURdCHRxjWVowf5jUJjg"
WRAPPED_SOL = "So11111111111111111111111111111111111111112"
CURVE_SEED = b"bonding-curve"
SLOT_SECONDS = 0.4
LAMPORTS_PER_SOL = 1e9
MIN_CURVE_TXS = 5
SECONDS_PER_MINUTE = 60.0
MIN_MINUTES = 0.1
TRANSACTION_VERSION = 1
TOP_BUYERS = 5


class RpcMethod(StrEnum):
    SLOT = "getSlot"
    BLOCK_TIME = "getBlockTime"
    BLOCK = "getBlock"
    SIGNATURES = "getSignaturesForAddress"
    TRANSACTION = "getTransaction"
    TRANSACTIONS = "getTransactionsForAddress"
    ACCOUNTS = "getMultipleAccounts"
    SEND = "sendTransaction"
    STATUSES = "getSignatureStatuses"
    OWNED_ACCOUNTS = "getTokenAccountsByOwner"
    BALANCE = "getBalance"
    LOGS_SUBSCRIBE = "logsSubscribe"
    LOGS_UNSUBSCRIBE = "logsUnsubscribe"
    LOGS_NOTIFICATION = "logsNotification"
    SLOT_SUBSCRIBE = "slotSubscribe"
    SLOT_NOTIFICATION = "slotNotification"


class _Schema(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True)


class RpcCall(_Schema):
    jsonrpc: str = RPC_VERSION
    id: int = 1
    method: RpcMethod
    params: list[JsonValue] = Field(default_factory=list)


class SignatureInfo(_Schema):
    signature: str
    slot: int
    block_time: int | None = Field(default=None, alias="blockTime")
    err: JsonValue = None

    @property
    def succeeded(self) -> bool:
        return self.err is None


class BlockSignatures(_Schema):
    block_time: int | None = Field(default=None, alias="blockTime")
    signatures: list[str] = Field(default_factory=list)


class RpcReply[T](_Schema):
    result: T | None = None
    error: JsonValue = None


class TokenTransfer(_Schema):
    mint: str
    from_account: str | None = Field(default=None, alias="fromUserAccount")
    to_account: str | None = Field(default=None, alias="toUserAccount")
    amount: float = Field(default=0.0, alias="tokenAmount")


class NativeTransfer(_Schema):
    from_account: str | None = Field(default=None, alias="fromUserAccount")
    amount: float = 0.0


class ParsedTransaction(_Schema):
    signature: str
    slot: int = 0
    timestamp: int | None = None
    fee_payer: str | None = Field(default=None, alias="feePayer")
    token_transfers: list[TokenTransfer] = Field(default_factory=list, alias="tokenTransfers")
    native_transfers: list[NativeTransfer] = Field(default_factory=list, alias="nativeTransfers")

    def mints(self) -> frozenset[str]:
        return frozenset(t.mint for t in self.token_transfers) - {WRAPPED_SOL}


class UiAmount(_Schema):
    ui_amount: float | None = Field(default=None, alias="uiAmount")
    units: int | None = Field(default=None, alias="amount")


class TokenBalance(_Schema):
    mint: str
    owner: str | None = None
    amount: UiAmount = Field(alias="uiTokenAmount")


class TransactionMeta(_Schema):
    err: JsonValue = None
    pre_balances: list[int] = Field(default_factory=list, alias="preBalances")
    post_balances: list[int] = Field(default_factory=list, alias="postBalances")
    pre_tokens: list[TokenBalance] = Field(default_factory=list, alias="preTokenBalances")
    post_tokens: list[TokenBalance] = Field(default_factory=list, alias="postTokenBalances")

    def units_change(self, owner: str, mint: str) -> int | None:
        before = [b.amount.units for b in self.pre_tokens if b.mint == mint and b.owner == owner]
        after = [b.amount.units for b in self.post_tokens if b.mint == mint and b.owner == owner]
        if any(units is None for units in (*before, *after)):
            return None
        return sum(units or 0 for units in after) - sum(units or 0 for units in before)


class TransactionMessage(_Schema):
    account_keys: list[str] = Field(default_factory=list, alias="accountKeys")


class TransactionBody(_Schema):
    signatures: list[str] = Field(default_factory=list)
    message: TransactionMessage


class FullTransaction(_Schema):
    slot: int
    block_time: int | None = Field(default=None, alias="blockTime")
    meta: TransactionMeta | None = None
    transaction: TransactionBody

    @property
    def succeeded(self) -> bool:
        return self.meta is not None and self.meta.err is None

    @property
    def payer(self) -> str | None:
        keys = self.transaction.message.account_keys
        return keys[0] if keys else None

    def holding_change(self, mint: str, owner: str) -> float:
        meta = self.meta
        if meta is None:
            return 0.0

        def held(balances: Sequence[TokenBalance]) -> float:
            return sum(b.amount.ui_amount or 0.0 for b in balances if b.mint == mint and b.owner == owner)

        return held(meta.post_tokens) - held(meta.pre_tokens)

    def owner_changes(self, owner: str) -> dict[str, float]:
        meta = self.meta
        if meta is None:
            return {}
        changes: dict[str, float] = defaultdict(float)
        for balance in meta.post_tokens:
            if balance.owner == owner:
                changes[balance.mint] += balance.amount.ui_amount or 0.0
        for balance in meta.pre_tokens:
            if balance.owner == owner:
                changes[balance.mint] -= balance.amount.ui_amount or 0.0
        return {mint: change for mint, change in changes.items() if change != 0}

    def received(self, owner: str, mint: str) -> int | None:
        meta = self.meta
        if meta is None or meta.err is not None:
            return None
        tokens = meta.units_change(owner, mint)
        if tokens is None or mint != WRAPPED_SOL:
            return tokens
        keys = self.transaction.message.account_keys
        if owner not in keys:
            return None
        index = keys.index(owner)
        if index >= min(len(meta.pre_balances), len(meta.post_balances)):
            return None
        return meta.post_balances[index] - meta.pre_balances[index] + tokens

    def payer_sol_change(self) -> float:
        meta = self.meta
        if meta is None or not meta.post_balances or not meta.pre_balances:
            return 0.0
        return (meta.post_balances[0] - meta.pre_balances[0]) / LAMPORTS_PER_SOL

    def swap(self, owner: str, min_sol: float) -> Swap | None:
        changes = self.owner_changes(owner)
        coins = {m: c for m, c in changes.items() if m not in QUOTE_MINTS}
        sol = self.payer_sol_change() + changes.get(WRAPPED_SOL, 0.0)
        if len(coins) != 1 or abs(sol) < min_sol:
            return None
        ((mint, change),) = coins.items()
        if (change > 0) == (sol > 0):
            return None
        return Swap(mint=mint, tokens=change, sol=sol)

    def trade(self, mint: str) -> ChainTrade | None:
        payer = self.payer
        if payer is None or self.meta is None or not self.succeeded:
            return None
        return ChainTrade(
            payer=payer,
            slot=self.slot,
            tokens=self.holding_change(mint, payer),
            sol_spent=-self.payer_sol_change(),
        )


@dataclass(frozen=True, slots=True)
class Swap:
    mint: str
    tokens: float
    sol: float

    @property
    def price(self) -> float:
        return abs(self.sol) / abs(self.tokens)


@dataclass(frozen=True, slots=True)
class ChainTrade:
    payer: str
    slot: int
    tokens: float
    sol_spent: float


class AccountOwner(_Schema):
    owner: str


class AccountList(_Schema):
    value: list[AccountOwner | None] = Field(default_factory=list)


class TransactionPage(_Schema):
    data: list[FullTransaction] = Field(default_factory=list)
    pagination_token: str | None = Field(default=None, alias="paginationToken")


class SignatureStatus(_Schema):
    err: JsonValue = None
    confirmation: str | None = Field(default=None, alias="confirmationStatus")


class StatusList(_Schema):
    value: list[SignatureStatus | None] = Field(default_factory=list)


class Balance(_Schema):
    value: int


class TokenAmountInfo(_Schema):
    amount: str


class ParsedTokenInfo(_Schema):
    token_amount: TokenAmountInfo = Field(alias="tokenAmount")


class ParsedTokenData(_Schema):
    info: ParsedTokenInfo


class ParsedAccountData(_Schema):
    parsed: ParsedTokenData


class ParsedAccount(_Schema):
    data: ParsedAccountData


class KeyedAccount(_Schema):
    account: ParsedAccount


class TokenAccountList(_Schema):
    value: list[KeyedAccount] = Field(default_factory=list)


class ParseRequest(_Schema):
    transactions: list[str]


_SLOT = TypeAdapter(RpcReply[int])
_BLOCK_TIME = TypeAdapter(RpcReply[int])
_BLOCK = TypeAdapter(RpcReply[BlockSignatures])
_SIGNATURES = TypeAdapter(RpcReply[list[SignatureInfo]])
_PARSED = TypeAdapter(list[ParsedTransaction])
_TRANSACTION = TypeAdapter(RpcReply[FullTransaction])
_TRANSACTIONS = TypeAdapter(RpcReply[TransactionPage])
_ACCOUNTS = TypeAdapter(RpcReply[AccountList])
_SENT = TypeAdapter(RpcReply[str])
_STATUSES = TypeAdapter(RpcReply[StatusList])
_TOKEN_ACCOUNTS = TypeAdapter(RpcReply[TokenAccountList])
_BALANCE = TypeAdapter(RpcReply[Balance])
CONFIRMED = "confirmed"
FINALIZED = "finalized"
SETTLED_STATES = frozenset({CONFIRMED, FINALIZED})
HOLDING_ACCOUNT_PROGRAM = "ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL"


class SolanaRpc:
    def __init__(self, gateway: JsonFetcher, host: ApiHost, settings: DatasetSettings) -> None:
        self._gateway = gateway
        self._host = host
        self._settings = settings

    async def tip(self) -> int | None:
        reply = await self._gateway.post(
            self._host, ROOT, RpcCall(method=RpcMethod.SLOT), self._settings.live_ttl, _SLOT
        )
        return reply.result

    async def block_time(self, slot: int) -> int | None:
        call = RpcCall(method=RpcMethod.BLOCK_TIME, params=[slot])
        return (
            await self._gateway.post(self._host, ROOT, call, self._settings.immutable_ttl, _BLOCK_TIME)
        ).result

    async def block(self, slot: int) -> BlockSignatures | None:
        options: dict[str, JsonValue] = {
            "transactionDetails": "signatures",
            "maxSupportedTransactionVersion": TRANSACTION_VERSION,
            "rewards": False,
        }
        call = RpcCall(method=RpcMethod.BLOCK, params=[slot, options])
        return (await self._gateway.post(self._host, ROOT, call, self._settings.immutable_ttl, _BLOCK)).result

    async def signatures(
        self, address: str, limit: int, before: str | None, *, settled: bool = True
    ) -> tuple[SignatureInfo, ...]:
        options: dict[str, JsonValue] = {"limit": limit}
        if before is not None:
            options["before"] = before
        call = RpcCall(method=RpcMethod.SIGNATURES, params=[address, options])
        ttl = self._settings.immutable_ttl if settled or before is not None else self._settings.live_ttl
        reply = await self._gateway.post(self._host, ROOT, call, ttl, _SIGNATURES)
        return tuple(reply.result or ())

    async def pre_graduation(self, graduation: Graduation) -> list[SignatureInfo]:
        address, cutoff = curve_address(graduation.mint), int(graduation.graduated_at.timestamp())
        found: list[SignatureInfo] = []
        before: str | None = None
        for _ in range(self._settings.curve_signature_pages):
            page = await self.signatures(address, self._settings.curve_signature_page, before)
            found += page
            if len(page) < self._settings.curve_signature_page:
                break
            before = page[-1].signature
        return sorted(
            (s for s in found if s.block_time is not None and s.block_time <= cutoff),
            key=lambda s: (s.slot, s.signature),
        )

    async def owners(self, addresses: Sequence[str]) -> dict[str, str]:
        options: dict[str, JsonValue] = {"encoding": "base64", "dataSlice": {"offset": 0, "length": 0}}
        call = RpcCall(method=RpcMethod.ACCOUNTS, params=[list(addresses), options])
        reply = await self._gateway.post(self._host, ROOT, call, self._settings.immutable_ttl, _ACCOUNTS)
        found = reply.result.value if reply.result is not None else []
        return {a: o.owner for a, o in zip(addresses, found, strict=False) if o is not None}

    async def transaction(self, signature: str) -> FullTransaction | None:
        options: dict[str, JsonValue] = {"maxSupportedTransactionVersion": TRANSACTION_VERSION}
        call = RpcCall(method=RpcMethod.TRANSACTION, params=[signature, options])
        reply = await self._gateway.post(self._host, ROOT, call, self._settings.immutable_ttl, _TRANSACTION)
        return reply.result

    async def landed(self, signature: str) -> FullTransaction | None:
        options: dict[str, JsonValue] = {
            "maxSupportedTransactionVersion": TRANSACTION_VERSION,
            "commitment": CONFIRMED,
        }
        call = RpcCall(method=RpcMethod.TRANSACTION, params=[signature, options])
        reply = await self._gateway.post(self._host, ROOT, call, self._settings.live_ttl, _TRANSACTION)
        return reply.result

    async def send(self, transaction: bytes) -> str:
        options: dict[str, JsonValue] = {"encoding": "base64", "skipPreflight": False, "maxRetries": 3}
        call = RpcCall(method=RpcMethod.SEND, params=[base64.b64encode(transaction).decode(), options])
        reply = await self._gateway.post(self._host, ROOT, call, self._settings.live_ttl, _SENT)
        if reply.result is None:
            raise TransactionRejectedError(str(reply.error))
        return reply.result

    async def status(self, signature: str) -> SignatureStatus | None:
        call = RpcCall(method=RpcMethod.STATUSES, params=[[signature]])
        reply = await self._gateway.post(self._host, ROOT, call, self._settings.live_ttl, _STATUSES)
        found = reply.result.value if reply.result is not None else []
        return found[0] if found else None

    async def token_amount(self, owner: str, mint: str) -> int:
        options: dict[str, JsonValue] = {"encoding": "jsonParsed"}
        call = RpcCall(method=RpcMethod.OWNED_ACCOUNTS, params=[owner, {"mint": mint}, options])
        reply = await self._gateway.post(self._host, ROOT, call, self._settings.live_ttl, _TOKEN_ACCOUNTS)
        if reply.result is None:
            raise TokenBalanceUnknownError(owner, mint, str(reply.error))
        return sum(int(a.account.data.parsed.info.token_amount.amount) for a in reply.result.value)

    async def lamports(self, owner: str) -> int:
        call = RpcCall(method=RpcMethod.BALANCE, params=[owner])
        reply = await self._gateway.post(self._host, ROOT, call, self._settings.live_ttl, _BALANCE)
        if reply.result is None:
            raise BalanceUnknownError(owner, str(reply.error))
        return reply.result.value


class BalanceUnknownError(HttpGatewayError):
    def __init__(self, owner: str, reason: str) -> None:
        super().__init__(f"the node did not report the SOL balance of {owner}: {reason}")


class TokenBalanceUnknownError(HttpGatewayError):
    def __init__(self, owner: str, mint: str, reason: str) -> None:
        super().__init__(f"the node did not report how much of {mint} {owner} holds: {reason}")


class TransactionRejectedError(HttpGatewayError):
    def __init__(self, reason: str) -> None:
        super().__init__(f"the node rejected the transaction: {reason}")


class HeliusChain(SolanaRpc):
    def __init__(self, gateway: JsonFetcher, settings: DatasetSettings) -> None:
        super().__init__(gateway, ApiHost.HELIUS_RPC, settings)

    async def first_transactions(self, address: str, limit: int) -> tuple[FullTransaction, ...]:
        options: dict[str, JsonValue] = {
            "transactionDetails": "full",
            "sortOrder": "asc",
            "limit": limit,
            "filters": {"status": "succeeded"},
            "maxSupportedTransactionVersion": TRANSACTION_VERSION,
        }
        call = RpcCall(method=RpcMethod.TRANSACTIONS, params=[address, options])
        reply = await self._gateway.post(self._host, ROOT, call, self._settings.immutable_ttl, _TRANSACTIONS)
        return tuple(reply.result.data) if reply.result is not None else ()

    async def window_page(
        self, address: str, first: int, last: int, limit: int, token: str | None
    ) -> TransactionPage:
        options: dict[str, JsonValue] = {
            "transactionDetails": "full",
            "sortOrder": "asc",
            "limit": limit,
            "filters": {"status": "succeeded", "blockTime": {"gte": first, "lt": last}},
            "maxSupportedTransactionVersion": TRANSACTION_VERSION,
        }
        if token is not None:
            options["paginationToken"] = token
        call = RpcCall(method=RpcMethod.TRANSACTIONS, params=[address, options])
        reply = await self._gateway.post(self._host, ROOT, call, self._settings.immutable_ttl, _TRANSACTIONS)
        return reply.result or TransactionPage()

    async def parse(self, signatures: Sequence[str]) -> tuple[ParsedTransaction, ...]:
        if not signatures:
            return ()
        request = ParseRequest(transactions=list(signatures))
        return tuple(
            await self._gateway.post(
                ApiHost.HELIUS_PARSER, PARSE_PATH, request, self._settings.immutable_ttl, _PARSED
            )
        )


@dataclass(frozen=True, slots=True)
class SlotClock:
    anchors: tuple[tuple[int, int], ...]

    def slot_at(self, moment: int) -> int:
        times = [t for t, _ in self.anchors]
        i = min(max(bisect_left(times, moment), 1), len(self.anchors) - 1)
        (t0, s0), (t1, s1) = self.anchors[i - 1], self.anchors[i]
        return int(s0 + (moment - t0) * (s1 - s0) / (t1 - t0))


class GraduationSampler(GraduationSource):
    def __init__(self, chain: HeliusChain, settings: DatasetSettings, now: Callable[[], datetime]) -> None:
        self._chain = chain
        self._settings = settings
        self._now = now
        self._clock: SlotClock | None = None

    @override
    async def sample(self, day: int) -> tuple[Graduation, ...]:
        clock = await self._slot_clock()
        rng = np.random.default_rng([self._settings.seed, day])
        offsets = rng.integers(0, SECONDS_PER_DAY, size=self._settings.points_per_day)
        moments = [day * SECONDS_PER_DAY + int(offset) for offset in offsets]
        picked = await asyncio.gather(
            *(
                self._point(clock, day, moment, np.random.default_rng([self._settings.seed, day, i]))
                for i, moment in enumerate(moments)
            )
        )
        signatures = list(dict.fromkeys(s for batch in picked for s in batch))
        found: dict[str, Graduation] = {}
        for tx in await self._chain.parse(signatures):
            if tx.timestamp is None:
                continue
            for mint in tx.mints():
                found.setdefault(
                    mint, Graduation(mint=mint, graduated_at=datetime.fromtimestamp(tx.timestamp, UTC))
                )
        return tuple(found.values())

    async def _point(self, clock: SlotClock, day: int, moment: int, rng: np.random.Generator) -> list[str]:
        slot = clock.slot_at(moment)
        for offset in range(self._settings.block_search_slots):
            block = await self._chain.block(slot + offset)
            if block is not None and block.signatures:
                break
        else:
            return []
        page = await self._chain.signatures(
            PUMP_MIGRATOR, self._settings.signatures_per_point, block.signatures[0]
        )
        same_day = [
            s.signature
            for s in page
            if s.succeeded and s.block_time is not None and s.block_time // SECONDS_PER_DAY == day
        ]
        return pick(rng, same_day, self._settings.keep_per_point)

    async def _slot_clock(self) -> SlotClock:
        if self._clock is not None:
            return self._clock
        tip = await self._chain.tip()
        if tip is None:
            raise SlotClockUnavailableError
        span = (self._now().date() - self._settings.start).days + self._settings.anchor_every_days
        slots = [
            tip - int(back * SECONDS_PER_DAY / SLOT_SECONDS)
            for back in range(0, span, self._settings.anchor_every_days)
        ]
        anchors = []
        for slot in slots:
            for offset in range(self._settings.block_search_slots):
                moment = await self._chain.block_time(slot + offset)
                if moment is not None:
                    anchors.append((moment, slot + offset))
                    break
        self._clock = SlotClock(anchors=tuple(sorted(anchors)))
        return self._clock


class SlotClockUnavailableError(Exception):
    def __init__(self) -> None:
        super().__init__("Helius did not report the current slot, so no day can be sampled")


def associated_account(wallet: str, mint: str, token_program: str) -> str:
    seeds = [
        bytes(Pubkey.from_string(wallet)),
        bytes(Pubkey.from_string(token_program)),
        bytes(Pubkey.from_string(mint)),
    ]
    return str(Pubkey.find_program_address(seeds, Pubkey.from_string(HOLDING_ACCOUNT_PROGRAM))[0])


def curve_address(mint: str) -> str:
    program = Pubkey.from_string(PUMP_PROGRAM)
    return str(Pubkey.find_program_address([CURVE_SEED, bytes(Pubkey.from_string(mint))], program)[0])


class CurveProfiler(CurveSource):
    def __init__(self, chain: HeliusChain, settings: DatasetSettings) -> None:
        self._chain = chain
        self._settings = settings

    @override
    async def profile(self, graduation: Graduation) -> CurveProfile | None:
        cutoff = int(graduation.graduated_at.timestamp())
        before = await self._chain.pre_graduation(graduation)
        if len(before) < MIN_CURVE_TXS:
            return None
        succeeded = [s for s in before if s.succeeded]
        rng = np.random.default_rng([self._settings.seed, cutoff])
        early, rest = (
            succeeded[: self._settings.curve_parsed_early],
            succeeded[self._settings.curve_parsed_early :],
        )
        sample = early + pick(rng, rest, self._settings.curve_parsed_random)
        parsed = await self._chain.parse([s.signature for s in sample])
        return CurveTrades.read(graduation.mint, parsed, before[0], self._settings.curve_first_slots).profile(
            before, succeeded, cutoff
        )


@dataclass(frozen=True, slots=True)
class CurveTrades:
    mint: str
    creator: str | None
    bought: dict[str, float]
    sold: dict[str, float]
    creator_sold: bool
    first_slots_bought: float
    buyers_per_slot: dict[int, int]
    sol_spent: float
    parsed: int
    first_slots: int

    @classmethod
    def read(
        cls, mint: str, parsed: Sequence[ParsedTransaction], first: SignatureInfo, first_slots: int
    ) -> CurveTrades:
        creator = parsed[0].fee_payer if parsed else None
        bought: dict[str, float] = defaultdict(float)
        sold: dict[str, float] = defaultdict(float)
        slot_buyers: dict[int, set[str]] = defaultdict(set)
        creator_sold, early, sol = False, 0.0, 0.0
        for tx in parsed:
            payer = tx.fee_payer
            if payer is None:
                continue
            for transfer in tx.token_transfers:
                if transfer.mint != mint:
                    continue
                if transfer.to_account == payer:
                    bought[payer] += transfer.amount
                    slot_buyers[tx.slot].add(payer)
                    if tx.slot - first.slot <= first_slots:
                        early += transfer.amount
                elif transfer.from_account == payer:
                    sold[payer] += transfer.amount
                    creator_sold = creator_sold or payer == creator
            sol += sum(n.amount for n in tx.native_transfers if n.from_account == payer) / LAMPORTS_PER_SOL
        return cls(
            mint=mint,
            creator=creator,
            bought=dict(bought),
            sold=dict(sold),
            creator_sold=creator_sold,
            first_slots_bought=early,
            buyers_per_slot={slot: len(buyers) for slot, buyers in slot_buyers.items()},
            sol_spent=sol,
            parsed=len(parsed),
            first_slots=first_slots,
        )

    def share(self, amount: float) -> float | None:
        total = sum(self.bought.values())
        return amount / total if total else None

    def profile(
        self, before: Sequence[SignatureInfo], succeeded: Sequence[SignatureInfo], cutoff: int
    ) -> CurveProfile:
        start = before[0].block_time or cutoff
        minutes = max((cutoff - start) / SECONDS_PER_MINUTE, MIN_MINUTES)
        ranked = sorted(self.bought.values(), reverse=True)
        return CurveProfile(
            mint=self.mint,
            curve_txs=len(before),
            failed_share=1 - len(succeeded) / len(before),
            minutes_to_graduate=minutes,
            txs_per_minute=len(before) / minutes,
            txs_first_slots=sum(1 for s in before if s.slot - before[0].slot <= self.first_slots),
            distinct_slots_share=len({s.slot for s in before}) / len(before),
            sample_buyers=len(self.bought),
            sample_sellers=len(self.sold),
            creator_buy_share=None
            if self.creator is None
            else self.share(self.bought.get(self.creator, 0.0)),
            creator_sold=self.creator_sold,
            sniper_share=self.share(self.first_slots_bought),
            top1_buyer_share=self.share(ranked[0]) if ranked else None,
            top5_buyer_share=self.share(sum(ranked[:TOP_BUYERS])) if ranked else None,
            max_buyers_in_one_slot=max(self.buyers_per_slot.values(), default=0),
            sample_sol_spent=self.sol_spent,
            creator=self.creator,
        )


class FirstTrades(ABC):
    @abstractmethod
    async def read(self, graduation: Graduation, limit: int) -> tuple[ChainTrade, ...]: ...


class HeliusFirstTrades(FirstTrades):
    def __init__(self, chain: HeliusChain) -> None:
        self._chain = chain

    @override
    async def read(self, graduation: Graduation, limit: int) -> tuple[ChainTrade, ...]:
        cutoff = int(graduation.graduated_at.timestamp())
        found = await self._chain.first_transactions(curve_address(graduation.mint), limit)
        return trades_before(found, graduation.mint, cutoff)


class RpcFirstTrades(FirstTrades):
    def __init__(self, rpc: SolanaRpc) -> None:
        self._rpc = rpc

    @override
    async def read(self, graduation: Graduation, limit: int) -> tuple[ChainTrade, ...]:
        signatures = [s for s in await self._rpc.pre_graduation(graduation) if s.succeeded][:limit]
        found = await asyncio.gather(*(self._rpc.transaction(s.signature) for s in signatures))
        cutoff = int(graduation.graduated_at.timestamp())
        return trades_before([t for t in found if t is not None], graduation.mint, cutoff)


class FallbackFirstTrades(FirstTrades):
    def __init__(self, primary: FirstTrades, backup: FirstTrades) -> None:
        self._primary = primary
        self._backup = backup

    @override
    async def read(self, graduation: Graduation, limit: int) -> tuple[ChainTrade, ...]:
        try:
            return await self._primary.read(graduation, limit)
        except HttpGatewayError as error:
            logger.warning("first trades of %s from the backup source: %s", graduation.mint, error)
            return await self._backup.read(graduation, limit)


def trades_before(found: Sequence[FullTransaction], mint: str, cutoff: int) -> tuple[ChainTrade, ...]:
    ordered = sorted(
        (t for t in found if t.block_time is not None and t.block_time <= cutoff),
        key=lambda t: (t.slot, t.transaction.signatures[0] if t.transaction.signatures else ""),
    )
    return tuple(trade for t in ordered if (trade := t.trade(mint)) is not None)


class EarlyBuyerReader(EarlyBuyerSource):
    def __init__(self, trades: FirstTrades, settings: WalletSettings) -> None:
        self._trades = trades
        self._settings = settings

    @override
    async def read(self, graduation: Graduation) -> tuple[EarlyBuy, ...] | None:
        trades = await self._trades.read(graduation, self._settings.early_trades)
        if len(trades) < MIN_CURVE_TXS:
            return None
        return EarlyBuys.of(graduation.mint, trades, self._settings.sniper_slots).buys()


@dataclass(frozen=True, slots=True)
class EarlyBuys:
    mint: str
    creator: str | None
    first_slot: dict[str, int]
    tokens: dict[str, float]
    sol: dict[str, float]
    sniper_slots: int

    @classmethod
    def of(cls, mint: str, trades: Sequence[ChainTrade], sniper_slots: int) -> EarlyBuys:
        first_slot: dict[str, int] = {}
        tokens: dict[str, float] = defaultdict(float)
        sol: dict[str, float] = defaultdict(float)
        start = trades[0].slot if trades else 0
        for trade in trades:
            if trade.tokens <= 0:
                continue
            tokens[trade.payer] += trade.tokens
            sol[trade.payer] += trade.sol_spent
            first_slot.setdefault(trade.payer, trade.slot - start)
        creator = trades[0].payer if trades else None
        return cls(mint, creator, first_slot, dict(tokens), dict(sol), sniper_slots)

    def buys(self) -> tuple[EarlyBuy, ...]:
        return tuple(
            EarlyBuy(
                mint=self.mint,
                wallet=wallet,
                slot_offset=offset,
                tokens=self.tokens[wallet],
                sol_spent=self.sol[wallet],
                sniper=offset < self.sniper_slots,
                creator=wallet == self.creator,
            )
            for wallet, offset in self.first_slot.items()
        )


class PositionReader(PositionSource):
    def __init__(self, chain: HeliusChain, settings: WalletSettings) -> None:
        self._chain = chain
        self._settings = settings

    @override
    async def token_programs(self, mints: Sequence[str]) -> dict[str, str]:
        size = self._settings.program_batch
        batches = await asyncio.gather(
            *(self._chain.owners(mints[i : i + size]) for i in range(0, len(mints), size))
        )
        return {mint: owner for batch in batches for mint, owner in batch.items()}

    @override
    async def read(self, wallet: str, mint: str, token_program: str) -> WalletPosition:
        account = associated_account(wallet, mint, token_program)
        history = await self._chain.first_transactions(account, self._settings.position_history)
        spent = received = bought = sold = 0.0
        moved = 0
        for tx in history:
            change = tx.holding_change(mint, wallet)
            if change == 0:
                continue
            sol = tx.payer_sol_change()
            traded = abs(sol) >= self._settings.min_trade_sol and (change > 0) != (sol > 0)
            if tx.payer != wallet or not traded:
                moved += 1
            elif change > 0:
                bought, spent = bought + change, spent - sol
            else:
                sold, received = sold - change, received + sol
        first = next((t.block_time for t in history if t.block_time is not None), None)
        return WalletPosition(
            wallet=wallet,
            mint=mint,
            opened_at=None if first is None else datetime.fromtimestamp(first, UTC),
            transactions=len(history),
            sol_spent=spent,
            sol_received=received,
            tokens_bought=bought,
            tokens_sold=sold,
            moved=moved,
        )


QUOTE_MINTS = frozenset(
    {
        WRAPPED_SOL,
        "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
        "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",
        Currency.JL_USDC,
    }
)


class RpcPool:
    def __init__(self, members: Sequence[SolanaRpc]) -> None:
        self._members = tuple(members)
        self._turn = 0

    def _rotated(self) -> tuple[SolanaRpc, ...]:
        start = self._turn % len(self._members)
        self._turn += 1
        return self._members[start:] + self._members[:start]

    async def signatures(self, address: str, limit: int, before: str | None) -> tuple[SignatureInfo, ...]:
        failure: HttpGatewayError | None = None
        for member in self._rotated():
            try:
                return await member.signatures(address, limit, before, settled=False)
            except HttpGatewayError as error:
                failure = error
        raise PoolExhaustedError(failure)

    async def transaction(self, signature: str) -> FullTransaction | None:
        failure: HttpGatewayError | None = None
        answered = False
        for member in self._rotated():
            try:
                found = await member.transaction(signature)
            except HttpGatewayError as error:
                failure = error
                continue
            if found is not None:
                return found
            answered = True
        if answered or failure is None:
            return None
        raise PoolExhaustedError(failure)


class PoolExhaustedError(HttpGatewayError):
    def __init__(self, cause: HttpGatewayError | None) -> None:
        super().__init__(f"every free Solana endpoint failed: {cause}")


@dataclass(slots=True)
class WindowTally:
    first_trade_at: datetime
    trades: int = 0
    sol_spent: float = 0.0
    sol_received: float = 0.0
    tokens_bought: float = 0.0
    tokens_sold: float = 0.0

    def add(self, swap: Swap) -> None:
        self.trades += 1
        if swap.tokens > 0:
            self.tokens_bought += swap.tokens
            self.sol_spent -= swap.sol
        else:
            self.tokens_sold -= swap.tokens
            self.sol_received += swap.sol


class SwapLedger:
    def __init__(self) -> None:
        self.tallies: dict[str, WindowTally] = {}

    def record(self, key: str, swap: Swap, at: int) -> None:
        tally = self.tallies.get(key)
        if tally is None:
            if swap.tokens < 0:
                return
            tally = self.tallies[key] = WindowTally(first_trade_at=datetime.fromtimestamp(at, UTC))
        tally.add(swap)


@dataclass(frozen=True, slots=True)
class WindowRead:
    transactions: tuple[FullTransaction, ...]
    seen: int
    capped: bool


class WindowTransactions(ABC):
    @abstractmethod
    async def read(self, wallet: str, first: int, last: int) -> WindowRead: ...


class PoolWindow(WindowTransactions):
    def __init__(self, pool: RpcPool, settings: WalletSettings) -> None:
        self._pool = pool
        self._settings = settings

    @override
    async def read(self, wallet: str, first: int, last: int) -> WindowRead:
        found: list[SignatureInfo] = []
        before: str | None = None
        for _ in range(self._settings.history_max_pages):
            page = await self._pool.signatures(wallet, self._settings.history_page, before)
            found += [
                s for s in page if s.succeeded and s.block_time is not None and first <= s.block_time < last
            ]
            if len(found) > self._settings.history_max_transactions:
                break
            oldest = page[-1].block_time if page else None
            if len(page) < self._settings.history_page or oldest is None or oldest < first:
                transactions = await asyncio.gather(*(self._pool.transaction(s.signature) for s in found))
                return WindowRead(
                    transactions=tuple(t for t in transactions if t is not None),
                    seen=len(found),
                    capped=False,
                )
            before = page[-1].signature
        return WindowRead(transactions=(), seen=len(found), capped=True)


class HeliusWindow(WindowTransactions):
    def __init__(self, chain: HeliusChain, settings: WalletSettings) -> None:
        self._chain = chain
        self._settings = settings

    @override
    async def read(self, wallet: str, first: int, last: int) -> WindowRead:
        found: list[FullTransaction] = []
        token: str | None = None
        while len(found) <= self._settings.history_max_transactions:
            page = await self._chain.window_page(
                wallet, first, last, self._settings.helius_history_page, token
            )
            found += page.data
            token = page.pagination_token
            if token is None or not page.data:
                return WindowRead(transactions=tuple(found), seen=len(found), capped=False)
        return WindowRead(transactions=(), seen=len(found), capped=True)


class WalletHistoryReader(WalletHistorySource):
    def __init__(self, source: WindowTransactions, settings: WalletSettings) -> None:
        self._source = source
        self._settings = settings

    @override
    async def read(self, wallet: str, start: datetime, end: datetime) -> WalletWindow:
        found = await self._source.read(wallet, int(start.timestamp()), int(end.timestamp()))
        return WalletWindow(
            wallet=wallet,
            start=start,
            end=end,
            transactions=found.seen,
            capped=found.capped,
            positions=self._positions(wallet, found.transactions),
        )

    def _positions(self, wallet: str, transactions: Sequence[FullTransaction]) -> tuple[WindowPosition, ...]:
        ledger = SwapLedger()
        ordered = sorted((t for t in transactions if t.block_time is not None), key=lambda t: t.slot)
        for tx in ordered:
            if tx.payer != wallet or tx.block_time is None:
                continue
            swap = tx.swap(wallet, self._settings.min_trade_sol)
            if swap is not None:
                ledger.record(swap.mint, swap, tx.block_time)
        return tuple(
            WindowPosition(
                wallet=wallet,
                mint=mint,
                first_trade_at=t.first_trade_at,
                trades=t.trades,
                sol_spent=t.sol_spent,
                sol_received=t.sol_received,
                tokens_bought=t.tokens_bought,
                tokens_sold=t.tokens_sold,
            )
            for mint, t in ledger.tallies.items()
        )


class EventTradeReader(EventTradeSource):
    def __init__(self, chain: HeliusChain, settings: WalletSettings) -> None:
        self._chain = chain
        self._settings = settings

    @override
    async def read(self, event: str, mint: str, start: datetime, end: datetime) -> EventRead:
        first, last = int(start.timestamp()), int(end.timestamp())
        ledger = SwapLedger()
        seen, price = 0, 0.0
        token: str | None = None
        while seen <= self._settings.event_max_transactions:
            page = await self._chain.window_page(mint, first, last, self._settings.event_page, token)
            seen += len(page.data)
            for tx in sorted(page.data, key=lambda t: t.slot):
                payer = tx.payer
                if payer is None or tx.block_time is None:
                    continue
                swap = tx.swap(payer, self._settings.min_trade_sol)
                if swap is None or swap.mint != mint:
                    continue
                ledger.record(payer, swap, tx.block_time)
                price = swap.price
            token = page.pagination_token
            if token is None or not page.data:
                return EventRead(
                    event=event,
                    mint=mint,
                    start=start,
                    end=end,
                    transactions=seen,
                    capped=False,
                    last_price=price,
                    positions=tuple(
                        EventPosition(
                            event=event,
                            mint=mint,
                            wallet=wallet,
                            first_trade_at=t.first_trade_at,
                            trades=t.trades,
                            sol_spent=t.sol_spent,
                            sol_received=t.sol_received,
                            tokens_bought=t.tokens_bought,
                            tokens_sold=t.tokens_sold,
                        )
                        for wallet, t in ledger.tallies.items()
                    ),
                )
        return EventRead(
            event=event,
            mint=mint,
            start=start,
            end=end,
            transactions=seen,
            capped=True,
            last_price=price,
            positions=(),
        )


class RecentBuyReader(WalletActivitySource):
    def __init__(self, chain: HeliusChain, settings: WalletSettings) -> None:
        self._chain = chain
        self._settings = settings

    @override
    async def buys(self, wallet: str, since: datetime, until: datetime) -> tuple[WalletBuy, ...]:
        found: list[WalletBuy] = []
        token: str | None = None
        for _ in range(self._settings.follow_pages):
            page = await self._chain.window_page(
                wallet,
                int(since.timestamp()),
                int(until.timestamp()),
                self._settings.helius_history_page,
                token,
            )
            for tx in page.data:
                if tx.payer != wallet or tx.block_time is None:
                    continue
                swap = tx.swap(wallet, self._settings.min_trade_sol)
                if swap is not None and swap.tokens > 0:
                    found.append(
                        WalletBuy(
                            wallet=wallet,
                            mint=swap.mint,
                            sol=-swap.sol,
                            at=datetime.fromtimestamp(tx.block_time, UTC),
                        )
                    )
            token = page.pagination_token
            if token is None or not page.data:
                break
        return tuple(found)
