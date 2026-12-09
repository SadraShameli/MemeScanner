lazy from datetime import UTC, datetime, timedelta
lazy from typing import override

lazy from meme_scanner.domain.wallets import WalletBuy
lazy from meme_scanner.sources.http import HttpGatewayError
lazy from meme_scanner.sources.ports import WalletActivitySource
lazy from meme_scanner.watch.follow import WalletFollower

START = datetime(2026, 11, 12, tzinfo=UTC)
STEP = timedelta(minutes=5)


class Activity(WalletActivitySource):
    def __init__(self) -> None:
        self.asked: list[tuple[str, datetime, datetime]] = []
        self.failing = {"Flaky"}

    @override
    async def buys(self, wallet: str, since: datetime, until: datetime) -> tuple[WalletBuy, ...]:
        self.asked.append((wallet, since, until))
        if wallet in self.failing:
            raise HttpGatewayError(wallet)
        return (WalletBuy(wallet, "Coin", 1.0, until),)


async def test_each_wallet_is_read_from_its_last_successful_check() -> None:
    activity = Activity()
    follower = WalletFollower(activity, {"Steady": "won 3", "Flaky": "won 2"}, STEP)

    first = await follower.buys(START)
    activity.failing.clear()
    second = await follower.buys(START + STEP)

    assert [f.buy.wallet for f in first] == ["Steady"]
    assert [(f.buy.wallet, f.record) for f in second] == [("Steady", "won 3"), ("Flaky", "won 2")]
    assert activity.asked[2:] == [("Steady", START, START + STEP), ("Flaky", START - STEP, START + STEP)]
