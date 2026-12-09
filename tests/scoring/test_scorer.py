lazy import math

lazy from meme_scanner.scoring.factor import FactorId, ScoringContext, ScoringTask
lazy from meme_scanner.scoring.scorer import Scorer
lazy from meme_scanner.screening.rule import Finding, RuleId, Severity
lazy from meme_scanner.screening.screener import ScreenedToken
lazy from meme_scanner.settings import ScoringSettings, ScreeningThresholds
lazy from tests.builders import NOW, PairSpec, market, pair, risk, screened

SETTINGS = ScoringSettings()
SCORER = Scorer.build(ScoringContext(scoring=SETTINGS, thresholds=ScreeningThresholds()))


def scored(token: ScreenedToken) -> float:
    return SCORER.score(ScoringTask(token=token, now=NOW)).score


def test_every_factor_id_has_exactly_one_registered_factor() -> None:
    assert sorted(f.factor_id for f in SCORER.factors) == sorted(FactorId)


def test_factor_weights_sum_to_one() -> None:
    assert math.isclose(sum(f.weight for f in SCORER.factors), 1.0)


def test_deeper_liquidity_and_wider_distribution_score_higher() -> None:
    thin = screened(market(pair(PairSpec(liquidity=30_000))), risk(top_holders_pct=30.0))
    deep = screened(market(pair(PairSpec(liquidity=900_000))), risk(top_holders_pct=8.0))
    assert scored(deep) > scored(thin)


def test_unknown_holder_data_scores_nothing_for_those_factors() -> None:
    known = SCORER.score(ScoringTask(token=screened(market(), risk()), now=NOW))
    unknown = SCORER.score(
        ScoringTask(token=screened(market(), risk(top_holders_pct=None, holder_count=None)), now=NOW)
    )
    assert unknown.factors[FactorId.DISTRIBUTION] == 0.0
    assert unknown.factors[FactorId.HOLDERS] == 0.0
    assert unknown.score < known.score


def test_each_warning_costs_a_fixed_penalty() -> None:
    clean = screened(market(), risk())
    warned = clean.extended((Finding(rule=RuleId.MIN_AGE, severity=Severity.WARN, message="young"),))
    assert math.isclose(scored(clean) - scored(warned), SETTINGS.warning_penalty_points)


def test_scores_stay_within_zero_and_one_hundred() -> None:
    result = SCORER.score(ScoringTask(token=screened(market(), risk()), now=NOW))
    assert 0 <= result.score <= 100
    assert all(0 <= value <= 1 for value in result.factors.values())
