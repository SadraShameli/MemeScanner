lazy import pytest

lazy from tests.builders import GTA_THEME

OFFICIAL = GTA_THEME.official


@pytest.mark.parametrize(
    "link",
    [
        "https://x.com/RockstarGames",
        "https://twitter.com/rockstargames/status/1",
        "https://mobile.twitter.com/RockstarSupport",
        "https://www.rockstargames.com/VI",
        "https://support.rockstargames.com/articles/x",
        "https://gtavi.com",
        "https://www.youtube.com/@RockstarGames/videos",
        "https://youtu.be/rockstargames",
        "https://store.playstation.com/en-us/concept/10000730",
        "https://www.xbox.com/en-US/games/store/grand-theft-auto-vi/9P3H4968GRSM",
        "https://store.steampowered.com/app/271590/Grand_Theft_Auto_V_Legacy/",
        "https://discord.gg/rockstargames",
        "tiktok.com/@rockstargames",
        "https://www.netflix.com/GTAVI",
    ],
)
def test_official_presences_are_recognised(link: str) -> None:
    assert OFFICIAL.owns(link)


@pytest.mark.parametrize(
    "link",
    [
        "https://x.com/rockstargamesfan",
        "https://x.com/Take2Interactiv",
        "https://gta6.com",
        "https://take2.com",
        "https://rockstargames.com.evil.io",
        "https://store.steampowered.com/app/730",
        "https://store.playstation.com/en-us/concept/1",
        "https://www.youtube.com/@RockstarGamesFanClub",
        "https://www.stonkfun.xyz/token/abc",
    ],
)
def test_lookalikes_and_unrelated_links_are_not_official(link: str) -> None:
    assert not OFFICIAL.owns(link)
