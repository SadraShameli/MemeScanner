lazy from dataclasses import replace
lazy from datetime import datetime, timedelta
lazy from typing import TypedDict, Unpack

lazy from meme_scanner.domain.alert import AlertKind
lazy from meme_scanner.domain.market import TokenRef
lazy from meme_scanner.domain.observation import TokenObservation
lazy from meme_scanner.domain.position import Position
lazy from meme_scanner.domain.wallets import FollowedBuy, WalletBuy
lazy from meme_scanner.settings import WatchSettings
lazy from meme_scanner.watch.detector import WatchContext
lazy from meme_scanner.watch.detectors import DETECTOR_TYPES
lazy from tests.builders import GTA_THEME, NOW, PairSpec, identity, market, pair, risk, screened

DETECTORS = tuple(kind(WatchSettings()) for kind in DETECTOR_TYPES)
QUIET = NOW - timedelta(days=30)


class ObservationChanges(TypedDict, total=False):
    rejected: bool
    price_usd: float | None
    liquidity_usd: float
    insider_share: float | None
    top10_pct: float | None


def observed(symbol: str, **changes: Unpack[ObservationChanges]) -> TokenObservation:
    base = screened(market(pair(PairSpec(token=identity(symbol, f"GTA {symbol}")))), risk()).observe(50.0)
    return replace(base, **changes)


def kinds(context: WatchContext) -> list[AlertKind]:
    return sorted(alert.kind for detector in DETECTORS for alert in detector.detect(context))


def context(
    current: list[TokenObservation],
    previous: list[TokenObservation] | None,
    positions: tuple[Position, ...] = (),
    now: datetime = QUIET,
    followed: tuple[FollowedBuy, ...] = (),
) -> WatchContext:
    return WatchContext(
        theme=GTA_THEME,
        now=now,
        current={o.token.ref: o for o in current},
        previous=None if previous is None else {o.token.ref: o for o in previous},
        positions=positions,
        followed_buys=followed,
    )


def test_the_first_run_only_seeds_and_stays_quiet() -> None:
    assert kinds(context([observed("A")], None)) == []


def test_new_and_newly_passing_coins_are_announced_once_per_token() -> None:
    found = context([observed("NEW"), observed("FIXED")], [observed("FIXED", rejected=True)])
    assert kinds(found) == [AlertKind.NEW_SAFE_COIN, AlertKind.NEW_SAFE_COIN]


def test_rug_warnings_fire_on_drained_liquidity_growing_insiders_and_top_holders() -> None:
    before = observed("R", liquidity_usd=200_000.0, insider_share=0.05, top10_pct=12.0)
    after = observed("R", liquidity_usd=60_000.0, insider_share=0.30, top10_pct=40.0)
    assert kinds(context([after], [before])) == sorted(
        [AlertKind.LIQUIDITY_PULLED, AlertKind.INSIDERS_GROWING, AlertKind.TOP_HOLDERS_GROWING]
    )


def test_a_coin_that_starts_failing_the_screen_is_flagged() -> None:
    assert kinds(context([observed("F", rejected=True)], [observed("F")])) == [AlertKind.NEWLY_REJECTED]


def test_positions_alert_at_take_profit_stop_and_draining_liquidity() -> None:
    token = identity("HELD", "GTA HELD").ref
    position = Position(token=token, entry_price_usd=0.001, take_profit_multiple=2.0, stop_multiple=0.5)
    up = observed("HELD", price_usd=0.0025)
    down = observed("HELD", price_usd=0.0004, liquidity_usd=50_000.0)
    assert AlertKind.TAKE_PROFIT in kinds(context([up], [up], (position,)))
    drained = kinds(context([down], [observed("HELD", liquidity_usd=150_000.0)], (position,)))
    assert AlertKind.STOP_LOSS in drained
    assert AlertKind.POSITION_LIQUIDITY in drained


def test_release_countdown_announces_the_first_unlock_and_amsterdam() -> None:
    release = GTA_THEME.release
    assert release is not None
    now = release.reference_unlock.instant - timedelta(hours=23)
    alerts = [a for d in DETECTORS for a in d.detect(context([], [], now=now))]
    assert {a.kind for a in alerts} == {AlertKind.RELEASE_COUNTDOWN}
    assert len(alerts) == 2
    assert any("Amsterdam" in a.headline for a in alerts)


def test_every_alert_kind_has_a_detector_that_can_raise_it() -> None:
    release = GTA_THEME.release
    assert release is not None
    held = Position(
        token=TokenRef(chain=identity("HELD").chain, address=identity("HELD").address),
        entry_price_usd=0.001,
        take_profit_multiple=2.0,
        stop_multiple=0.5,
    )
    scenarios = [
        context([observed("NEW")], []),
        context(
            [observed("R", liquidity_usd=60_000.0, insider_share=0.3, top10_pct=40.0)],
            [observed("R", liquidity_usd=200_000.0, insider_share=0.0, top10_pct=10.0)],
        ),
        context([observed("F", rejected=True)], [observed("F")]),
        context([observed("HELD", price_usd=0.003)], [], (held,)),
        context(
            [observed("HELD", price_usd=0.0001, liquidity_usd=10_000.0)],
            [observed("HELD", liquidity_usd=100_000.0)],
            (held,),
        ),
        context([], [], now=release.reference_unlock.instant - timedelta(hours=2)),
        context([observed("COPY")], [observed("COPY")], followed=(bought("COPY"),)),
    ]
    raised = {kind for scenario in scenarios for kind in kinds(scenario)}
    assert raised == set(AlertKind)


def bought(symbol: str) -> FollowedBuy:
    return FollowedBuy(WalletBuy("Smart", identity(symbol).address, 1.5, QUIET), "won 3 of 3 past events")


def test_a_followed_wallet_buying_a_theme_coin_is_announced_once_a_day() -> None:
    tracked = observed("GTAX")
    buys = (bought("GTAX"), bought("GTAX"), bought("ELSEWHERE"))

    alerts = [a for d in DETECTORS for a in d.detect(context([tracked], [tracked], followed=buys))]

    assert [a.kind for a in alerts] == [AlertKind.FOLLOWED_WALLET_BUY] * 2
    assert len({a.key for a in alerts}) == 1
    assert "1.50 SOL" in alerts[0].headline
    assert "won 3 of 3 past events" in alerts[0].text()
