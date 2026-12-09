lazy from dataclasses import dataclass

lazy from meme_scanner.domain.market import TokenRef


@dataclass(frozen=True, slots=True)
class Position:
    token: TokenRef
    entry_price_usd: float
    take_profit_multiple: float
    stop_multiple: float

    @property
    def take_profit_price(self) -> float:
        return self.entry_price_usd * self.take_profit_multiple

    @property
    def stop_price(self) -> float:
        return self.entry_price_usd * self.stop_multiple

    def multiple(self, price_usd: float) -> float:
        return price_usd / self.entry_price_usd
