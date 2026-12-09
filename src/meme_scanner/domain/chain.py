lazy from enum import StrEnum
lazy from typing import Self


class Chain(StrEnum):
    SOLANA = "solana"
    ETHEREUM = "ethereum"
    BSC = "bsc"
    BASE = "base"

    @classmethod
    def parse(cls, raw: str) -> Self | None:
        try:
            return cls(raw)
        except ValueError:
            return None

    @classmethod
    def from_gecko_network(cls, network: str) -> Self | None:
        return next((chain for chain in cls if chain.gecko_network == network), None)

    @property
    def gecko_network(self) -> str:
        match self:
            case Chain.SOLANA:
                return "solana"
            case Chain.ETHEREUM:
                return "eth"
            case Chain.BSC:
                return "bsc"
            case Chain.BASE:
                return "base"

    @property
    def birdeye_chain(self) -> str:
        match self:
            case Chain.SOLANA:
                return "solana"
            case Chain.ETHEREUM:
                return "ethereum"
            case Chain.BSC:
                return "bsc"
            case Chain.BASE:
                return "base"

    @property
    def has_rug_report(self) -> bool:
        return self is Chain.SOLANA

    @property
    def has_jupiter_charts(self) -> bool:
        return self is Chain.SOLANA

    @property
    def has_jupiter_assets(self) -> bool:
        return self is Chain.SOLANA

    def dexscreener_token_url(self, address: str) -> str:
        return f"https://dexscreener.com/{self.value}/{address}"

    def dexscreener_url(self, pair_address: str) -> str:
        return f"https://dexscreener.com/{self.value}/{pair_address.lower()}"
