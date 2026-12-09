lazy import json
lazy from datetime import UTC, datetime
lazy from pathlib import Path

lazy import pytest

lazy from meme_scanner.domain.basket import BarSize, DipRule
lazy from meme_scanner.domain.catalyst import CatalystKind
lazy from meme_scanner.theme_file import BUNDLED_THEMES, ThemeFileError, load_theme, locate_theme
lazy from tests.builders import GTA_THEME

MINIMAL = {"key": "pepe", "title": "Pepe", "queries": ["PEPE"], "include": ["pepe"]}


def write(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "theme.json"
    path.write_text(body)
    return path


def test_every_bundled_theme_loads() -> None:
    themes = [load_theme(path) for path in sorted(BUNDLED_THEMES.glob("*.json"))]
    assert themes
    assert len({t.key for t in themes}) == len(themes)


def test_gta_theme_carries_queries_catalysts_and_an_analog() -> None:
    assert "Dacity" in GTA_THEME.queries
    assert {c.kind for c in GTA_THEME.catalysts} == set(CatalystKind)
    analogs = [c for c in GTA_THEME.catalysts if c.is_analog]
    assert [a.subjects[0].token.symbol for a in analogs] == ["TRUMP"]


def test_minimal_theme_without_release_or_catalysts(tmp_path: Path) -> None:
    theme = load_theme(write(tmp_path, json.dumps(MINIMAL)))
    assert theme.release is None
    assert theme.basket is None
    assert theme.timeline() == ()


def test_gta_theme_carries_the_scheduled_basket() -> None:
    basket = GTA_THEME.basket

    assert basket is not None
    assert basket.budget_usd == 2_200.0
    assert basket.rounds == (datetime(2026, 11, 13, 19, tzinfo=UTC),)
    assert basket.entries[0] == DipRule(
        ema_hours=48,
        below_ema=0.15,
        volume_hours=6,
        volume_ratio=1.0,
        until=datetime(2026, 11, 14, 6, tzinfo=UTC),
        bar=BarSize.QUARTER_HOUR,
    )
    assert basket.entries[1] == DipRule(
        ema_hours=2,
        below_ema=0.2,
        volume_hours=1,
        volume_ratio=0.0,
        until=datetime(2026, 11, 14, 6, tzinfo=UTC),
        bar=BarSize.MINUTE,
    )
    assert [(c.symbol, c.weight) for c in basket.coins] == [
        ("GTA6", 0.30),
        ("GATO", 0.25),
        ("DacityCoin", 0.15),
        ("Dacity", 0.15),
        ("CYBERLEEK", 0.15),
    ]
    assert basket.coins[1].address == "HsprHxBRgiVaQdRf3TnKNuZZtaX9JUSPgMFdAkk6pump"


BASKET = {
    "budget_usd": 100.0,
    "rounds": ["2026-11-13T21:00:00Z"],
    "coins": [{"address": "Mint", "symbol": "GTA6", "weight": 1.0}],
}
DIP = {
    "ema_hours": 24,
    "below_ema": 0.05,
    "volume_hours": 6,
    "volume_ratio": 1.5,
    "until": "2026-11-14T06:00:00Z",
}


@pytest.mark.parametrize(
    "body",
    [
        json.dumps(MINIMAL | {"queries": []}),
        json.dumps(MINIMAL | {"unknown": 1}),
        json.dumps(
            MINIMAL
            | {
                "catalysts": [
                    {"key": "a", "title": "A", "instant": "2025-01-01T00:00:00", "kind": "scheduled_hype"}
                ]
            }
        ),
        json.dumps(
            MINIMAL
            | {
                "release": {
                    "title": "r",
                    "date": "2026-01-01",
                    "reference": "Mars/Base",
                    "regions": [{"label": "Mars", "zone": "Mars/Base"}],
                }
            }
        ),
        '{"key": "x",',
        json.dumps(MINIMAL | {"basket": BASKET | {"budget_usd": 0}}),
        json.dumps(MINIMAL | {"basket": BASKET | {"rounds": []}}),
        json.dumps(MINIMAL | {"basket": BASKET | {"rounds": ["2026-11-13T21:00:00"]}}),
        json.dumps(MINIMAL | {"basket": BASKET | {"coins": []}}),
        json.dumps(MINIMAL | {"basket": BASKET | {"entries": [DIP | {"until": "2026-11-13T21:00:00Z"}]}}),
        json.dumps(MINIMAL | {"basket": BASKET | {"entries": [DIP | {"volume_hours": 48}]}}),
        json.dumps(MINIMAL | {"basket": BASKET | {"entries": [DIP | {"below_ema": 1.5}]}}),
        json.dumps(MINIMAL | {"basket": BASKET | {"entries": [DIP | {"bar": "7m"}]}}),
        json.dumps(MINIMAL | {"basket": BASKET | {"entries": [DIP, DIP | {"volume_ratio": -1}]}}),
        json.dumps(
            MINIMAL | {"basket": BASKET | {"coins": [{"address": "Mint", "symbol": "GTA6", "weight": 0}]}}
        ),
    ],
)
def test_invalid_theme_files_fail_loudly(tmp_path: Path, body: str) -> None:
    with pytest.raises(ThemeFileError):
        load_theme(write(tmp_path, body))


def test_missing_theme_file_fails_loudly(tmp_path: Path) -> None:
    with pytest.raises(ThemeFileError):
        load_theme(tmp_path / "absent.json")


def test_themes_are_found_by_bundled_name_or_by_path(tmp_path: Path) -> None:
    assert locate_theme("gta6") == BUNDLED_THEMES / "gta6.json"
    own = write(tmp_path, json.dumps(MINIMAL))
    assert locate_theme(str(own)) == own
