lazy import asyncio
lazy import logging
lazy from dataclasses import dataclass
lazy from datetime import datetime
lazy from http import HTTPStatus

lazy from meme_scanner.domain.chain import Chain
lazy from meme_scanner.domain.market import TokenMarket
lazy from meme_scanner.domain.observation import TokenObservation
lazy from meme_scanner.domain.risk import RiskCheck, TokenRisk
lazy from meme_scanner.parallel import CpuPool, Workload
lazy from meme_scanner.scoring.factor import ScoringTask
lazy from meme_scanner.scoring.scorer import ScoredToken, Scorer
lazy from meme_scanner.screening.rule import RuleStage
lazy from meme_scanner.screening.screener import ScreenedToken, Screener
lazy from meme_scanner.sources.http import HttpGatewayError, UpstreamStatusError
lazy from meme_scanner.sources.ports import ActivityOracle, PromotionOracle, RiskOracle

logger = logging.getLogger(__name__)

NOT_INDEXED_STATUSES = frozenset({HTTPStatus.BAD_REQUEST, HTTPStatus.NOT_FOUND})


@dataclass(frozen=True, slots=True)
class ScanResult:
    ranked: tuple[ScoredToken, ...]
    rejected: tuple[ScreenedToken, ...]

    def observations(self) -> tuple[TokenObservation, ...]:
        scored = tuple(s.token.observe(s.score) for s in self.ranked)
        return scored + tuple(t.observe(None) for t in self.rejected)


@dataclass(frozen=True, slots=True)
class ScanOracles:
    risk: RiskOracle
    activity: ActivityOracle
    promotions: PromotionOracle


class TokenScanner:
    def __init__(
        self,
        oracles: ScanOracles,
        screener: Screener,
        scorer: Scorer,
        cpu: CpuPool,
        chains: frozenset[Chain],
    ) -> None:
        self._scorer = scorer
        self._oracles = oracles
        self._screener = screener
        self._cpu = cpu
        self._chains = chains

    async def scan(self, markets: tuple[TokenMarket, ...], now: datetime) -> ScanResult:
        screened = [
            self._screener.screen(ScreenedToken.unscreened(m), RuleStage.MARKET, now)
            for m in markets
            if m.token.chain in self._chains
        ]
        survivors = [t for t in screened if not t.rejected]
        tokens = [t.market.token for t in survivors]
        risks, activity, promotions = await asyncio.gather(
            asyncio.gather(*(self._assess(t.market) for t in survivors)),
            self._oracles.activity.lookup(tokens),
            self._oracles.promotions.lookup(tokens),
        )
        audited = [
            self._screener.screen(
                token.with_risk(*lookup)
                .with_activity(activity.get(token.market.token.ref))
                .with_promotion(promotions.get(token.market.token.ref)),
                RuleStage.RISK,
                now,
            )
            for token, lookup in zip(survivors, risks, strict=True)
        ]
        passed = [t for t in audited if not t.rejected]
        scored = await self._cpu.map_async(
            self._scorer.score, [ScoringTask(token=t, now=now) for t in passed], Workload.LIGHT
        )
        rejected = [t for t in screened if t.rejected] + [t for t in audited if t.rejected]
        return ScanResult(
            ranked=tuple(sorted(scored, key=lambda s: s.score, reverse=True)),
            rejected=tuple(rejected),
        )

    async def _assess(self, market: TokenMarket) -> tuple[TokenRisk | None, RiskCheck]:
        token = market.token
        if not token.chain.has_rug_report:
            return None, RiskCheck.NOT_SUPPORTED
        try:
            return await self._oracles.risk.assess(token), RiskCheck.FOUND
        except UpstreamStatusError as error:
            if error.status in NOT_INDEXED_STATUSES:
                return None, RiskCheck.NOT_INDEXED
            logger.warning("risk report unavailable for %s (%s): %s", token.symbol, token.address, error)
            return None, RiskCheck.UNAVAILABLE
        except HttpGatewayError as error:
            logger.warning("risk report unavailable for %s (%s): %s", token.symbol, token.address, error)
            return None, RiskCheck.UNAVAILABLE
