lazy import asyncio
lazy import logging
lazy from collections.abc import Mapping
lazy from datetime import datetime, timedelta

lazy from meme_scanner.domain.wallets import FollowedBuy
lazy from meme_scanner.sources.http import HttpGatewayError
lazy from meme_scanner.sources.ports import WalletActivitySource

logger = logging.getLogger(__name__)


class WalletFollower:
    def __init__(
        self, source: WalletActivitySource, records: Mapping[str, str], first_lookback: timedelta
    ) -> None:
        self._source = source
        self._records = dict(records)
        self._first_lookback = first_lookback
        self._checked: dict[str, datetime] = {}

    @property
    def wallets(self) -> int:
        return len(self._records)

    async def buys(self, now: datetime) -> tuple[FollowedBuy, ...]:
        found = await asyncio.gather(*(self._wallet(wallet, now) for wallet in self._records))
        return tuple(b for batch in found for b in batch)

    async def _wallet(self, wallet: str, now: datetime) -> tuple[FollowedBuy, ...]:
        since = self._checked.setdefault(wallet, now - self._first_lookback)
        try:
            bought = await self._source.buys(wallet, since, now)
        except HttpGatewayError as error:
            logger.warning("recent buys of %s not read this cycle, retried next cycle: %s", wallet, error)
            return ()
        self._checked[wallet] = now
        return tuple(FollowedBuy(buy=b, record=self._records[wallet]) for b in bought)
