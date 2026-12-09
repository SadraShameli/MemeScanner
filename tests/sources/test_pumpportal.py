lazy import asyncio
lazy import json
lazy import logging
lazy from datetime import UTC, datetime, timedelta
lazy from typing import override

lazy import pytest
lazy from pydantic import TypeAdapter

lazy from meme_scanner.domain.trading import CurveLaunch, LaunchedCoin
lazy from meme_scanner.settings import StreamSettings
lazy from meme_scanner.sources.ports import LaunchListener
lazy from meme_scanner.sources.pumpportal import PumpPortalLaunches
lazy from meme_scanner.sources.stream import StreamKeeper
lazy from tests.builders import ScriptedDialer, ScriptedSocket, fixture_bytes, json_object, running

FRAMES = TypeAdapter(dict[str, str]).validate_json(fixture_bytes("pumpportal_frames.json"))
SEEN = datetime(2026, 11, 13, 14, 30, tzinfo=UTC)
SETTINGS = StreamSettings(backoff_base=timedelta(0), launch_silence=timedelta(milliseconds=20))
SUBSCRIBE = '{"method":"subscribeNewToken"}'
UNREADABLE = '{"txType":"create","mint":"NoNameMint"}'
CURVE_FIELDS = frozenset({"vSolInBondingCurve", "vTokensInBondingCurve", "bondingCurveKey", "marketCapSol"})


class RecordingLaunches(LaunchListener):
    def __init__(self, expected: int) -> None:
        self._expected = expected
        self.launches: list[CurveLaunch] = []
        self.done = asyncio.Event()

    @override
    async def launched(self, launch: CurveLaunch) -> None:
        self.launches.append(launch)
        if len(self.launches) >= self._expected:
            self.done.set()


def feed_over(dialer: ScriptedDialer) -> PumpPortalLaunches:
    return PumpPortalLaunches(StreamKeeper(dialer, SETTINGS), SETTINGS, lambda: SEEN)


async def test_live_creation_frames_become_launches_priced_at_their_first_trade() -> None:
    frames = (FRAMES["ack"], FRAMES["create_with_buy"], UNREADABLE, FRAMES["create_without_buy"])
    socket = ScriptedSocket(frames)
    listener = RecordingLaunches(expected=2)

    async with running(feed_over(ScriptedDialer((socket,))).run(listener), listener.done):
        pass

    bought, bare = listener.launches
    assert socket.sent == [SUBSCRIBE]
    assert bought.coin == LaunchedCoin(
        "F2oZcRFVMMZaLLSETPdVqQ4gpLZh8gfN8Ubcnz1Dpump",
        "Speed",
        "THIS IS THE FRONT, check 0:35",
        SEEN,
        authorities_revoked=True,
    )
    assert bought.launch_price_sol == pytest.approx(0.000987653 / 35323.892708)
    assert bare.coin.mint == "DL9B7XJ77kHdFwj4zPPCjqovsSLTvHMYXYadxDdGXz2X"
    assert bare.launch_price_sol == pytest.approx(30 / 1_073_000_000)


async def test_a_launch_from_another_pool_is_left_to_the_search_without_a_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    fields = json_object(FRAMES["create_without_buy"])
    off_curve = {k: v for k, v in fields.items() if k not in CURVE_FIELDS} | {"pool": "bonk"}
    socket = ScriptedSocket((json.dumps(off_curve), FRAMES["create_with_buy"]))
    listener = RecordingLaunches(expected=1)

    with caplog.at_level(logging.WARNING):
        async with running(feed_over(ScriptedDialer((socket,))).run(listener), socket.drained):
            pass

    assert [launch.coin.symbol for launch in listener.launches] == ["Speed"]
    assert caplog.text == ""


async def test_a_silent_socket_is_replaced_and_subscribed_again() -> None:
    quiet = ScriptedSocket()
    lively = ScriptedSocket((FRAMES["create_with_buy"],))
    listener = RecordingLaunches(expected=1)

    async with running(feed_over(ScriptedDialer((quiet, lively))).run(listener), listener.done):
        pass

    assert quiet.closed
    assert quiet.sent == lively.sent == [SUBSCRIBE]
    assert [launch.coin.symbol for launch in listener.launches] == ["Speed"]
