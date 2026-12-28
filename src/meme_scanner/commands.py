lazy from enum import StrEnum

TRADE_GROUP = "trade"


class TradeCommand(StrEnum):
    BUY = "buy"
    SELL = "sell"
    FUND = "fund"
    SWEEP = "sweep"
    PARK = "park"
    UNPARK = "unpark"
    BASKET = "basket"
    RUN = "run"
    STATUS = "status"
