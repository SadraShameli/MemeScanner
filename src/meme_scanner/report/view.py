lazy from collections import Counter
lazy from collections.abc import Iterable, Sequence
lazy from dataclasses import dataclass
lazy from datetime import date, datetime, timedelta

lazy from babel.numbers import format_compact_currency, format_percent

lazy from meme_scanner.domain.activity import TokenActivity
lazy from meme_scanner.domain.market import TokenIdentity, TradeWindow
lazy from meme_scanner.domain.observation import TokenSnapshot
lazy from meme_scanner.domain.position import Position
lazy from meme_scanner.domain.release import ReleaseSchedule
lazy from meme_scanner.domain.trading import TradeFill, TradePlan, TradeSide
lazy from meme_scanner.domain.upcoming import EventWindow, UpcomingEvent
lazy from meme_scanner.domain.wallets import WalletScore
lazy from meme_scanner.eventstudy.reaction import ReactionMetric
lazy from meme_scanner.eventstudy.summary import GroupSummary, MetricSummary
lazy from meme_scanner.model.training import Evaluation
lazy from meme_scanner.pipeline.event_wallets import EventWalletScore, EventWalletTest
lazy from meme_scanner.pipeline.model import ModelVerdicts
lazy from meme_scanner.pipeline.profits import HistoryTest, ProfitTest
lazy from meme_scanner.pipeline.run import RunReport
lazy from meme_scanner.pipeline.trader import HoldingView
lazy from meme_scanner.pipeline.wallets import BacktestResult
lazy from meme_scanner.scoring.factor import PERCENT
lazy from meme_scanner.scoring.scorer import ScoredToken
lazy from meme_scanner.screening.screener import ScreenedToken

LOCAL_FORMAT = "%a %d %b %Y %H:%M %Z"
UTC_FORMAT = "%a %d %b %H:%M UTC"
MISSING = "n/a"
IMPORTANT_FEATURES = 12
EPOCH = date(1970, 1, 1)
NONE_FOUND = "none"
LIST_SEPARATOR = "; "
NOTABLE_REJECTIONS = 12
REPORT_LOCALE = "en_US"
CURRENCY = "USD"
MONEY_DECIMALS = 2
SIGNED_PERCENT = "+#,##0%;-#,##0%"


@dataclass(frozen=True, slots=True)
class Table:
    title: str
    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]


def money(value: float | None) -> str:
    if value is None:
        return MISSING
    return format_compact_currency(value, CURRENCY, locale=REPORT_LOCALE, fraction_digits=MONEY_DECIMALS)


def signed_pct(value: float | None) -> str:
    return MISSING if value is None else format_percent(value, format=SIGNED_PERCENT, locale=REPORT_LOCALE)


def signed_points(percent: float | None) -> str:
    return signed_pct(None if percent is None else percent / PERCENT)


def share_points(percent: float | None) -> str:
    return share(None if percent is None else percent / PERCENT)


def share(value: float | None) -> str:
    return MISSING if value is None else format_percent(value, locale=REPORT_LOCALE)


def countdown(delta: timedelta) -> str:
    if delta.total_seconds() <= 0:
        return "unlocked"
    hours = int(delta.total_seconds()) // 3600
    return f"{hours // 24}d {hours % 24}h"


def median_with_ci(summary: MetricSummary | None) -> str:
    if summary is None:
        return MISSING
    return f"{signed_pct(summary.median)} [{signed_pct(summary.ci_low)}, {signed_pct(summary.ci_high)}]"


def release_table(release: ReleaseSchedule, now: datetime) -> Table:
    return Table(
        title=f"{release.title} times ({release.release_date:%d %b %Y}, {release.local_time:%H:%M} local)",
        headers=("Region", "Local time", "UTC", "Countdown"),
        rows=tuple(
            (
                unlock.region.label,
                unlock.local_time.strftime(LOCAL_FORMAT),
                unlock.instant.strftime(UTC_FORMAT),
                countdown(unlock.remaining(now)),
            )
            for unlock in release.unlocks()
        ),
    )


def upcoming_table(events: Iterable[UpcomingEvent], now: datetime, window: EventWindow) -> Table:
    return Table(
        title="Upcoming events and what past events suggest doing now",
        headers=("Closes (UTC)", "In", "Source", "Volume", "Event", "Timing"),
        rows=tuple(
            (
                event.closes_at.strftime(UTC_FORMAT),
                countdown(event.remaining(now)),
                event.source.label,
                money(event.volume_usd),
                event.title,
                event.advice(now, window),
            )
            for event in events
        ),
    )


def _warnings(token: ScreenedToken) -> str:
    return LIST_SEPARATOR.join(f.message for f in token.warnings) or NONE_FOUND


def organic(activity: TokenActivity | None) -> str:
    if activity is None or activity.organic_score is None:
        return MISSING
    return f"{activity.organic_score:.0f}"


def candidates_table(ranked: Iterable[ScoredToken], top: int, verdicts: ModelVerdicts) -> Table:
    rows = []
    for position, scored in enumerate(list(ranked)[:top], start=1):
        market = scored.token.market
        risk = scored.token.risk
        rows.append(
            (
                str(position),
                f"{market.token.symbol} ({market.token.name})",
                f"{scored.score:.0f}",
                money(market.market_cap_usd),
                money(market.liquidity_usd),
                money(market.volume(TradeWindow.H24)),
                share(market.trade_count(TradeWindow.H6).buy_share),
                signed_points(market.price_change_pct(TradeWindow.H24)),
                MISSING if risk is None or risk.holder_count is None else f"{risk.holder_count:,}",
                MISSING if risk is None else share_points(risk.top_holders_pct),
                MISSING if risk is None else share(risk.insider_network_share),
                organic(scored.token.activity),
                share(verdicts.score(market.token.ref)),
                str(len(scored.token.warnings)),
            )
        )
    return Table(
        title="Survivors ranked by score (passed every reject rule)",
        headers=(
            "#",
            "Token",
            "Score",
            "MCap",
            "Liquidity",
            "Vol 24h",
            "Buy share 6h",
            "24h",
            "Holders",
            "Top10",
            "Insiders",
            "Organic",
            "Model",
            "Warns",
        ),
        rows=tuple(rows),
    )


def candidate_details(ranked: Iterable[ScoredToken], top: int) -> Table:
    return Table(
        title="Survivor details",
        headers=("Token", "Address", "Chart", "Warnings"),
        rows=tuple(
            (
                s.token.market.token.symbol,
                s.token.market.token.address,
                s.token.market.url,
                _warnings(s.token),
            )
            for s in list(ranked)[:top]
        ),
    )


def rejection_table(rejected: Iterable[ScreenedToken]) -> Table:
    counts = Counter(f.rule.value for token in rejected for f in token.rejections)
    return Table(
        title="Why tokens were rejected (a token can fail several rules)",
        headers=("Rule", "Tokens"),
        rows=tuple((rule, str(count)) for rule, count in counts.most_common()),
    )


def notable_rejections(rejected: Iterable[ScreenedToken], limit: int) -> Table:
    biggest = sorted(rejected, key=lambda t: t.market.liquidity_usd, reverse=True)[:limit]
    return Table(
        title="Largest rejected tokens (popular does not mean safe)",
        headers=("Token", "Liquidity", "Vol 24h", "Reasons"),
        rows=tuple(
            (
                f"{t.market.token.symbol} ({t.market.token.name})",
                money(t.market.liquidity_usd),
                money(t.market.volume(TradeWindow.H24)),
                LIST_SEPARATOR.join(f.message for f in t.rejections),
            )
            for t in biggest
        ),
    )


def study_table(title: str, summaries: Iterable[GroupSummary]) -> Table:
    return Table(
        title=title,
        headers=(
            "Event",
            "n",
            "Events",
            *(metric.label for metric in ReactionMetric),
            "Peak day",
            "Peaked by event",
            "Sold the news",
            "Verdict",
        ),
        rows=tuple(
            (
                s.title,
                str(s.sample_size),
                str(s.event_count),
                *(median_with_ci(s.metrics.get(metric)) for metric in ReactionMetric),
                MISSING if s.median_peak_offset_days is None else f"{s.median_peak_offset_days:+.0f}",
                share(s.share_peaked_by_event),
                share(s.share_sold_the_news),
                s.verdict.label,
            )
            for s in summaries
        ),
    )


def report_tables(report: RunReport, top: int) -> tuple[Table, ...]:
    theme = report.theme
    tables = [] if theme.release is None else [release_table(theme.release, report.generated_at)]
    tables += [
        candidates_table(report.scan.ranked, top, report.model),
        candidate_details(report.scan.ranked, top),
        rejection_table(report.scan.rejected),
        notable_rejections(report.scan.rejected, NOTABLE_REJECTIONS),
    ]
    if report.study is not None:
        tables.append(
            study_table(
                "Event study per catalyst (daily closes, median across tokens)", report.study.by_catalyst
            )
        )
        if report.study.by_kind:
            tables.append(
                study_table(
                    f"Event study pooled by catalyst type ({theme.title} tokens only)", report.study.by_kind
                )
            )
        if report.study.analogs_by_kind:
            tables.append(
                study_table(
                    "Comparable events pooled by catalyst type (each event's own coins)",
                    report.study.analogs_by_kind,
                )
            )
    return tuple(tables)


def evaluation_tables(evaluation: Evaluation) -> tuple[Table, ...]:
    first = EPOCH + timedelta(days=evaluation.first_day)
    last = EPOCH + timedelta(days=evaluation.last_day)
    summary = Table(
        title=f"Walk-forward test: chance a coin {evaluation.target.label}",
        headers=(
            "Coins",
            "Coin-days",
            "Period",
            "Tested coin-days",
            "AUC",
            "Daily rank correlation",
            "Positive days",
        ),
        rows=(
            (
                f"{evaluation.coins:,}",
                f"{evaluation.rows:,}",
                f"{first:%d %b %Y} to {last:%d %b %Y}",
                f"{evaluation.tested_rows:,}",
                f"{evaluation.auc:.3f}",
                f"{evaluation.rank_correlation:+.3f}",
                share(evaluation.positive_days),
            ),
        ),
    )
    baskets = Table(
        title="Weekly basket of the model's top picks, after trading costs",
        headers=(
            "Coins trading",
            "Weeks",
            "Top picks net",
            "Weeks won",
            "All coins net",
            "Top median",
            "Bottom median",
        ),
        rows=tuple(
            (
                f"{money(b.volume_floor)}+/day",
                str(b.weeks),
                signed_pct(b.mean_net),
                share(b.win_share),
                signed_pct(b.all_coins_net),
                signed_pct(b.top_median),
                signed_pct(b.bottom_median),
            )
            for b in evaluation.baskets
        ),
    )
    drivers = Table(
        title="What the model leans on most",
        headers=("Input", "Share of decisions"),
        rows=tuple((name, share(gain)) for name, gain in evaluation.importance[:IMPORTANT_FEATURES]),
    )
    return summary, baskets, drivers


def wallets_table(scores: Sequence[WalletScore], limit: int) -> Table:
    return Table(
        title="Wallets that bought early in winners more often than chance",
        headers=(
            "Wallet",
            "Coins",
            "Winners",
            "Hit rate",
            "Lift",
            "Chance of luck",
            "Entry slot",
            "SOL per buy",
        ),
        rows=tuple(
            (
                s.wallet,
                str(s.coins),
                str(s.winners),
                share(s.hit_rate),
                f"{s.lift:.1f}x",
                f"{s.chance_of_luck:.2g}",
                f"{s.median_entry_slot:.0f}",
                f"{s.median_sol:.2f}",
            )
            for s in scores[:limit]
        ),
    )


def backtest_table(result: BacktestResult) -> Table:
    cutoff = EPOCH + timedelta(days=result.cutoff_day)
    return Table(
        title=(
            f"Out-of-sample test: {result.picked_wallets} wallets picked from coins before "
            f"{cutoff:%d %b %Y}, judged on the {result.test_coins} coins after"
        ),
        headers=(
            "Coins",
            "Count",
            "5x winners",
            "Winner rate",
            "Chance of luck",
            "Week return",
            "Median peak",
        ),
        rows=tuple(
            (
                g.label,
                str(g.coins),
                str(g.winners),
                share(g.winner_rate),
                f"{g.chance_of_luck:.2g}",
                signed_pct(g.median_week_return),
                MISSING if g.median_peak is None else f"{g.median_peak:.1f}x",
            )
            for g in result.groups
        ),
    )


def profit_tables(result: ProfitTest, limit: int) -> tuple[Table, ...]:
    cutoff = EPOCH + timedelta(days=result.cutoff_day)
    persistence = Table(
        title=(
            f"Does profit persist? {result.wallets} wallets ranked on closed positions before "
            f"{cutoff:%d %b %Y}, judged after "
            f"(rank correlation {result.rank_correlation:+.2f}, p {result.correlation_p:.2g})"
        ),
        headers=(
            "Wallets",
            "Count",
            "Positions after",
            "Return after",
            "SOL profit after",
            "Positions won",
            "Wallets in profit",
        ),
        rows=tuple(
            (
                g.label,
                str(g.wallets),
                str(g.positions),
                signed_pct(g.roi),
                f"{g.profit_sol:+.1f}",
                share(g.win_share),
                share(g.profitable_wallets),
            )
            for g in result.groups
        ),
    )
    leaders = Table(
        title="Most realized profit on sampled closed positions",
        headers=("Wallet", "Positions", "Return", "SOL profit", "Positions won"),
        rows=tuple(
            (w.wallet, str(w.positions), signed_pct(w.roi), f"{w.profit_sol:+.1f}", share(w.win_share))
            for w in result.leaders[:limit]
        ),
    )
    return persistence, leaders


def history_table(result: HistoryTest) -> Table:
    return Table(
        title=(
            f"Each wallet's complete trading in its first {result.days} days after the cutoff "
            f"({result.start:%d %b} to {result.end:%d %b %Y}), every coin, unsold counted as zero"
        ),
        headers=(
            "Group",
            "Wallets",
            "Too busy",
            "Positions",
            "SOL in",
            "SOL out",
            "Return",
            "Wallets in profit",
            "Graduated coins",
        ),
        rows=tuple(
            (
                g.label,
                str(g.wallets),
                str(g.capped),
                str(g.positions),
                f"{g.spent:.1f}",
                f"{g.received:.1f}",
                signed_pct(g.roi),
                share(g.profitable_wallets),
                share(g.graduated_share),
            )
            for g in result.groups
        ),
    )


def event_leaders_table(scores: Sequence[EventWalletScore], limit: int) -> Table:
    return Table(
        title=(
            "Wallets that took profit around past theme events more often than chance "
            "(launch snipers left out; unsold tokens count as zero, paper value shown apart)"
        ),
        headers=(
            "Wallet",
            "Events",
            "Won",
            "SOL in",
            "Profit SOL",
            "Return",
            "Paper SOL",
            "Chance of luck",
            "Last event",
        ),
        rows=tuple(
            (
                s.wallet,
                str(s.events),
                str(s.won),
                f"{s.spent:.1f}",
                f"{s.profit:+.1f}",
                signed_pct(s.roi),
                f"{s.paper:+.1f}",
                f"{s.chance_of_luck:.2g}",
                s.last_event,
            )
            for s in scores[:limit]
        ),
    )


def event_test_table(result: EventWalletTest) -> Table:
    return Table(
        title=(
            f"Judged on {', '.join(result.later)} after picking on {', '.join(result.earlier) or 'nothing'}; "
            "profit taken (unsold counts as zero); paper values unsold tokens at the window's last trade"
        ),
        headers=(
            "Group",
            "Wallets",
            "Wallet events",
            "SOL in",
            "Profit SOL",
            "Return",
            "Paper SOL",
            "Events won",
        ),
        rows=tuple(
            (
                g.label,
                str(g.wallets),
                str(g.wallet_events),
                f"{g.spent:.1f}",
                f"{g.profit:+.1f}",
                signed_pct(g.roi),
                f"{g.paper:+.1f}",
                share(g.won_share),
            )
            for g in result.groups
        ),
    )


def trade_tables(
    views: Sequence[HoldingView], fills: Sequence[TradeFill], plan: TradePlan
) -> tuple[Table, ...]:
    spent = sum(f.sol for f in fills if f.side is TradeSide.BUY)
    back = sum(f.sol for f in fills if f.side is TradeSide.SELL)
    holdings = Table(
        title=f"Held. {plan.describe()}",
        headers=(
            "Coin",
            "Strategy",
            "Address",
            "SOL in",
            "Entry",
            "Now",
            "Gain",
            "Trail peak",
            "Took profit",
        ),
        rows=tuple(
            (
                v.holding.symbol,
                v.holding.strategy.label,
                v.holding.mint,
                f"{v.holding.sol_spent:.3f}",
                f"${v.holding.entry_price_usd:.6g}",
                MISSING if v.price is None else f"${v.price.usd:.6g}",
                MISSING if v.gain is None else signed_pct(v.gain),
                MISSING if v.holding.peak_price_usd is None else f"${v.holding.peak_price_usd:.6g}",
                "yes" if v.holding.took_profit else "no",
            )
            for v in views
        ),
    )
    history = Table(
        title=f"Trades: {spent:.3f} SOL in, {back:.3f} SOL back so far",
        headers=("When", "Side", "Coin", "SOL", "Why", "Transaction"),
        rows=tuple(
            (
                f"{f.at:%d %b %H:%M}",
                f.side.value,
                f.symbol,
                f"{f.sol:.3f}",
                MISSING if f.reason is None else f.reason.label,
                f.signature or "paper",
            )
            for f in fills
        ),
    )
    return (holdings, history)


def model_line(verdicts: ModelVerdicts) -> str:
    evaluation = verdicts.evaluation
    if verdicts.target is None or evaluation is None:
        return (
            "Model column empty: no model trained yet "
            "(meme-scanner dataset build, then meme-scanner model train)"
        )
    return (
        f"Model column: chance the coin {verdicts.target.label}, from a model tested walk-forward on "
        f"{evaluation.tested_rows:,} coin-days (rank correlation {evaluation.rank_correlation:+.2f}). "
        "It is best at spotting coins about to collapse; even its top picks lost money after costs, "
        "so use a low score as a reason to avoid, not a high one as a reason to buy"
    )


def summary_lines(report: RunReport) -> tuple[str, ...]:
    found = report.discovery
    lines = [
        f"Theme {report.theme.title}, generated {report.generated_at.strftime(UTC_FORMAT)}",
        (
            f"Search hits {found.search_hits}, themed tokens {len(found.markets)} "
            f"({len(report.scan.ranked) + len(report.scan.rejected)} on scanned chains, the rest study only; "
            f"{found.pinned_found} pinned, {found.remembered_found} recalled from earlier runs, "
            f"{found.finder_found} found only by GeckoTerminal, Jupiter or DEX Screener feeds), "
            f"off-theme ignored {found.off_theme_tokens}"
        ),
        (
            "Offline replay of stored responses, nothing recorded"
            if report.offline
            else f"Stored as run {report.run_id} in the local archive"
        ),
        f"Scanned survivors {len(report.scan.ranked)}, rejected {len(report.scan.rejected)}",
        *(
            [f"{found.failed_requests} discovery requests failed and were skipped (see the log)"]
            if found.failed_requests
            else []
        ),
    ]
    lines.append(model_line(report.model))
    if report.study_failure is not None:
        lines.append(f"Event study unavailable this run ({report.study_failure})")
    study = report.study
    if study is not None:
        lines.append(
            f"Event study: {study.subjects_studied} price histories, {len(study.reactions)} reactions, "
            f"{study.subjects_failed} histories unavailable, {study.subjects_truncated} cut off by the "
            "free API's history limit"
        )
        lines.append(
            "Study universe: tokens listed today plus every token recalled from earlier runs; coins that "
            "died before the archive began are missing, so results lean toward survivors"
        )
    return tuple(lines)


def timeline_table(token: TokenIdentity, snapshots: Iterable[TokenSnapshot]) -> Table:
    return Table(
        title=f"{token.symbol} ({token.name}) on {token.chain.value}: every stored scan",
        headers=(
            "Captured",
            "MCap",
            "Liquidity",
            "Vol 24h",
            "24h",
            "Holders",
            "Top10",
            "Insiders",
            "Score",
            "Findings",
        ),
        rows=tuple(
            (
                s.captured_at.strftime(UTC_FORMAT),
                money(s.market_cap_usd),
                money(s.liquidity_usd),
                money(s.volume_24h_usd),
                signed_points(s.change_24h_pct),
                MISSING if s.holders is None else f"{s.holders:,}",
                share_points(s.top10_pct),
                share(s.insider_share),
                "rejected" if s.rejected else (MISSING if s.score is None else f"{s.score:.0f}"),
                LIST_SEPARATOR.join(s.findings) or NONE_FOUND,
            )
            for s in snapshots
        ),
    )


def positions_table(positions: Iterable[Position]) -> Table:
    return Table(
        title="Open positions",
        headers=("Chain", "Address", "Entry", "Take profit", "Stop"),
        rows=tuple(
            (
                p.token.chain.value,
                p.token.address,
                f"{p.entry_price_usd:g}",
                f"{p.take_profit_price:g} ({p.take_profit_multiple:g}x)",
                f"{p.stop_price:g} ({p.stop_multiple:g}x)",
            )
            for p in positions
        ),
    )
