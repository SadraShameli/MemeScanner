lazy import json
lazy from collections.abc import Callable, Mapping, Sequence
lazy from datetime import UTC, date, datetime

lazy import httpx

lazy from meme_scanner.domain.candles import SECONDS_PER_DAY
lazy from meme_scanner.domain.dataset import Graduation
lazy from meme_scanner.domain.trading import Currency
lazy from meme_scanner.settings import ApiHost, DatasetSettings, HostBudget, HttpSettings, WalletSettings
lazy from meme_scanner.sources.helius import (
    QUOTE_MINTS,
    ChainTrade,
    CurveProfiler,
    EarlyBuys,
    EventTradeReader,
    FallbackFirstTrades,
    FullTransaction,
    GraduationSampler,
    HeliusChain,
    HeliusFirstTrades,
    HeliusWindow,
    PoolWindow,
    PositionReader,
    RecentBuyReader,
    RpcFirstTrades,
    RpcMethod,
    RpcPool,
    SlotClock,
    SolanaRpc,
    WalletHistoryReader,
    curve_address,
)
lazy from meme_scanner.sources.http import HttpGateway
lazy from meme_scanner.storage.database import Database
lazy from meme_scanner.storage.responses import ResponseArchive

DAY = 20_000
DAY_START = DAY * SECONDS_PER_DAY
TIP = 1_000_000
MINT = "Fz5JmXDYFMs4qtAgaxyFsNrbKhn2fEKjZbAfj2iBpump"
CREATOR = "Creator1111111111111111111111111111111111111"
LEDGER_PROGRAM = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TRADER = "9yHA2HwcsHfjSLZQXPx3eJUQAnbYU3YdbfBuNxkgFQSP"
WALLET_SETTINGS = WalletSettings()
SETTINGS = DatasetSettings(start=date(2024, 10, 1), anchor_every_days=200, points_per_day=2, keep_per_point=3)


def slot_time(slot: int) -> int:
    return DAY_START + SECONDS_PER_DAY + (slot - TIP) * 2 // 5


def answer(
    method: RpcMethod,
    params: list[object],
    signatures: Sequence[Mapping[str, object]],
    full: Mapping[str, Mapping[str, object]],
) -> object:
    first = params[0] if params else None
    slot = first if isinstance(first, int) else 0
    addresses = first if isinstance(first, list) else []
    answers: dict[RpcMethod, Callable[[], object]] = {
        RpcMethod.SLOT: lambda: TIP,
        RpcMethod.BLOCK_TIME: lambda: slot_time(slot),
        RpcMethod.BLOCK: lambda: {"blockTime": slot_time(slot), "signatures": [f"block{slot}"]},
        RpcMethod.SIGNATURES: lambda: signatures,
        RpcMethod.TRANSACTIONS: lambda: {"data": list(full.values())},
        RpcMethod.ACCOUNTS: lambda: {"value": [{"owner": LEDGER_PROGRAM} for _ in addresses]},
        RpcMethod.TRANSACTION: lambda: full.get(str(first)),
    }
    return answers[method]()


def node(
    signatures: Sequence[Mapping[str, object]],
    parsed: Sequence[Mapping[str, object]],
    full: Mapping[str, Mapping[str, object]] | None = None,
    *,
    helius_history_fails: bool = False,
) -> httpx.MockTransport:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.host == ApiHost.HELIUS_PARSER.value:
            wanted = set(json.loads(request.content)["transactions"])
            return httpx.Response(200, json=[p for p in parsed if p["signature"] in wanted])
        call = json.loads(request.content)
        method = RpcMethod(call["method"])
        if method is RpcMethod.TRANSACTIONS and helius_history_fails:
            return httpx.Response(404)
        result = answer(method, call["params"], signatures, full or {})
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": result})

    return httpx.MockTransport(respond)


def gateway_for(transport: httpx.MockTransport, database: Database) -> HttpGateway:
    settings = HttpSettings(
        budgets={h: HostBudget(requests_per_minute=60_000, max_concurrency=4) for h in ApiHost}
    )
    return HttpGateway(
        httpx.AsyncClient(transport=transport),
        settings,
        ResponseArchive(database, offline=False, refresh=True),
    )


def chain(transport: httpx.MockTransport, database: Database) -> HeliusChain:
    return HeliusChain(gateway_for(transport, database), SETTINGS)


def full_buy(signature: str, slot: int, buyer: str, tokens: float, lamports: int) -> dict[str, object]:
    return {
        "slot": slot,
        "blockTime": DAY_START + slot,
        "meta": {
            "err": None,
            "preBalances": [5 * lamports, 0],
            "postBalances": [4 * lamports, 0],
            "preTokenBalances": [],
            "postTokenBalances": [{"mint": MINT, "owner": buyer, "uiTokenAmount": {"uiAmount": tokens}}],
        },
        "transaction": {"signatures": [signature], "message": {"accountKeys": [buyer, "Curve"]}},
    }


def buy(signature: str, slot: int, buyer: str, amount: float) -> dict[str, object]:
    return {
        "signature": signature,
        "slot": slot,
        "feePayer": buyer,
        "tokenTransfers": [{"mint": MINT, "toUserAccount": buyer, "tokenAmount": amount}],
        "nativeTransfers": [{"fromUserAccount": buyer, "amount": 1_000_000_000}],
    }


def test_the_slot_clock_interpolates_between_anchors() -> None:
    clock = SlotClock(anchors=((1000, 100), (2000, 2600)))
    assert clock.slot_at(1500) == 1350
    assert clock.slot_at(2400) == 3600


def test_the_curve_address_is_the_pump_program_derived_address() -> None:
    assert curve_address(MINT) != MINT
    assert curve_address(MINT) == curve_address(MINT)


async def test_a_day_is_sampled_from_successful_same_day_migrations_only(database: Database) -> None:
    signatures = [
        {"signature": "good1", "slot": 1, "blockTime": DAY_START + 100},
        {"signature": "good2", "slot": 2, "blockTime": DAY_START + 200},
        {
            "signature": "failed",
            "slot": 3,
            "blockTime": DAY_START + 300,
            "err": {"InstructionError": [0, "Custom"]},
        },
        {"signature": "yesterday", "slot": 4, "blockTime": DAY_START - 100},
    ]
    parsed = [
        {
            "signature": "good1",
            "timestamp": DAY_START + 100,
            "tokenTransfers": [{"mint": "CoinA"}, {"mint": "So11111111111111111111111111111111111111112"}],
        },
        {"signature": "good2", "timestamp": DAY_START + 200, "tokenTransfers": []},
        {"signature": "failed", "timestamp": DAY_START + 300, "tokenTransfers": [{"mint": "Never"}]},
    ]
    now = datetime.fromtimestamp(DAY_START + SECONDS_PER_DAY, UTC)
    sampler = GraduationSampler(chain(node(signatures, parsed), database), SETTINGS, lambda: now)

    found = await sampler.sample(DAY)

    assert found == (Graduation(mint="CoinA", graduated_at=datetime.fromtimestamp(DAY_START + 100, UTC)),)


async def test_the_curve_profile_reads_trades_before_graduation(database: Database) -> None:
    graduated = DAY_START + 3600
    signatures = [{"signature": f"s{i}", "slot": 10 + i, "blockTime": DAY_START + 60 * i} for i in range(8)]
    signatures.append({"signature": "after", "slot": 99, "blockTime": graduated + 10})
    parsed = [buy("s0", 10, CREATOR, 100.0), buy("s1", 11, "Sniper", 300.0), buy("s5", 15, "Late", 600.0)]
    parsed.append(
        {
            "signature": "s6",
            "slot": 16,
            "feePayer": CREATOR,
            "tokenTransfers": [{"mint": MINT, "fromUserAccount": CREATOR, "tokenAmount": 50.0}],
        }
    )

    profile = await CurveProfiler(chain(node(signatures, parsed), database), SETTINGS).profile(
        Graduation(mint=MINT, graduated_at=datetime.fromtimestamp(graduated, UTC))
    )

    assert profile is not None
    assert profile.curve_txs == 8
    assert profile.creator == CREATOR
    assert profile.creator_sold
    assert profile.creator_buy_share == 0.1
    assert profile.sniper_share == 0.4
    assert profile.top1_buyer_share == 0.6
    assert profile.minutes_to_graduate == 60.0
    assert profile.sample_sol_spent == 3.0


def test_early_buys_are_summed_per_wallet_and_flag_snipers_and_the_creator() -> None:
    trades = [
        ChainTrade(payer=CREATOR, slot=100, tokens=10.0, sol_spent=1.0),
        ChainTrade(payer="Sniper", slot=101, tokens=5.0, sol_spent=1.0),
        ChainTrade(payer="Later", slot=110, tokens=1.0, sol_spent=1.0),
        ChainTrade(payer="Seller", slot=115, tokens=-3.0, sol_spent=-0.5),
        ChainTrade(payer="Later", slot=120, tokens=2.0, sol_spent=1.0),
    ]

    found = {b.wallet: b for b in EarlyBuys.of(MINT, trades, sniper_slots=2).buys()}

    assert found[CREATOR].creator
    assert found["Sniper"].sniper
    assert "Seller" not in found
    assert (found["Later"].tokens, found["Later"].slot_offset, found["Later"].sol_spent) == (3.0, 10, 2.0)


GRADUATED = Graduation(mint=MINT, graduated_at=datetime.fromtimestamp(DAY_START + 500, UTC))
HISTORY = {f"t{i}": full_buy(f"t{i}", 100 + i, f"Buyer{i}", 10.0, 1_000_000_000) for i in range(6)}
HISTORY["late"] = full_buy("late", 900, "AfterGraduation", 1.0, 1_000_000_000)


def test_a_full_transaction_reads_the_payers_token_change_and_sol_spent() -> None:
    trade = FullTransaction.model_validate(HISTORY["t0"]).trade(MINT)

    assert trade == ChainTrade(payer="Buyer0", slot=100, tokens=10.0, sol_spent=1.0)


async def test_helius_reads_the_first_trades_in_one_request_and_stops_at_graduation(
    database: Database,
) -> None:
    trades = await HeliusFirstTrades(chain(node((), (), HISTORY), database)).read(GRADUATED, 100)

    assert [t.payer for t in trades] == [f"Buyer{i}" for i in range(6)]


async def test_the_public_rpc_takes_over_when_helius_fails(database: Database) -> None:
    signatures = [{"signature": f"t{i}", "slot": 100 + i, "blockTime": DAY_START + 100 + i} for i in range(6)]
    transport = node(signatures, (), HISTORY, helius_history_fails=True)
    gateway = gateway_for(transport, database)
    trades = FallbackFirstTrades(
        HeliusFirstTrades(HeliusChain(gateway, SETTINGS)),
        RpcFirstTrades(SolanaRpc(gateway, ApiHost.SOLANA_PUBLIC, SETTINGS)),
    )

    found = await trades.read(GRADUATED, 100)

    assert [t.payer for t in found] == [f"Buyer{i}" for i in range(6)]


def move(
    signature: str, slot: int, payer: str, before: float, after: float, lamports: int
) -> dict[str, object]:
    return {
        "slot": slot,
        "blockTime": DAY_START + slot,
        "meta": {
            "err": None,
            "preBalances": [10_000_000_000, 0],
            "postBalances": [10_000_000_000 + lamports, 0],
            "preTokenBalances": [{"mint": MINT, "owner": TRADER, "uiTokenAmount": {"uiAmount": before}}],
            "postTokenBalances": [{"mint": MINT, "owner": TRADER, "uiTokenAmount": {"uiAmount": after}}],
        },
        "transaction": {"signatures": [signature], "message": {"accountKeys": [payer, "Pool"]}},
    }


async def test_a_position_sums_buys_and_sells_and_flags_moves(database: Database) -> None:
    history = {
        "b1": move("b1", 10, TRADER, 0.0, 100.0, -1_000_000_000),
        "b2": move("b2", 20, TRADER, 100.0, 300.0, -2_000_000_000),
        "s1": move("s1", 30, TRADER, 300.0, 0.0, 6_000_000_000),
    }
    moved = history | {"t1": move("t1", 40, TRADER, 0.0, 50.0, 0)}
    reader = PositionReader(chain(node((), (), history), database), WALLET_SETTINGS)

    position = await reader.read(TRADER, MINT, LEDGER_PROGRAM)
    programs = await reader.token_programs([MINT])
    shifted = await PositionReader(chain(node((), (), moved), database), WALLET_SETTINGS).read(
        TRADER, MINT, LEDGER_PROGRAM
    )

    assert programs == {MINT: LEDGER_PROGRAM}
    assert (position.sol_spent, position.sol_received, position.tokens_bought, position.tokens_sold) == (
        3.0,
        6.0,
        300.0,
        300.0,
    )
    assert position.is_closed(0.99)
    assert position.roi == 1.0
    assert shifted.moved == 1
    assert not shifted.is_closed(0.99)


WINDOW_START = datetime.fromtimestamp(DAY_START, UTC)
WINDOW_END = datetime.fromtimestamp(DAY_START + SECONDS_PER_DAY, UTC)
WSOL = "So11111111111111111111111111111111111111112"


def wallet_tx(
    signature: str, slot: int, lamports: int, changes: Mapping[str, tuple[float, float]]
) -> dict[str, object]:
    return {
        "slot": slot,
        "blockTime": DAY_START + slot,
        "meta": {
            "err": None,
            "preBalances": [10_000_000_000, 0],
            "postBalances": [10_000_000_000 + lamports, 0],
            "preTokenBalances": [
                {"mint": m, "owner": TRADER, "uiTokenAmount": {"uiAmount": b}}
                for m, (b, _) in changes.items()
            ],
            "postTokenBalances": [
                {"mint": m, "owner": TRADER, "uiTokenAmount": {"uiAmount": a}}
                for m, (_, a) in changes.items()
            ],
        },
        "transaction": {"signatures": [signature], "message": {"accountKeys": [TRADER, "Pool"]}},
    }


TRADES = {
    "buy": wallet_tx("buy", 10, -1_000_000_000, {MINT: (0.0, 100.0)}),
    "sell": wallet_tx("sell", 20, 3_000_000_000, {MINT: (100.0, 0.0)}),
    "old": wallet_tx("old", 30, 2_000_000_000, {"Older": (50.0, 0.0)}),
    "gift": wallet_tx("gift", 40, -5_000, {"Gift": (0.0, 10.0)}),
    "swap": wallet_tx("swap", 50, -5_000, {"CoinA": (10.0, 0.0), "CoinB": (0.0, 5.0)}),
    "wrapped": wallet_tx("wrapped", 60, -10_000, {"Wrapped": (0.0, 40.0), WSOL: (2.0, 0.0)}),
}
SIGNED = [
    {"signature": s, "slot": int(str(t["slot"])), "blockTime": DAY_START + int(str(t["slot"]))}
    for s, t in TRADES.items()
]


async def test_a_wallets_window_keeps_real_trades_and_skips_gifts_swaps_and_older_positions(
    database: Database,
) -> None:
    gateway = gateway_for(node(SIGNED, (), TRADES), database)
    pool = RpcPool((SolanaRpc(gateway, ApiHost.SOLANA_PUBLIC, SETTINGS),))

    window = await WalletHistoryReader(PoolWindow(pool, WALLET_SETTINGS), WALLET_SETTINGS).read(
        TRADER, WINDOW_START, WINDOW_END
    )

    held = {p.mint: p for p in window.positions}
    assert sorted(held) == [MINT, "Wrapped"]
    assert (held[MINT].sol_spent, held[MINT].sol_received, held[MINT].trades) == (1.0, 3.0, 2)
    assert held["Wrapped"].sol_spent == 2.00001
    assert not window.capped


async def test_a_wallet_too_busy_to_read_is_capped(database: Database) -> None:
    gateway = gateway_for(node(SIGNED, (), TRADES), database)
    pool = RpcPool((SolanaRpc(gateway, ApiHost.SOLANA_PUBLIC, SETTINGS),))
    settings = WalletSettings(history_max_transactions=3)

    window = await WalletHistoryReader(PoolWindow(pool, settings), settings).read(
        TRADER, WINDOW_START, WINDOW_END
    )

    assert window.capped
    assert window.positions == ()


def paged_helius(pages: Sequence[Sequence[str]], seen: list[Mapping[str, object]]) -> httpx.MockTransport:
    def respond(request: httpx.Request) -> httpx.Response:
        options = json.loads(request.content)["params"][1]
        seen.append(options)
        index = int(options.get("paginationToken", 0))
        token = str(index + 1) if index + 1 < len(pages) else None
        page = {"data": [TRADES[s] for s in pages[index]], "paginationToken": token}
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": page})

    return httpx.MockTransport(respond)


async def test_helius_reads_a_whole_window_page_by_page_within_its_time_range(database: Database) -> None:
    seen: list[Mapping[str, object]] = []
    helius = chain(paged_helius((("buy", "gift"), ("sell", "wrapped")), seen), database)

    window = await WalletHistoryReader(HeliusWindow(helius, WALLET_SETTINGS), WALLET_SETTINGS).read(
        TRADER, WINDOW_START, WINDOW_END
    )

    held = {p.mint: p for p in window.positions}
    assert sorted(held) == [MINT, "Wrapped"]
    assert (held[MINT].sol_spent, held[MINT].sol_received) == (1.0, 3.0)
    assert (window.transactions, window.capped) == (4, False)
    assert seen[0]["filters"] == {
        "status": "succeeded",
        "blockTime": {"gte": DAY_START, "lt": DAY_START + SECONDS_PER_DAY},
    }


async def test_a_wallet_too_busy_for_helius_is_capped(database: Database) -> None:
    seen: list[Mapping[str, object]] = []
    helius = chain(paged_helius((("buy", "gift"), ("sell", "wrapped"), ("old",)), seen), database)
    settings = WalletSettings(history_max_transactions=3)

    window = await WalletHistoryReader(HeliusWindow(helius, settings), settings).read(
        TRADER, WINDOW_START, WINDOW_END
    )

    assert (window.capped, window.positions, len(seen)) == (True, (), 2)


async def test_the_pool_moves_to_the_next_endpoint_when_one_fails_or_answers_empty(
    database: Database,
) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.host == ApiHost.HELIUS_RPC.value:
            return httpx.Response(404)
        call = json.loads(request.content)
        if RpcMethod(call["method"]) is RpcMethod.SIGNATURES:
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": SIGNED})
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": TRADES.get(call["params"][0])})

    gateway = gateway_for(httpx.MockTransport(respond), database)
    pool = RpcPool(
        tuple(SolanaRpc(gateway, host, SETTINGS) for host in (ApiHost.HELIUS_RPC, ApiHost.SOLANA_PUBLIC))
    )

    for _ in range(2):
        assert len(await pool.signatures(TRADER, 1000, None)) == len(SIGNED)
    assert await pool.transaction("buy") is not None
    assert await pool.transaction("missing") is None


def swap_tx(
    signature: str, slot: int, trader: str, lamports: int, tokens: tuple[float, float]
) -> dict[str, object]:
    return {
        "slot": slot,
        "blockTime": DAY_START + slot,
        "meta": {
            "err": None,
            "preBalances": [10_000_000_000, 0],
            "postBalances": [10_000_000_000 + lamports, 0],
            "preTokenBalances": [{"mint": MINT, "owner": trader, "uiTokenAmount": {"uiAmount": tokens[0]}}],
            "postTokenBalances": [{"mint": MINT, "owner": trader, "uiTokenAmount": {"uiAmount": tokens[1]}}],
        },
        "transaction": {"signatures": [signature], "message": {"accountKeys": [trader, "Pool"]}},
    }


async def test_every_trader_of_a_coin_in_an_event_window_is_tallied(database: Database) -> None:
    trades = {
        "a": swap_tx("a", 10, TRADER, -1_000_000_000, (0.0, 100.0)),
        "b": swap_tx("b", 20, CREATOR, -2_000_000_000, (0.0, 50.0)),
        "c": swap_tx("c", 30, TRADER, 3_000_000_000, (100.0, 0.0)),
        "d": swap_tx("d", 40, "Holder", 500_000_000, (80.0, 70.0)),
        "e": swap_tx("e", 50, CREATOR, -100_000_000, (50.0, 52.0)),
    }
    pages = (("b", "a"), ("c", "d", "e"))

    def respond(request: httpx.Request) -> httpx.Response:
        options = json.loads(request.content)["params"][1]
        index = int(options.get("paginationToken", 0))
        token = str(index + 1) if index + 1 < len(pages) else None
        page = {"data": [trades[s] for s in pages[index]], "paginationToken": token}
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": page})

    reader = EventTradeReader(chain(httpx.MockTransport(respond), database), WALLET_SETTINGS)

    read = await reader.read("trailer", MINT, WINDOW_START, WINDOW_END)

    held = {p.wallet: p for p in read.positions}
    assert sorted(held) == sorted([TRADER, CREATOR])
    assert (held[TRADER].sol_spent, held[TRADER].sol_received, held[TRADER].trades) == (1.0, 3.0, 2)
    assert (held[CREATOR].tokens_bought, held[CREATOR].trades) == (52.0, 2)
    assert (read.transactions, read.capped, read.last_price) == (5, False, 0.05)


async def test_recent_buys_keep_only_the_wallets_own_coin_purchases(database: Database) -> None:
    seen: list[Mapping[str, object]] = []
    helius = chain(paged_helius((("buy", "sell", "gift", "wrapped"),), seen), database)

    buys = await RecentBuyReader(helius, WALLET_SETTINGS).buys(TRADER, WINDOW_START, WINDOW_END)

    assert [(b.mint, b.sol) for b in buys] == [(MINT, 1.0), ("Wrapped", 2.00001)]


def test_a_jupiter_lend_deposit_is_a_quote_currency_and_never_read_as_a_coin_trade() -> None:
    assert Currency.JL_USDC in QUOTE_MINTS
