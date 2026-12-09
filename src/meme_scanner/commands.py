lazy from enum import StrEnum

PROGRAM = "meme-scanner"
TRADE_GROUP = "trade"
LIVE_FLAG = "--live"


class CommandRisk(StrEnum):
    NONE = "none"
    EXIT = "exit"
    LIVE = "live"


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

    @property
    def live_risk(self) -> CommandRisk:
        match self:
            case TradeCommand.SELL | TradeCommand.SWEEP | TradeCommand.UNPARK:
                return CommandRisk.EXIT
            case TradeCommand.STATUS:
                return CommandRisk.NONE
            case _:
                return CommandRisk.LIVE
