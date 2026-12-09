lazy import asyncio
lazy import logging
lazy from collections.abc import Awaitable, Sequence
lazy from datetime import timedelta
lazy from enum import StrEnum
lazy from typing import override

lazy from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

lazy from meme_scanner.domain.chain import Chain
lazy from meme_scanner.domain.market import (
    PairSide,
    PairSnapshot,
    TokenIdentity,
    TokenRef,
    TradeCount,
    TradeWindow,
    utc_from_millis,
)
lazy from meme_scanner.domain.promotion import PaidPromotion, PromotionKind, TokenPromotion
lazy from meme_scanner.settings import ApiHost
lazy from meme_scanner.sources.finding import LookupFinder
lazy from meme_scanner.sources.http import HttpGatewayError, api_path
lazy from meme_scanner.sources.ports import JsonFetcher, PairDirectory, PromotionOracle

logger = logging.getLogger(__name__)

MIN_COUNTER_SIDE_SHARE = 0.1


class _Schema(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True)


class DexTradeCount(_Schema):
    buys: int = 0
    sells: int = 0


class DexToken(_Schema):
    address: str
    name: str
    symbol: str


class DexLiquidity(_Schema):
    usd: float | None = None
    base: float | None = None
    quote: float | None = None


class DexLink(_Schema):
    url: str


class DexInfo(_Schema):
    websites: list[DexLink] = Field(default_factory=list)
    socials: list[DexLink] = Field(default_factory=list)


class DexPair(_Schema):
    chain_id: str = Field(alias="chainId")
    pair_address: str = Field(alias="pairAddress")
    base_token: DexToken = Field(alias="baseToken")
    quote_token: DexToken = Field(alias="quoteToken")
    price_usd: float | None = Field(default=None, alias="priceUsd")
    price_native: float | None = Field(default=None, alias="priceNative")
    txns: dict[TradeWindow, DexTradeCount] = Field(default_factory=dict)
    volume: dict[TradeWindow, float] = Field(default_factory=dict)
    price_change: dict[TradeWindow, float] = Field(default_factory=dict, alias="priceChange")
    liquidity: DexLiquidity | None = None
    market_cap: float | None = Field(default=None, alias="marketCap")
    fdv: float | None = None
    pair_created_at: int | None = Field(default=None, alias="pairCreatedAt")
    info: DexInfo | None = None

    def snapshot(self, side: PairSide) -> PairSnapshot | None:
        chain = Chain.parse(self.chain_id)
        if chain is None:
            return None
        token = self.base_token if side is PairSide.BASE else self.quote_token
        priced = side is PairSide.BASE
        info = self.info or DexInfo()
        trades = {w: TradeCount(buys=t.buys, sells=t.sells) for w, t in self.txns.items()}
        return PairSnapshot(
            token=TokenIdentity(chain=chain, address=token.address, symbol=token.symbol, name=token.name),
            side=side,
            pair_address=self.pair_address,
            price_usd=self.price_usd if priced else None,
            liquidity_usd=self._backed_liquidity_usd(side),
            market_cap_usd=self.market_cap if priced else None,
            fdv_usd=self.fdv if priced else None,
            volume_usd=dict(self.volume),
            trades=trades if priced else {w: t.mirrored() for w, t in trades.items()},
            price_change_pct=dict(self.price_change) if priced else {},
            created_at=None if self.pair_created_at is None else utc_from_millis(self.pair_created_at),
            links=tuple(link.url for link in (*info.websites, *info.socials)) if priced else (),
        )

    def _backed_liquidity_usd(self, side: PairSide) -> float:
        reported = (self.liquidity.usd if self.liquidity else None) or 0.0
        backing = self._counter_side_value_usd(side)
        if backing is not None and backing < reported * MIN_COUNTER_SIDE_SHARE:
            return 0.0
        return reported

    def _counter_side_value_usd(self, side: PairSide) -> float | None:
        liquidity, price, native = self.liquidity, self.price_usd, self.price_native
        if liquidity is None or price is None or native is None or native <= 0:
            return None
        if side is PairSide.BASE:
            return None if liquidity.quote is None else liquidity.quote * price / native
        return None if liquidity.base is None else liquidity.base * price

    def snapshots_for(self, addresses: frozenset[str]) -> tuple[PairSnapshot, ...]:
        sides = (
            side
            for side, token in ((PairSide.BASE, self.base_token), (PairSide.QUOTE, self.quote_token))
            if token.address in addresses
        )
        return tuple(snapshot for side in sides if (snapshot := self.snapshot(side)) is not None)


class DexSearchResponse(_Schema):
    pairs: list[DexPair] | None = None


_PAIR_LIST = TypeAdapter(list[DexPair])


class DexParam(StrEnum):
    QUERY = "q"


_SEARCH = TypeAdapter(DexSearchResponse)


def _base_snapshots(pairs: Sequence[DexPair]) -> tuple[PairSnapshot, ...]:
    return tuple(snapshot for pair in pairs if (snapshot := pair.snapshot(PairSide.BASE)) is not None)


class DexScreenerDirectory(PairDirectory):
    def __init__(self, gateway: JsonFetcher, ttl: timedelta) -> None:
        self._gateway = gateway
        self._ttl = ttl

    @override
    async def search(self, query: str) -> tuple[PairSnapshot, ...]:
        response = await self._gateway.get(
            ApiHost.DEXSCREENER,
            api_path("latest", "dex", "search"),
            {DexParam.QUERY.value: query},
            self._ttl,
            _SEARCH,
        )
        return _base_snapshots(response.pairs or [])

    @override
    async def pairs_for_tokens(self, chain: Chain, addresses: Sequence[str]) -> tuple[PairSnapshot, ...]:
        joined = ",".join(addresses)
        pairs = await self._gateway.get(
            ApiHost.DEXSCREENER, api_path("tokens", "v1", chain.value, joined), {}, self._ttl, _PAIR_LIST
        )
        wanted = frozenset(addresses)
        return tuple(snapshot for pair in pairs for snapshot in pair.snapshots_for(wanted))


class DexListedToken(_Schema):
    chain_id: str = Field(alias="chainId")
    token_address: str = Field(alias="tokenAddress")

    def ref(self) -> TokenRef | None:
        chain = Chain.parse(self.chain_id)
        return None if chain is None else TokenRef(chain=chain, address=self.token_address)


_LISTED = TypeAdapter(list[DexListedToken])


FEED_VERSION = "v1"


class DexFeed(StrEnum):
    LATEST_PROFILES = "latest_profiles"
    LATEST_BOOSTS = "latest_boosts"
    TOP_BOOSTS = "top_boosts"

    @property
    def path(self) -> str:
        match self:
            case DexFeed.LATEST_PROFILES:
                return api_path("token-profiles", "latest", FEED_VERSION)
            case DexFeed.LATEST_BOOSTS:
                return api_path("token-boosts", "latest", FEED_VERSION)
            case DexFeed.TOP_BOOSTS:
                return api_path("token-boosts", "top", FEED_VERSION)


class DexScreenerFeeds(LookupFinder):
    def __init__(self, gateway: JsonFetcher, ttl: timedelta, chains: frozenset[Chain]) -> None:
        self._gateway = gateway
        self._ttl = ttl
        self._chains = chains

    @override
    def _lookups(self, queries: Sequence[str]) -> Sequence[Awaitable[tuple[TokenRef, ...]]]:
        return [self._feed(feed) for feed in DexFeed]

    async def _feed(self, feed: DexFeed) -> tuple[TokenRef, ...]:
        listed = await self._gateway.get(ApiHost.DEXSCREENER, feed.path, {}, self._ttl, _LISTED)
        refs = (token.ref() for token in listed)
        return tuple(ref for ref in refs if ref is not None and ref.chain in self._chains)


class DexOrderType(StrEnum):
    AD = "tokenAd"
    TRENDING_BAR_AD = "trendingBarAd"
    PROFILE = "tokenProfile"
    COMMUNITY_TAKEOVER = "communityTakeover"

    @classmethod
    def parse(cls, raw: str) -> DexOrderType | None:
        return next((t for t in cls if t.value == raw), None)

    @property
    def promotion(self) -> PromotionKind:
        match self:
            case DexOrderType.AD | DexOrderType.TRENDING_BAR_AD:
                return PromotionKind.AD
            case DexOrderType.PROFILE:
                return PromotionKind.PROFILE
            case DexOrderType.COMMUNITY_TAKEOVER:
                return PromotionKind.TAKEOVER


class DexOrderStatus(StrEnum):
    APPROVED = "approved"


class DexOrder(_Schema):
    kind: str = Field(alias="type")
    status: str
    paid_at: int | None = Field(default=None, alias="paymentTimestamp")

    def to_payment(self) -> PaidPromotion | None:
        kind = DexOrderType.parse(self.kind)
        if kind is None or self.status != DexOrderStatus.APPROVED or self.paid_at is None:
            return None
        return PaidPromotion(kind=kind.promotion, paid_at=utc_from_millis(self.paid_at))


class DexBoost(_Schema):
    paid_at: int = Field(alias="paymentTimestamp")

    def to_payment(self) -> PaidPromotion:
        return PaidPromotion(kind=PromotionKind.BOOST, paid_at=utc_from_millis(self.paid_at))


class DexOrders(_Schema):
    orders: list[DexOrder] = Field(default_factory=list)
    boosts: list[DexBoost] = Field(default_factory=list)

    def to_promotion(self) -> TokenPromotion:
        ordered = tuple(p for o in self.orders if (p := o.to_payment()) is not None)
        return TokenPromotion(payments=ordered + tuple(b.to_payment() for b in self.boosts))


_ORDERS = TypeAdapter(DexOrders)


class DexScreenerPromotions(PromotionOracle):
    def __init__(self, gateway: JsonFetcher, ttl: timedelta) -> None:
        self._gateway = gateway
        self._ttl = ttl

    @override
    async def lookup(self, tokens: Sequence[TokenIdentity]) -> dict[TokenRef, TokenPromotion]:
        found = await asyncio.gather(*(self._promotion(t) for t in tokens))
        return {t.ref: p for t, p in zip(tokens, found, strict=True) if p is not None}

    async def _promotion(self, token: TokenIdentity) -> TokenPromotion | None:
        path = api_path("orders", FEED_VERSION, token.chain.value, token.address)
        try:
            orders = await self._gateway.get(ApiHost.DEXSCREENER, path, {}, self._ttl, _ORDERS)
        except HttpGatewayError as error:
            logger.warning("paid promotions unavailable for %s (%s): %s", token.symbol, token.address, error)
            return None
        return orders.to_promotion()
