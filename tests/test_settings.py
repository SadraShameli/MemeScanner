lazy from datetime import timedelta
lazy from pathlib import Path

lazy from meme_scanner.settings import (
    BIRDEYE_KEY_VARIABLE,
    DEFAULT_HOME,
    HOME_VARIABLE,
    Settings,
    StreamHost,
    StreamSettings,
)


def test_reconnect_waits_double_from_the_base_and_stop_at_the_ceiling() -> None:
    settings = StreamSettings(backoff_base=timedelta(seconds=1), backoff_max=timedelta(minutes=1))

    waits = [settings.backoff(failures) for failures in (0, 1, 2, 5, 6, 400)]

    assert waits == [timedelta(seconds=s) for s in (1, 2, 4, 32, 60, 60)]


def test_stream_hosts_name_their_websocket_addresses() -> None:
    assert StreamHost.PUMPPORTAL.url == "wss://pumpportal.fun/api/data"
    assert StreamHost.SOLANA_PUBLIC.url == "wss://api.mainnet-beta.solana.com"


def test_settings_from_an_empty_environment_use_the_repository_data_folder() -> None:
    settings = Settings.from_environment({})

    assert (settings.home, settings.birdeye_api_key) == (DEFAULT_HOME, "")


def test_settings_from_the_environment_take_its_home_and_keys() -> None:
    settings = Settings.from_environment({HOME_VARIABLE: "/srv/scanner", BIRDEYE_KEY_VARIABLE: "key"})

    assert (settings.home, settings.birdeye_api_key) == (Path("/srv/scanner"), "key")
