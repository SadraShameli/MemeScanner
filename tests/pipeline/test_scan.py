lazy from dataclasses import replace
lazy from typing import override

lazy from meme_scanner.domain.chain import Chain
lazy from meme_scanner.domain.market import TokenIdentity, TokenMarket
lazy from meme_scanner.domain.risk import TokenRisk
lazy from meme_scanner.parallel import CpuPool
lazy from meme_scanner.pipeline.scan import ScanOracles, TokenScanner
lazy from meme_scanner.scoring.factor import ScoringContext
lazy from meme_scanner.scoring.scorer import Scorer
lazy from meme_scanner.screening.registry import RuleSet
lazy from meme_scanner.screening.rule import RuleContext, RuleId, Severity
lazy from meme_scanner.screening.rules import RULE_TYPES
lazy from meme_scanner.screening.screener import Screener
lazy from meme_scanner.settings import ScoringSettings, ScreeningThresholds
lazy from meme_scanner.sources.http import UpstreamStatusError, UpstreamUnavailableError
lazy from meme_scanner.sources.ports import RiskOracle
lazy from tests.builders import (
    GTA_THEME,
    HEALTHY_ACTIVITY,
    NOW,
    SAFE_RISK,
    PairSpec,
    ScriptedActivity,
    ScriptedPromotions,
    identity,
    market,
    pair,
)

SAFE = identity("SAFE", "GTA Safe")
UNINDEXED = identity("NEW", "GTA New")
OUTAGE = identity("DOWN", "GTA Down")
THIN = identity("THIN", "GTA Thin")
EVM = identity("BASED", "GTA Based", chain=Chain.BASE)


class ScriptedOracle(RiskOracle):
    def __init__(self) -> None:
        self.asked: list[str] = []

    @override
    async def assess(self, token: TokenIdentity) -> TokenRisk:
        self.asked.append(token.symbol)
        if token == UNINDEXED:
            raise UpstreamStatusError(token.address, 404)
        if token == OUTAGE:
            raise UpstreamUnavailableError(token.address, 3, "HTTP 503")
        return SAFE_RISK


def scanner(oracle: RiskOracle, activity: ScriptedActivity | None = None) -> TokenScanner:
    thresholds = ScreeningThresholds()
    rules = RuleSet.build(RULE_TYPES, RuleContext(thresholds=thresholds, official=GTA_THEME.official))
    scorer = Scorer.build(ScoringContext(scoring=ScoringSettings(), thresholds=thresholds))
    chains = frozenset({Chain.SOLANA, Chain.BASE})
    cpu = CpuPool(workers=1, light_batch_minimum=256)
    oracles = ScanOracles(
        risk=oracle, activity=activity or ScriptedActivity(), promotions=ScriptedPromotions()
    )
    return TokenScanner(oracles, Screener(rules), scorer, cpu, chains)


def of(token: TokenIdentity, spec: PairSpec | None = None) -> TokenMarket:
    return market(pair(spec or PairSpec(token=token)))


async def test_scan_screens_audits_and_ranks_each_token_for_the_right_reason() -> None:
    oracle = ScriptedOracle()
    markets = (of(SAFE), of(UNINDEXED), of(OUTAGE), of(THIN, PairSpec(token=THIN, liquidity=1_000)), of(EVM))

    result = await scanner(oracle).scan(markets, NOW)

    assert {s.token.market.token for s in result.ranked} == {SAFE, EVM}
    reasons = {t.market.token.symbol: {f.rule for f in t.rejections} for t in result.rejected}
    assert reasons == {
        "NEW": {RuleId.RISK_REPORT},
        "DOWN": {RuleId.RISK_REPORT},
        "THIN": {RuleId.MIN_LIQUIDITY},
    }
    assert "THIN" not in oracle.asked
    assert "BASED" not in oracle.asked
    evm = next(s for s in result.ranked if s.token.market.token == EVM)
    assert [(f.rule, f.severity) for f in evm.token.findings] == [(RuleId.RISK_REPORT, Severity.WARN)]


BUNDLED = identity("BUND", "GTA Bundled")


async def test_jupiter_signals_join_the_audit_and_can_reject_a_token() -> None:
    activity = ScriptedActivity(
        {
            SAFE.ref: HEALTHY_ACTIVITY,
            BUNDLED.ref: replace(HEALTHY_ACTIVITY, bundled_holding_pct=35.0),
        }
    )

    result = await scanner(ScriptedOracle(), activity).scan((of(SAFE), of(BUNDLED)), NOW)

    assert [s.token.activity for s in result.ranked] == [HEALTHY_ACTIVITY]
    assert [{f.rule for f in t.rejections} for t in result.rejected] == [{RuleId.BUNDLED_SUPPLY}]
