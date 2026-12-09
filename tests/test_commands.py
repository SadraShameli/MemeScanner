lazy import pytest

lazy from meme_scanner.commands import CommandRisk, TradeCommand

RISKS = (
    (TradeCommand.BUY, CommandRisk.LIVE),
    (TradeCommand.FUND, CommandRisk.LIVE),
    (TradeCommand.BASKET, CommandRisk.LIVE),
    (TradeCommand.RUN, CommandRisk.LIVE),
    (TradeCommand.SELL, CommandRisk.EXIT),
    (TradeCommand.SWEEP, CommandRisk.EXIT),
    (TradeCommand.PARK, CommandRisk.LIVE),
    (TradeCommand.UNPARK, CommandRisk.EXIT),
    (TradeCommand.STATUS, CommandRisk.NONE),
)


def test_every_trade_command_has_a_stated_live_risk() -> None:
    assert {command for command, _ in RISKS} == set(TradeCommand)


@pytest.mark.parametrize(("command", "risk"), RISKS)
def test_buying_and_restarting_are_live_while_selling_is_an_exit(
    command: TradeCommand, risk: CommandRisk
) -> None:
    assert command.live_risk is risk
