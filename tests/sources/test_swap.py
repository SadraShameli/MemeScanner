lazy import base64
lazy import json
lazy import logging
lazy from datetime import timedelta

lazy import httpx
lazy import pytest
lazy from solders.address_lookup_table_account import AddressLookupTableAccount
lazy from solders.compute_budget import ID as COMPUTE_BUDGET
lazy from solders.compute_budget import set_compute_unit_limit, set_compute_unit_price
lazy from solders.hash import Hash
lazy from solders.instruction import Instruction
lazy from solders.keypair import Keypair
lazy from solders.message import Message, MessageV0, VersionedMessage
lazy from solders.pubkey import Pubkey
lazy from solders.system_program import TransferParams, transfer
lazy from solders.transaction import VersionedTransaction

lazy from meme_scanner.domain.trading import EmptyQuoteError, FillSource, Quote
lazy from meme_scanner.settings import ApiHost, DatasetSettings, HostBudget, HttpSettings, TradeSettings
lazy from meme_scanner.sources.helius import SolanaRpc, TokenBalanceUnknownError
lazy from meme_scanner.sources.http import HttpGateway
lazy from meme_scanner.sources.swap import (
    COMPUTE_UNIT_LIMIT_TAG,
    KEPT_LIMIT_WARNING,
    JupiterSwap,
    LiveWallet,
    MalformedComputeLimitError,
    SwapFailedError,
)
lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.responses import ResponseArchive

SOL = "So11111111111111111111111111111111111111112"
COIN = "HsprHxBRgiVaQdRf3TnKNuZZtaX9JUSPgMFdAkk6pump"
QUOTE = {
    "inputMint": SOL,
    "outputMint": COIN,
    "inAmount": "100000000",
    "outAmount": "1314701346",
    "priceImpactPct": "0.0064",
    "routePlan": [],
}
SETTINGS = TradeSettings(confirm_wait=timedelta(0))
CAP = 25
ARRIVED = 1_300_000_000
SELL_QUOTE = QUOTE | {
    "inputMint": COIN,
    "outputMint": SOL,
    "inAmount": "1314701346",
    "outAmount": "100000000",
}
JUPITER_LIMIT = 62_925
RAISED_LIMIT = 94_388
NEAR_MAX_LIMIT = 1_000_000
MAX_LIMIT = 1_400_000
PRIORITY_PRICE = 1_002


def rpc_reply(result: object) -> httpx.Response:
    return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": result})


CONFIRMED = rpc_reply({"value": [{"err": None, "confirmationStatus": "confirmed"}]})


def token_balance(owner: str, mint: str, raw: int) -> dict[str, object]:
    ui = {"amount": str(raw), "decimals": 6, "uiAmount": raw / 10**6}
    return {"accountIndex": 1, "mint": mint, "owner": owner, "uiTokenAmount": ui}


def landed(owner: str, *, lamports: tuple[int, int], tokens: tuple[int, int]) -> dict[str, object]:
    meta = {
        "err": None,
        "preBalances": [lamports[0], 0],
        "postBalances": [lamports[1], 0],
        "preTokenBalances": [token_balance(owner, COIN, tokens[0])],
        "postTokenBalances": [token_balance(owner, COIN, tokens[1])],
    }
    message = {"accountKeys": [owner, "Pool"]}
    return {
        "slot": 1,
        "blockTime": 1,
        "meta": meta,
        "transaction": {"signatures": ["Sig"], "message": message},
    }


def gateway(transport: httpx.MockTransport, database: Database) -> HttpGateway:
    budgets = {h: HostBudget(requests_per_minute=60_000, max_concurrency=4) for h in ApiHost}
    archive = ResponseArchive(database, offline=False, refresh=True)
    return HttpGateway(httpx.AsyncClient(transport=transport), HttpSettings(budgets=budgets), archive)


def unsigned_swap(payer: Keypair) -> str:
    message = MessageV0.try_compile(payer.pubkey(), [], [], Hash.default())
    return base64.b64encode(bytes(VersionedTransaction.populate(message, []))).decode()


def pool() -> Pubkey:
    return Pubkey.from_bytes(bytes([7]) * 32)


def budgeted(payer: Keypair, limit: int) -> list[Instruction]:
    to_pool = TransferParams(from_pubkey=payer.pubkey(), to_pubkey=pool(), lamports=1)
    return [set_compute_unit_limit(limit), set_compute_unit_price(PRIORITY_PRICE), transfer(to_pool)]


def compiled(payer: Keypair, limit: int) -> MessageV0:
    table = AddressLookupTableAccount(Pubkey.from_bytes(bytes([8]) * 32), [pool()])
    return MessageV0.try_compile(payer.pubkey(), budgeted(payer, limit), [table], Hash.default())


async def sent_swap(database: Database, payer: Keypair, message: VersionedMessage) -> VersionedTransaction:
    owner = str(payer.pubkey())
    unsigned = base64.b64encode(bytes(VersionedTransaction.populate(message, []))).decode()
    sent: list[VersionedTransaction] = []

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/swap/v1/swap":
            return httpx.Response(200, json={"swapTransaction": unsigned})
        call = json.loads(request.content)
        if call["method"] == "sendTransaction":
            sent.append(VersionedTransaction.from_bytes(base64.b64decode(call["params"][0])))
            return rpc_reply("Sig")
        if call["method"] == "getTransaction":
            return rpc_reply(landed(owner, lamports=(5_000_000_000, 4_899_995_000), tokens=(0, ARRIVED)))
        return CONFIRMED

    fetcher = gateway(httpx.MockTransport(respond), database)
    rpc = SolanaRpc(fetcher, ApiHost.SOLANA_PUBLIC, DatasetSettings())
    wallet = LiveWallet(payer, JupiterSwap(fetcher), rpc, SETTINGS)
    await wallet.settle(Quote(SOL, COIN, 100_000_000, 1_314_701_346, 0.0, json.dumps(QUOTE).encode()))
    return sent[0]


async def test_a_live_swap_is_quoted_at_its_cap_then_signed_sent_confirmed_and_measured_on_chain(
    database: Database,
) -> None:
    payer = Keypair()
    owner = str(payer.pubkey())
    sent: list[VersionedTransaction] = []
    swap_bodies: list[dict[str, object]] = []
    caps: list[str] = []
    reads: list[object] = []

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/swap/v1/quote":
            caps.append(request.url.params["slippageBps"])
            return httpx.Response(200, json=QUOTE)
        if request.url.path == "/swap/v1/swap":
            swap_bodies.append(json.loads(request.content))
            return httpx.Response(200, json={"swapTransaction": unsigned_swap(payer)})
        call = json.loads(request.content)
        if call["method"] == "sendTransaction":
            sent.append(VersionedTransaction.from_bytes(base64.b64decode(call["params"][0])))
            return rpc_reply("Sig")
        if call["method"] == "getTransaction":
            reads.append(call["params"][1])
            return rpc_reply(landed(owner, lamports=(5_000_000_000, 4_899_995_000), tokens=(0, ARRIVED)))
        return CONFIRMED

    fetcher = gateway(httpx.MockTransport(respond), database)
    venue = JupiterSwap(fetcher)
    rpc = SolanaRpc(fetcher, ApiHost.SOLANA_PUBLIC, DatasetSettings())
    wallet = LiveWallet(payer, venue, rpc, SETTINGS)

    quote = await venue.quote(SOL, COIN, 100_000_000, slippage_bps=CAP)
    settled = await wallet.settle(quote)

    assert (quote.out_amount, quote.price_impact) == (1_314_701_346, 0.0064)
    assert caps == [str(CAP)]
    assert (settled.signature, settled.received, settled.quoted) == ("Sig", ARRIVED, 1_314_701_346)
    assert settled.source is FillSource.CHAIN
    assert [r["commitment"] for r in reads if isinstance(r, dict)] == ["confirmed"]
    assert swap_bodies[0]["quoteResponse"] == QUOTE
    assert swap_bodies[0]["userPublicKey"] == owner
    assert sent[0].verify_with_results() == [True]


async def test_a_live_swap_is_signed_with_half_again_jupiters_compute_limit(database: Database) -> None:
    payer = Keypair()

    sent = await sent_swap(database, payer, compiled(payer, JUPITER_LIMIT))

    expected = compiled(payer, RAISED_LIMIT)
    assert sent.message == expected
    assert len(expected.address_table_lookups) == 1
    assert sent.verify_with_results() == [True]


async def test_a_raised_compute_limit_stops_at_the_most_a_transaction_may_ask_for(database: Database) -> None:
    payer = Keypair()

    sent = await sent_swap(database, payer, compiled(payer, NEAR_MAX_LIMIT))

    assert sent.message == compiled(payer, MAX_LIMIT)


async def test_a_swap_whose_compute_limit_cannot_be_read_is_refused_before_signing(
    database: Database,
) -> None:
    payer = Keypair()
    unreadable = Instruction(COMPUTE_BUDGET, bytes((COMPUTE_UNIT_LIMIT_TAG, 1)), [])
    message = MessageV0.try_compile(payer.pubkey(), [unreadable], [], Hash.default())

    with pytest.raises(MalformedComputeLimitError, match="2 bytes instead of 5"):
        await sent_swap(database, payer, message)


async def test_a_legacy_swap_is_signed_as_jupiter_built_it_and_says_so(
    database: Database, caplog: pytest.LogCaptureFixture
) -> None:
    payer = Keypair()
    legacy = Message.new_with_blockhash(budgeted(payer, JUPITER_LIMIT), payer.pubkey(), Hash.default())

    with caplog.at_level(logging.WARNING):
        sent = await sent_swap(database, payer, legacy)

    assert sent.message == legacy
    assert KEPT_LIMIT_WARNING % "Message" in caplog.text


async def test_a_swap_into_sol_records_the_lamports_that_arrived_after_fees(database: Database) -> None:
    payer = Keypair()
    owner = str(payer.pubkey())

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/swap/v1/swap":
            return httpx.Response(200, json={"swapTransaction": unsigned_swap(payer)})
        call = json.loads(request.content)
        if call["method"] == "sendTransaction":
            return rpc_reply("Sig")
        if call["method"] == "getTransaction":
            return rpc_reply(
                landed(owner, lamports=(1_000_000_000, 1_099_000_000), tokens=(1_314_701_346, 0))
            )
        return CONFIRMED

    fetcher = gateway(httpx.MockTransport(respond), database)
    wallet = LiveWallet(
        payer, JupiterSwap(fetcher), SolanaRpc(fetcher, ApiHost.SOLANA_PUBLIC, DatasetSettings()), SETTINGS
    )
    quote = Quote(COIN, SOL, 1_314_701_346, 100_000_000, 0.0, json.dumps(SELL_QUOTE).encode())

    settled = await wallet.settle(quote)

    assert (settled.received, settled.quoted, settled.source) == (99_000_000, 100_000_000, FillSource.CHAIN)


async def test_a_landed_swap_whose_fill_cannot_be_read_keeps_the_quoted_amount_and_says_so(
    database: Database,
) -> None:
    payer = Keypair()
    reads: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/swap/v1/swap":
            return httpx.Response(200, json={"swapTransaction": unsigned_swap(payer)})
        call = json.loads(request.content)
        if call["method"] == "sendTransaction":
            return rpc_reply("Sig")
        if call["method"] == "getTransaction":
            reads.append(call["method"])
            return rpc_reply(None)
        return CONFIRMED

    fetcher = gateway(httpx.MockTransport(respond), database)
    wallet = LiveWallet(
        payer, JupiterSwap(fetcher), SolanaRpc(fetcher, ApiHost.SOLANA_PUBLIC, DatasetSettings()), SETTINGS
    )
    quote = Quote(SOL, COIN, 100_000_000, 1_314_701_346, 0.0, json.dumps(QUOTE).encode())

    settled = await wallet.settle(quote)

    assert (settled.signature, settled.received, settled.source) == ("Sig", 1_314_701_346, FillSource.QUOTE)
    assert len(reads) == SETTINGS.fill_reads
    assert "could not be read" in settled.note


async def test_a_fill_read_that_shows_nothing_arriving_for_the_owner_keeps_the_quoted_amount(
    database: Database,
) -> None:
    payer = Keypair()

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/swap/v1/swap":
            return httpx.Response(200, json={"swapTransaction": unsigned_swap(payer)})
        call = json.loads(request.content)
        if call["method"] == "sendTransaction":
            return rpc_reply("Sig")
        if call["method"] == "getTransaction":
            return rpc_reply(
                landed("Unlabelled", lamports=(5_000_000_000, 4_899_995_000), tokens=(0, ARRIVED))
            )
        return CONFIRMED

    fetcher = gateway(httpx.MockTransport(respond), database)
    wallet = LiveWallet(
        payer, JupiterSwap(fetcher), SolanaRpc(fetcher, ApiHost.SOLANA_PUBLIC, DatasetSettings()), SETTINGS
    )
    quote = Quote(SOL, COIN, 100_000_000, 1_314_701_346, 0.0, json.dumps(QUOTE).encode())

    settled = await wallet.settle(quote)

    assert (settled.received, settled.source) == (1_314_701_346, FillSource.QUOTE)


async def test_a_swap_that_fails_on_chain_raises(database: Database) -> None:
    payer = Keypair()

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/swap/v1/swap":
            return httpx.Response(200, json={"swapTransaction": unsigned_swap(payer)})
        call = json.loads(request.content)
        if call["method"] == "sendTransaction":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": "Sig"})
        status = {"value": [{"err": {"InstructionError": [0, "Custom"]}, "confirmationStatus": "processed"}]}
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": status})

    fetcher = gateway(httpx.MockTransport(respond), database)
    venue = JupiterSwap(fetcher)
    wallet = LiveWallet(payer, venue, SolanaRpc(fetcher, ApiHost.SOLANA_PUBLIC, DatasetSettings()), SETTINGS)
    quote = Quote(SOL, COIN, 1, 1, 0.0, json.dumps(QUOTE).encode())

    with pytest.raises(SwapFailedError, match="failed on chain"):
        await wallet.settle(quote)


async def test_a_dead_coin_without_a_price_does_not_break_the_other_prices(database: Database) -> None:
    known = {
        COIN: {"usdPrice": 0.006, "decimals": 6},
        "Dead": {"decimals": 6, "liquidity": 0.0, "priceChange24h": -100},
    }

    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={m: known[m] for m in request.url.params["ids"].split(",")})

    venue = JupiterSwap(gateway(httpx.MockTransport(respond), database))

    prices = await venue.prices((COIN, "Dead"))

    assert list(prices) == [COIN]


async def test_a_quote_that_returns_nothing_is_refused_at_the_venue(database: Database) -> None:
    empty = QUOTE | {"outAmount": "0"}
    venue = JupiterSwap(gateway(httpx.MockTransport(lambda _: httpx.Response(200, json=empty)), database))

    with pytest.raises(EmptyQuoteError, match="returns nothing"):
        await venue.quote(COIN, SOL, 100_000_000, slippage_bps=CAP)


async def test_a_live_wallet_reads_its_sol_balance(database: Database) -> None:
    payer = Keypair()
    asked: list[object] = []

    def respond(request: httpx.Request) -> httpx.Response:
        call = json.loads(request.content)
        asked.append(call["params"][0])
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": {"value": 3_600_000_000}})

    fetcher = gateway(httpx.MockTransport(respond), database)
    venue = JupiterSwap(fetcher)
    wallet = LiveWallet(payer, venue, SolanaRpc(fetcher, ApiHost.SOLANA_PUBLIC, DatasetSettings()), SETTINGS)

    assert await wallet.lamports() == 3_600_000_000
    assert asked == [str(payer.pubkey())]


async def test_a_live_wallet_raises_when_the_node_does_not_report_a_token_balance(database: Database) -> None:
    error = {"code": -32005, "message": "Node is behind"}
    behind = httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "error": error})
    fetcher = gateway(httpx.MockTransport(lambda _: behind), database)
    rpc = SolanaRpc(fetcher, ApiHost.SOLANA_PUBLIC, DatasetSettings())
    wallet = LiveWallet(Keypair(), JupiterSwap(fetcher), rpc, SETTINGS)

    with pytest.raises(TokenBalanceUnknownError, match=COIN):
        await wallet.token_balance(COIN)
