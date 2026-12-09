lazy from typing import override

lazy from meme_scanner.domain.alert import Alert, AlertKind
lazy from meme_scanner.domain.observation import TokenObservation
lazy from meme_scanner.domain.position import Position
lazy from meme_scanner.report.view import (
    LOCAL_FORMAT,
    MISSING,
    countdown,
    money,
    share,
    share_points,
    signed_pct,
)
lazy from meme_scanner.watch.detector import AlertDetector, WatchContext

KEY_SEPARATOR = ":"
HOURS = 3_600


def alert_key(kind: AlertKind, *parts: str) -> str:
    return KEY_SEPARATOR.join((kind.value, *parts))


def coin(observation: TokenObservation) -> str:
    token = observation.token
    return f"{token.symbol} ({token.name}) on {token.chain.value}"


def describe(observation: TokenObservation) -> tuple[str, ...]:
    token = observation.token
    holders = MISSING if observation.holders is None else f"{observation.holders:,}"
    return (
        (
            f"Market cap {money(observation.market_cap_usd)}, liquidity {money(observation.liquidity_usd)}, "
            f"24h volume {money(observation.volume_24h_usd)}"
        ),
        (
            f"Holders {holders}, top 10 {share_points(observation.top10_pct)}, "
            f"insider clusters {share(observation.insider_share)}"
        ),
        f"Address {token.address}",
        token.chain.dexscreener_token_url(token.address),
    )


def per_token(kind: AlertKind, observation: TokenObservation, *parts: str) -> str:
    return alert_key(kind, observation.token.chain.value, observation.token.address, *parts)


class NewSafeCoinDetector(AlertDetector):
    @override
    def detect(self, context: WatchContext) -> tuple[Alert, ...]:
        previous = context.previous
        if previous is None:
            return ()
        fresh = [
            o
            for ref, o in context.current.items()
            if not o.rejected and (ref not in previous or previous[ref].rejected)
        ]
        return tuple(
            Alert(
                kind=AlertKind.NEW_SAFE_COIN,
                key=per_token(AlertKind.NEW_SAFE_COIN, o),
                headline=f"New {context.theme.title} coin passed the safety screen: {coin(o)}",
                details=(*describe(o), *o.findings),
                token=o.token.ref,
            )
            for o in fresh
        )


class LiquidityPulledDetector(AlertDetector):
    @override
    def detect(self, context: WatchContext) -> tuple[Alert, ...]:
        floor = self._settings.min_liquidity_for_drop_usd
        keep = 1 - self._settings.liquidity_drop_share
        pulled = [
            (before, after)
            for before, after in context.pairs()
            if before.liquidity_usd >= floor and after.liquidity_usd <= before.liquidity_usd * keep
        ]
        return tuple(
            Alert(
                kind=AlertKind.LIQUIDITY_PULLED,
                key=per_token(AlertKind.LIQUIDITY_PULLED, after, context.day),
                headline=f"Liquidity pulled on {coin(after)}",
                details=(
                    f"Liquidity {money(before.liquidity_usd)} -> {money(after.liquidity_usd)}",
                    *describe(after),
                ),
                token=after.token.ref,
            )
            for before, after in pulled
        )


class InsidersGrowingDetector(AlertDetector):
    @override
    def detect(self, context: WatchContext) -> tuple[Alert, ...]:
        jump = self._settings.insider_jump_share
        growing = [
            (before, after)
            for before, after in context.pairs()
            if before.insider_share is not None
            and after.insider_share is not None
            and after.insider_share - before.insider_share >= jump
        ]
        return tuple(
            Alert(
                kind=AlertKind.INSIDERS_GROWING,
                key=per_token(AlertKind.INSIDERS_GROWING, after, context.day),
                headline=f"Insider wallet clusters growing on {coin(after)}",
                details=(
                    f"Insider clusters {share(before.insider_share)} -> {share(after.insider_share)}",
                    *describe(after),
                ),
                token=after.token.ref,
            )
            for before, after in growing
        )


class TopHoldersGrowingDetector(AlertDetector):
    @override
    def detect(self, context: WatchContext) -> tuple[Alert, ...]:
        jump = self._settings.top_holders_jump_points
        growing = [
            (before, after)
            for before, after in context.pairs()
            if before.top10_pct is not None
            and after.top10_pct is not None
            and after.top10_pct - before.top10_pct >= jump
        ]
        return tuple(
            Alert(
                kind=AlertKind.TOP_HOLDERS_GROWING,
                key=per_token(AlertKind.TOP_HOLDERS_GROWING, after, context.day),
                headline=f"Top holders accumulating on {coin(after)}",
                details=(
                    f"Top 10 share {share_points(before.top10_pct)} -> {share_points(after.top10_pct)}",
                    *describe(after),
                ),
                token=after.token.ref,
            )
            for before, after in growing
        )


class NewlyRejectedDetector(AlertDetector):
    @override
    def detect(self, context: WatchContext) -> tuple[Alert, ...]:
        flipped = [
            (before, after) for before, after in context.pairs() if not before.rejected and after.rejected
        ]
        return tuple(
            Alert(
                kind=AlertKind.NEWLY_REJECTED,
                key=per_token(AlertKind.NEWLY_REJECTED, after, context.day),
                headline=f"{coin(after)} no longer passes the safety screen",
                details=(*after.findings, *describe(after)),
                token=after.token.ref,
            )
            for _, after in flipped
        )


class PositionDetector(AlertDetector):
    @override
    def detect(self, context: WatchContext) -> tuple[Alert, ...]:
        alerts: list[Alert] = []
        for position in context.positions:
            current = context.current.get(position.token)
            if current is None or current.price_usd is None:
                continue
            alerts.extend(self._levels(position, current))
            before = None if context.previous is None else context.previous.get(position.token)
            if before is not None and self._drained(before, current):
                alerts.append(
                    Alert(
                        kind=AlertKind.POSITION_LIQUIDITY,
                        key=per_token(AlertKind.POSITION_LIQUIDITY, current, context.day),
                        headline=f"Liquidity draining on your position {coin(current)}",
                        details=(
                            f"Liquidity {money(before.liquidity_usd)} -> {money(current.liquidity_usd)}",
                            *describe(current),
                        ),
                        token=position.token,
                    )
                )
        return tuple(alerts)

    def _drained(self, before: TokenObservation, after: TokenObservation) -> bool:
        return after.liquidity_usd <= before.liquidity_usd * (1 - self._settings.liquidity_drop_share)

    @staticmethod
    def _levels(position: Position, current: TokenObservation) -> tuple[Alert, ...]:
        price = current.price_usd
        if price is None:
            return ()
        multiple = position.multiple(price)
        entry = f"{position.entry_price_usd:g}"
        status = f"Price {price:g} vs entry {entry}: {signed_pct(multiple - 1)}"
        if price >= position.take_profit_price:
            return (
                Alert(
                    kind=AlertKind.TAKE_PROFIT,
                    key=per_token(AlertKind.TAKE_PROFIT, current, entry),
                    headline=f"Take-profit level reached on {coin(current)}: consider taking your stake out",
                    details=(status, *describe(current)),
                    token=position.token,
                ),
            )
        if price <= position.stop_price:
            return (
                Alert(
                    kind=AlertKind.STOP_LOSS,
                    key=per_token(AlertKind.STOP_LOSS, current, entry),
                    headline=f"Stop level hit on {coin(current)}",
                    details=(status, *describe(current)),
                    token=position.token,
                ),
            )
        return ()


class ReleaseCountdownDetector(AlertDetector):
    @override
    def detect(self, context: WatchContext) -> tuple[Alert, ...]:
        release = context.theme.release
        if release is None:
            return ()
        alerts: list[Alert] = []
        unlocks = release.unlocks()
        for unlock in dict.fromkeys((unlocks[0], release.reference_unlock)):
            remaining = unlock.remaining(context.now)
            hours_left = remaining.total_seconds() / HOURS
            reached = [h for h in self._settings.countdown_hours if 0 < hours_left <= h]
            if not reached:
                continue
            milestone = min(reached)
            alerts.append(
                Alert(
                    kind=AlertKind.RELEASE_COUNTDOWN,
                    key=alert_key(AlertKind.RELEASE_COUNTDOWN, unlock.region.zone_name, str(milestone)),
                    headline=f"{release.title} in {unlock.region.label} in {countdown(remaining)}",
                    details=(
                        f"Unlocks {unlock.local_time.strftime(LOCAL_FORMAT)}",
                        (
                            "Scheduled events: past GTA coins peaked before the event; trade the run-up, "
                            "not the release."
                        ),
                    ),
                    token=None,
                )
            )
        return tuple(alerts)


class FollowedWalletBuyDetector(AlertDetector):
    @override
    def detect(self, context: WatchContext) -> tuple[Alert, ...]:
        coins = {ref.address: o for ref, o in context.current.items()}
        alerts: list[Alert] = []
        for followed in context.followed_buys:
            buy = followed.buy
            observation = coins.get(buy.mint)
            if observation is None:
                continue
            alerts.append(
                Alert(
                    kind=AlertKind.FOLLOWED_WALLET_BUY,
                    key=per_token(AlertKind.FOLLOWED_WALLET_BUY, observation, buy.wallet, context.day),
                    headline=f"Followed wallet bought {coin(observation)} for {buy.sol:.2f} SOL",
                    details=(
                        f"Wallet {buy.wallet}: {followed.record}",
                        f"Bought {buy.at.strftime(LOCAL_FORMAT)}",
                        *describe(observation),
                    ),
                    token=observation.token.ref,
                )
            )
        return tuple(alerts)


DETECTOR_TYPES = AlertDetector.concrete_types()
