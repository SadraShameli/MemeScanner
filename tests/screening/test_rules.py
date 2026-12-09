lazy from dataclasses import replace
lazy from datetime import timedelta

lazy import pytest

lazy from meme_scanner.domain.activity import TokenActivity
lazy from meme_scanner.domain.market import TokenMarket
lazy from meme_scanner.domain.promotion import PaidPromotion, PromotionKind, TokenPromotion
lazy from meme_scanner.domain.risk import ReportedRisk, RiskCheck, RiskLevel, TokenRisk
lazy from meme_scanner.screening.registry import RuleSet
lazy from meme_scanner.screening.rule import RuleContext, RuleId, RuleStage, Severity
lazy from meme_scanner.screening.rules import RULE_TYPES
lazy from meme_scanner.screening.screener import ScreenedToken, Screener
lazy from meme_scanner.settings import ScreeningThresholds
lazy from tests.builders import GTA_THEME, HEALTHY_ACTIVITY, NOW, PairSpec, identity, market, pair, risk

THRESHOLDS = ScreeningThresholds()
CONTEXT = RuleContext(thresholds=THRESHOLDS, official=GTA_THEME.official)
SCREENER = Screener(RuleSet.build(RULE_TYPES, CONTEXT))


def screen(subject_market: TokenMarket, subject_risk: TokenRisk | None) -> ScreenedToken:
    token = SCREENER.screen(ScreenedToken.unscreened(subject_market), RuleStage.MARKET, NOW)
    check = RiskCheck.NOT_INDEXED if subject_risk is None else RiskCheck.FOUND
    return SCREENER.screen(token.with_risk(subject_risk, check), RuleStage.RISK, NOW)


def findings_by_rule(token: ScreenedToken) -> dict[RuleId, Severity]:
    return {f.rule: f.severity for f in token.findings}


def test_every_rule_id_has_exactly_one_registered_rule() -> None:
    assert sorted(rule_type(CONTEXT).rule_id for rule_type in RULE_TYPES) == sorted(RuleId)


def test_a_healthy_token_passes_without_findings() -> None:
    assert screen(market(), risk()).findings == ()


CASES: list[tuple[TokenMarket, TokenRisk | None, RuleId, Severity | None]] = [
    (
        market(pair(PairSpec(liquidity=5_000, market_cap=400_000))),
        risk(),
        RuleId.MIN_LIQUIDITY,
        Severity.REJECT,
    ),
    (market(pair(PairSpec(market_cap=12_000_000_000))), risk(), RuleId.PLAUSIBLE_VALUATION, Severity.REJECT),
    (
        market(pair(PairSpec(liquidity=90_000, market_cap=95_000))),
        risk(),
        RuleId.PLAUSIBLE_VALUATION,
        Severity.REJECT,
    ),
    (market(pair(PairSpec(volume_24h=900))), risk(), RuleId.MIN_VOLUME, Severity.REJECT),
    (market(pair(PairSpec(age=timedelta(hours=2)))), risk(), RuleId.MIN_AGE, Severity.WARN),
    (
        market(pair(PairSpec(links=("https://x.com/RockstarGames",)))),
        risk(),
        RuleId.OFFICIAL_IMPERSONATION,
        Severity.WARN,
    ),
    (market(), None, RuleId.RISK_REPORT, Severity.REJECT),
    (market(), risk(rugged=True), RuleId.RUGGED, Severity.REJECT),
    (market(), risk(mint_authority_active=True), RuleId.MINT_AUTHORITY, Severity.REJECT),
    (market(), risk(freeze_authority_active=True), RuleId.FREEZE_AUTHORITY, Severity.REJECT),
    (market(), risk(insider_network_share=0.4), RuleId.INSIDER_NETWORK, Severity.WARN),
    (market(), risk(top_holders_pct=48.0), RuleId.TOP_HOLDERS, Severity.REJECT),
    (market(), risk(top_holders_pct=25.0), RuleId.TOP_HOLDERS, Severity.WARN),
    (market(), risk(holder_count=120), RuleId.HOLDER_COUNT, Severity.WARN),
    (market(), risk(holder_count=None), RuleId.HOLDER_COUNT, Severity.WARN),
    (market(), risk(top_holders_pct=None), RuleId.TOP_HOLDERS, Severity.WARN),
    (market(pair(PairSpec(market_cap=None, fdv=2_000_000.0))), risk(), RuleId.PLAUSIBLE_VALUATION, None),
    (market(), risk(metadata_mutable=True), RuleId.MUTABLE_METADATA, Severity.WARN),
    (
        market(pair(PairSpec(change_24h_pct=80.0, volume_6h_share=0.6))),
        risk(),
        RuleId.RECENT_PUMP,
        Severity.WARN,
    ),
    (market(pair(PairSpec(change_24h_pct=80.0, volume_6h_share=0.2))), risk(), RuleId.RECENT_PUMP, None),
    (market(pair(PairSpec(change_24h_pct=20.0, volume_6h_share=0.9))), risk(), RuleId.RECENT_PUMP, None),
    (
        market(pair(PairSpec(change_24h_pct=150.0, volume_6h_share=0.1))),
        risk(),
        RuleId.RECENT_PUMP,
        Severity.WARN,
    ),
]


@pytest.mark.parametrize(("subject_market", "subject_risk", "rule", "severity"), CASES)
def test_each_rule_flags_its_failure(
    subject_market: TokenMarket, subject_risk: TokenRisk | None, rule: RuleId, severity: Severity | None
) -> None:
    assert findings_by_rule(screen(subject_market, subject_risk)).get(rule) is severity


@pytest.mark.parametrize(
    ("level", "rule", "severity"),
    [
        (RiskLevel.DANGER, RuleId.DANGER_RISKS, Severity.REJECT),
        (RiskLevel.WARN, RuleId.WARN_RISKS, Severity.WARN),
    ],
)
def test_reported_rugcheck_risks_map_to_severity(level: RiskLevel, rule: RuleId, severity: Severity) -> None:
    flagged = risk(reported=(ReportedRisk(name="Creator history of rugged tokens", level=level),))
    assert findings_by_rule(screen(market(), flagged)).get(rule) is severity


def test_market_rejections_short_circuit_nothing_but_are_kept() -> None:
    token = screen(
        market(pair(PairSpec(token=identity("JUNK", "GTA junk"), liquidity=10, market_cap=None))), risk()
    )
    assert token.rejected
    assert {RuleId.MIN_LIQUIDITY, RuleId.PLAUSIBLE_VALUATION} <= set(findings_by_rule(token))


@pytest.mark.parametrize(
    ("check", "severity", "phrase"),
    [
        (RiskCheck.NOT_INDEXED, Severity.REJECT, "no report"),
        (RiskCheck.UNAVAILABLE, Severity.REJECT, "could not be reached"),
        (RiskCheck.NOT_SUPPORTED, Severity.WARN, "no automated contract audit"),
    ],
)
def test_missing_risk_reports_say_why(check: RiskCheck, severity: Severity, phrase: str) -> None:
    token = SCREENER.screen(ScreenedToken.unscreened(market()).with_risk(None, check), RuleStage.RISK, NOW)
    (finding,) = token.findings
    assert finding.rule is RuleId.RISK_REPORT
    assert finding.severity is severity
    assert phrase in finding.message


def test_every_rule_has_a_failure_case() -> None:
    covered = (
        {rule for _, _, rule, _ in CASES}
        | {rule for _, rule, _ in ACTIVITY_CASES}
        | {RuleId.RISK_REPORT, RuleId.DANGER_RISKS, RuleId.WARN_RISKS, RuleId.PAID_ATTENTION}
    )
    assert covered == set(RuleId)


def screen_activity(activity: TokenActivity) -> ScreenedToken:
    token = SCREENER.screen(ScreenedToken.unscreened(market()), RuleStage.MARKET, NOW)
    audited = token.with_risk(risk(), RiskCheck.FOUND).with_activity(activity)
    return SCREENER.screen(audited, RuleStage.RISK, NOW)


ACTIVITY_CASES: list[tuple[TokenActivity, RuleId, Severity]] = [
    (replace(HEALTHY_ACTIVITY, dev_launches=8_483), RuleId.SERIAL_DEPLOYER, Severity.WARN),
    (replace(HEALTHY_ACTIVITY, bot_holders_pct=12.0), RuleId.BOT_HOLDERS, Severity.WARN),
    (replace(HEALTHY_ACTIVITY, bundled_holding_pct=6.0), RuleId.BUNDLED_SUPPLY, Severity.WARN),
    (replace(HEALTHY_ACTIVITY, bundled_holding_pct=25.0), RuleId.BUNDLED_SUPPLY, Severity.REJECT),
    (replace(HEALTHY_ACTIVITY, dev_holding_pct=15.0), RuleId.DEV_HOLDING, Severity.WARN),
    (replace(HEALTHY_ACTIVITY, organic_score=8.0), RuleId.ORGANIC_ACTIVITY, Severity.WARN),
]


@pytest.mark.parametrize(("activity", "rule", "severity"), ACTIVITY_CASES)
def test_each_jupiter_signal_flags_only_its_own_rule(
    activity: TokenActivity, rule: RuleId, severity: Severity
) -> None:
    assert findings_by_rule(screen_activity(activity)) == {rule: severity}


def test_healthy_or_missing_jupiter_signals_add_no_findings() -> None:
    assert screen_activity(HEALTHY_ACTIVITY).findings == ()
    unknown = TokenActivity(
        organic_score=None,
        bot_holders_pct=None,
        bundled_holding_pct=None,
        dev_holding_pct=None,
        dev_launches=None,
        launchpad=None,
    )
    assert screen_activity(unknown).findings == ()


def screen_promotion(promotion: TokenPromotion | None) -> ScreenedToken:
    token = SCREENER.screen(ScreenedToken.unscreened(market()), RuleStage.MARKET, NOW)
    audited = (
        token.with_risk(risk(), RiskCheck.FOUND).with_activity(HEALTHY_ACTIVITY).with_promotion(promotion)
    )
    return SCREENER.screen(audited, RuleStage.RISK, NOW)


def paid(kind: PromotionKind, ago: timedelta) -> TokenPromotion:
    return TokenPromotion(payments=(PaidPromotion(kind=kind, paid_at=NOW - ago),))


@pytest.mark.parametrize(
    ("promotion", "severity"),
    [
        (paid(PromotionKind.BOOST, timedelta(days=1)), Severity.WARN),
        (paid(PromotionKind.AD, timedelta(hours=5)), Severity.WARN),
        (paid(PromotionKind.BOOST, timedelta(days=5)), None),
        (paid(PromotionKind.TAKEOVER, timedelta(hours=1)), None),
        (paid(PromotionKind.PROFILE, timedelta(hours=1)), None),
        (None, None),
    ],
)
def test_attention_bought_in_the_last_days_is_flagged(
    promotion: TokenPromotion | None, severity: Severity | None
) -> None:
    assert findings_by_rule(screen_promotion(promotion)).get(RuleId.PAID_ATTENTION) is severity
