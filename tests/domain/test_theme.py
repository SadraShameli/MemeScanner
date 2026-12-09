lazy import pytest

lazy from tests.builders import GTA_THEME

MATCHER = GTA_THEME.matcher()


@pytest.mark.parametrize(
    ("name", "symbol"),
    [
        ("GTA VI", "GTA6"),
        ("Grand Theft Apes", "GTA"),
        ("Lucia From GTA 6", "Lucia"),
        ("State of Leonida", "Leonida"),
        ("Vice-City Nights", "VICE"),
        ("Dacity Coin", "DACITY"),
        ("AudaCity", "DacityCoin"),
        ("CyberLeek", "CYBERLEEK"),
        ("Jason Duval", "JASON"),
        ("GTAVI", "GTAVI"),
        ("Lúcia", "LUCIA"),
        ("侠盗猎车手 VI", "GTA6CN"),
    ],
)
def test_theme_names_and_lore_aliases_match(name: str, symbol: str) -> None:
    assert MATCHER.matches(name, symbol)


@pytest.mark.parametrize(
    ("name", "symbol"),
    [
        ("Bonk", "BONK"),
        ("Gigachad", "GIGA"),
        ("Jason Derulo", "JASON"),
        ("Megatron", "MEGA"),
        ("Luciana", "LUCI"),
        ("Rockstar Energy", "RSE"),
        ("Rockstars United", "RSU"),
    ],
)
def test_unrelated_and_excluded_names_do_not_match(name: str, symbol: str) -> None:
    assert not MATCHER.matches(name, symbol)
