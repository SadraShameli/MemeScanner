lazy from datetime import timedelta
lazy from enum import StrEnum
lazy from typing import override

lazy from pydantic import BaseModel, ConfigDict, Field, RootModel, TypeAdapter

lazy from meme_scanner.domain.market import TokenIdentity
lazy from meme_scanner.domain.risk import ReportedRisk, RiskLevel, TokenRisk
lazy from meme_scanner.settings import ApiHost
lazy from meme_scanner.sources.http import api_path
lazy from meme_scanner.sources.ports import JsonFetcher, RiskOracle

MAX_INSIDER_CLUSTER_WALLETS = 50


class KnownAccountKind(StrEnum):
    AMM = "AMM"


class _Schema(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True)


class RugTokenInfo(_Schema):
    mint_authority: str | None = Field(default=None, alias="mintAuthority")
    freeze_authority: str | None = Field(default=None, alias="freezeAuthority")
    supply: int


class RugTokenMeta(_Schema):
    mutable: bool = False


class RugHolder(_Schema):
    address: str
    owner: str = ""
    pct: float
    amount: int


class RugRisk(_Schema):
    name: str
    level: str


class RugKnownAccount(_Schema):
    name: str
    kind: str = Field(alias="type")


class RugInsiderNode(_Schema):
    wallet: str = Field(alias="id")


class RugInsiderNetwork(_Schema):
    nodes: list[RugInsiderNode]


class RugInsiderGraph(RootModel[list[RugInsiderNetwork]]):
    model_config = ConfigDict(frozen=True)

    def members(self) -> frozenset[str]:
        return frozenset(
            node.wallet
            for network in self.root
            if len(network.nodes) <= MAX_INSIDER_CLUSTER_WALLETS
            for node in network.nodes
        )


class RugReport(_Schema):
    token: RugTokenInfo
    token_meta: RugTokenMeta | None = Field(default=None, alias="tokenMeta")
    top_holders: list[RugHolder] | None = Field(alias="topHolders")
    risks: list[RugRisk] | None = None
    rugged: bool = False
    total_holders: int | None = Field(alias="totalHolders")
    known_accounts: dict[str, RugKnownAccount] | None = Field(default=None, alias="knownAccounts")

    def to_risk(self, top_holder_count: int, insiders: frozenset[str]) -> TokenRisk:
        return TokenRisk(
            mint_authority_active=self.token.mint_authority is not None,
            freeze_authority_active=self.token.freeze_authority is not None,
            rugged=self.rugged,
            metadata_mutable=self.token_meta.mutable if self.token_meta else False,
            reported=tuple(
                ReportedRisk(name=r.name, level=RiskLevel.parse(r.level)) for r in self.risks or []
            ),
            top_holders_pct=self._top_holders_pct(top_holder_count),
            insider_network_share=self._insider_share(insiders),
            holder_count=self.total_holders,
        )

    def _pool_accounts(self) -> frozenset[str]:
        return frozenset(
            address
            for address, account in (self.known_accounts or {}).items()
            if account.kind == KnownAccountKind.AMM
        )

    def _holders_outside_pools(self) -> list[RugHolder] | None:
        if self.top_holders is None:
            return None
        pools = self._pool_accounts()
        return [h for h in self.top_holders if h.address not in pools and h.owner not in pools]

    def _top_holders_pct(self, count: int) -> float | None:
        holders = self._holders_outside_pools()
        if holders is None:
            return None
        return sum(h.pct for h in holders[:count])

    def _insider_share(self, insiders: frozenset[str]) -> float:
        holders = self._holders_outside_pools()
        if holders is None or self.token.supply <= 0:
            return 0.0
        held = sum(h.amount for h in holders if h.owner in insiders or h.address in insiders)
        return held / self.token.supply


_REPORT = TypeAdapter(RugReport)
_INSIDER_GRAPH = TypeAdapter(RugInsiderGraph)


class RugCheckOracle(RiskOracle):
    def __init__(self, gateway: JsonFetcher, ttl: timedelta, top_holder_count: int) -> None:
        self._gateway = gateway
        self._ttl = ttl
        self._top_holder_count = top_holder_count

    @override
    async def assess(self, token: TokenIdentity) -> TokenRisk:
        report = await self._gateway.get(
            ApiHost.RUGCHECK, api_path("v1", "tokens", token.address, "report"), {}, self._ttl, _REPORT
        )
        graph = await self._gateway.get(
            ApiHost.RUGCHECK,
            api_path("v1", "tokens", token.address, "insiders", "graph"),
            {},
            self._ttl,
            _INSIDER_GRAPH,
        )
        return report.to_risk(self._top_holder_count, graph.members())
