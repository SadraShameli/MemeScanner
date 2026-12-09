lazy import pytest

lazy from meme_scanner.domain.risk import ReportedRisk, RiskLevel
lazy from tests.builders import risk


@pytest.mark.parametrize(
    ("raw", "level"),
    [
        ("danger", RiskLevel.DANGER),
        ("WARN", RiskLevel.WARN),
        ("info", RiskLevel.INFO),
        ("critical", RiskLevel.WARN),
    ],
)
def test_levels_parse_and_unknown_ones_count_as_warnings(raw: str, level: RiskLevel) -> None:
    assert RiskLevel.parse(raw) is level


def test_risks_are_grouped_by_level() -> None:
    reported = (ReportedRisk(name="a", level=RiskLevel.DANGER), ReportedRisk(name="b", level=RiskLevel.WARN))
    flagged = risk(reported=reported)
    assert [r.name for r in flagged.risks_at(RiskLevel.DANGER)] == ["a"]
    assert flagged.risks_at(RiskLevel.INFO) == ()
