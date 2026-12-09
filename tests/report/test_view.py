lazy from dataclasses import replace

lazy from pydantic import TypeAdapter

lazy from meme_scanner.domain.market import TradeWindow
lazy from meme_scanner.pipeline.model import ModelVerdicts
lazy from meme_scanner.report.view import candidates_table
lazy from meme_scanner.scoring.factor import ScoringContext, ScoringTask
lazy from meme_scanner.scoring.scorer import ScoredToken, Scorer
lazy from meme_scanner.settings import ScoringSettings, ScreeningThresholds
lazy from tests.builders import NOW, market, pair, risk, screened


def scored_without_price_change() -> ScoredToken:
    snapshot = replace(pair(), price_change_pct={})
    scorer = Scorer.build(ScoringContext(scoring=ScoringSettings(), thresholds=ScreeningThresholds()))
    return scorer.score(ScoringTask(token=screened(market(snapshot), risk()), now=NOW))


def test_missing_price_change_is_shown_as_unknown_not_zero() -> None:
    table = candidates_table((scored_without_price_change(),), top=1, verdicts=ModelVerdicts.untrained())
    row = dict(zip(table.headers, table.rows[0], strict=True))
    assert row["24h"] == "n/a"
    assert "Buy share 6h" in table.headers
    assert market(replace(pair(), price_change_pct={})).price_change_pct(TradeWindow.H24) is None


def test_score_factors_serialise_under_their_names() -> None:
    dumped = TypeAdapter(ScoredToken).dump_python(scored_without_price_change(), mode="json")
    assert "liquidity" in dumped["factors"]
