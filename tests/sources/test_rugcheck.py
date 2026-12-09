lazy import json

lazy import pytest
lazy from pydantic import ValidationError

lazy from meme_scanner.domain.risk import RiskLevel
lazy from meme_scanner.sources.rugcheck import RugInsiderGraph, RugReport
lazy from tests.builders import fixture_bytes

SMALL_NETWORK_HOLDERS = (
    "Beqv6dzTcjV2eodo8RRXCiCcnSYrS1vkQKhfqwHXqeit",
    "8Sf5C4Wv6NFaxa65BxDfha6zuE2SBpd2urtXyRTYa8Eb",
)
LARGE_NETWORK_HOLDER = "CdMRJEA33ee3JsLjMNkc9LohTkczSpom63vkyRu988qa"
NO_INSIDERS: frozenset[str] = frozenset()


@pytest.fixture
def report() -> RugReport:
    return RugReport.model_validate_json(fixture_bytes("rugcheck_report.json"))


@pytest.fixture
def graph() -> RugInsiderGraph:
    return RugInsiderGraph.model_validate_json(fixture_bytes("rugcheck_insider_graph.json"))


def test_pool_vaults_are_excluded_from_top_holder_concentration(report: RugReport) -> None:
    risk = report.to_risk(top_holder_count=10, insiders=NO_INSIDERS)
    holders = report.top_holders or []
    expected = sum(h.pct for h in holders[1:11])
    assert risk.top_holders_pct == pytest.approx(expected)


def test_insiders_are_small_network_wallets_among_the_current_top_holders(
    report: RugReport, graph: RugInsiderGraph
) -> None:
    risk = report.to_risk(top_holder_count=10, insiders=graph.members())
    held = sum(h.amount for h in report.top_holders or [] if h.owner in SMALL_NETWORK_HOLDERS)
    assert risk.insider_network_share == pytest.approx(held / report.token.supply)
    assert 0.05 < risk.insider_network_share < 0.07


def test_network_transfer_totals_without_current_holdings_are_not_insiders(report: RugReport) -> None:
    risk = report.to_risk(top_holder_count=10, insiders=NO_INSIDERS)
    assert risk.insider_network_share == 0.0


def test_wallets_in_large_networks_are_not_insiders(graph: RugInsiderGraph) -> None:
    members = graph.members()
    assert LARGE_NETWORK_HOLDER not in members
    assert set(SMALL_NETWORK_HOLDERS) <= members


def test_pool_accounts_never_count_as_insiders(report: RugReport) -> None:
    risk = report.to_risk(top_holder_count=10, insiders=frozenset({"AmmAuthority111", "PoolVault111"}))
    assert risk.insider_network_share == 0.0


def test_an_empty_graph_has_no_insiders() -> None:
    assert RugInsiderGraph.model_validate_json(b"[]").members() == NO_INSIDERS


def test_reported_risks_keep_their_levels(report: RugReport) -> None:
    risk = report.to_risk(top_holder_count=10, insiders=NO_INSIDERS)
    assert [r.name for r in risk.risks_at(RiskLevel.DANGER)] == ["Low Liquidity"]
    assert [r.name for r in risk.risks_at(RiskLevel.WARN)] == ["High holder correlation"]
    assert not risk.mint_authority_active


def _payload(**changes: object) -> bytes:
    data = json.loads(fixture_bytes("rugcheck_report.json"))
    data.update(changes)
    return json.dumps(data).encode()


def test_null_holder_data_is_unknown_not_perfect(graph: RugInsiderGraph) -> None:
    risk = RugReport.model_validate_json(_payload(topHolders=None, totalHolders=None)).to_risk(
        top_holder_count=10, insiders=graph.members()
    )
    assert risk.top_holders_pct is None
    assert risk.holder_count is None
    assert risk.insider_network_share == 0.0


def test_a_report_without_holder_fields_is_rejected_as_malformed() -> None:
    data = json.loads(fixture_bytes("rugcheck_report.json"))
    del data["topHolders"]
    with pytest.raises(ValidationError):
        RugReport.model_validate_json(json.dumps(data))


def test_unknown_risk_levels_count_as_warnings() -> None:
    risk = RugReport.model_validate_json(
        _payload(risks=[{"name": "New thing", "level": "critical"}])
    ).to_risk(top_holder_count=10, insiders=NO_INSIDERS)
    assert [r.name for r in risk.risks_at(RiskLevel.WARN)] == ["New thing"]
