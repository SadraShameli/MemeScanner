# MemeScanner: how Claude works in this repository

This bot trades real money from the wallet in `.env`. The owner's only goal is profit from meme coins: drop a
plan the moment new evidence beats it, research and test without waiting to be told, never buy or sell without
the owner's yes (since 18 Nov 2026, lesson 25), and never call work done while part of it was skipped.

## Skills at each step

| Step | Skills | What it must produce |
| --- | --- | --- |
| Research, backtests, any claim about what makes money | `backtesting-frameworks`, `scientific-critical-thinking` | Full unbiased feeds, a time grid, real costs, both halves of the data, a small-sample warning |
| Choosing or changing coins | `strategy-red-team`, `scientific-critical-thinking` | Coin selection tested on its own, not only entry timing |
| Before any live change (a buy, a sell rule, a restart, a new process, a database edit) | `pre-mortem`, `strategy-red-team`, a fresh-data test with `backtesting-frameworks`, and `ecc:santa-method` with a single reviewer, never two (a cheaper one for a small change; the owner's rule since 17 Nov) | `data/gate.md` with the sections Change, Next minute, Pre-mortem, Red team, Fresh-data test, Santa method, Lessons |
| Deploying | | The first minutes of live behaviour watched and compared with the Next minute section |
| After any decision, trade, rule or process change | | `data/plan.md` updated in the same turn |
| Emergency exit | | Ask the owner first (since 18 Nov, until they allow exits without asking); the gate still lets `trade sell`, `trade sweep` and `trade unpark` with `--live` through |

The skills live in `.claude/skills/`, pinned in `skills-lock.json`; `ecc:santa-method` comes from the
`ecc` plugin named in `.claude/settings.json`.

## Hooks

`.claude/settings.json` wires three hooks, each answered by `meme-scanner-guard <hook>`:

- `checklist` (every prompt): adds the trading checklist to the conversation.
- `gate` (every Bash call): refuses live buys, funding, the basket, the live trader, killing a
  `meme-scanner` process and writes to the live database until `data/gate.md` is under an hour old
  and has every section. Live sells and sweeps always pass and mark the plan as stale.
- `plan` (end of every turn): blocks while `data/plan.md` is older than the latest live trade, a live
  command, or a change to the package source, and while its Last updated time is ahead of the clock or
  not a real date. It does nothing on a machine without a live database (`data/live/meme-scanner.db`).

## Standing rules

- Identify coins by mint address, never by symbol, in alerts, checks and reasoning.
- Heavy data pulls run on the PC, never on the machine trading live, and paced (one request per 1.2 s or
  slower): both machines share one public address, so a fast pull still eats the live bot's Jupiter limit.
  Watch the dip adder's `cycle failed` lines while a pull runs.
- Report losses plainly in dollars and own the share caused by mistakes.
- Take every time from `date -u`; write UTC first and Amsterdam time in brackets.
- `data/` is machine state (the databases, the plan, the gate). Never commit it; copy it when moving
  live trading to another machine, and stop every live process on the old machine first.
- Live processes run in their own session (`setsid`), never as children of the Claude session, and a
  watchdog outside the session messages the owner on Telegram when any of them stops.
- Live runner scripts and their state files live in the repo, never in /tmp: macOS deletes /tmp files
  untouched for 4 days, and a reboot empties it.

## Lessons from the GTA VI run (13 to 15 Nov 2026)

1. Converted the whole stablecoin budget to SOL at 19:00 and waited 11 hours for dips; SOL fell about 5%, so the
   coins got about 5% less than the budget. Cost about 5% of the budget.
   **Rule:** keep the stablecoin until the moment of buying and swap straight into the coin; never park
   money in a volatile asset while waiting.
2. The dip-wait rule bought nothing all night while GATO (+38%) and GTA6 (+12%) rose; the 06:00 fallback
   paid about 14% more than buying at 19:00.
   **Rule:** when waiting for dips, buy part immediately (or use a fallback that triggers on a run-up),
   and tell the owner the cost of waiting while it accrues.
3. Momentum buy of a fresh "GTA6" launch after it had already pumped: 0.493 SOL in, 0.062 SOL out
   (about -$34). Unbiased tests on 7,765 launches showed no launch-trading edge. On 15 Nov a pre-registered
   test of 5,091 buyable launches with their minute-5 internals lost 6.2% per buy (GTA-themed ones 11%),
   and none of 3,888 filters was positive even in the half it was picked on.
   **Rule:** do not buy fresh launches; any launch rule needs an unbiased sample first, and a new idea
   rather than more filters on the same internals.
4. Survivorship bias twice: the first launch study used search results (survivors), and a check of
   "this week's GTA launches" from the same search showed 48% hitting 2x against about 11% in the
   unbiased sample.
   **Rule:** samples come from a full launch feed or a random listing, never from a search or a top list.
5. Jupiter 1-minute candles skip minutes with no trades; a simulation indexed by bars kept only 779 of
   about 12,000 holdings until the data was put on a time grid.
   **Rule:** reindex candles to a full time grid before any minute-based simulation.
6. Shipped a basket overdue check that crashed with no dip rules (`max()` on one item) and a script that
   put strings in a float array; both caught only by running.
   **Rule:** run a small smoke test before a long job, test the empty case, and test every fix on the
   exact case that failed (a news dedupe fix missed headlines seen before it and repeated a story).
7. A paper trader flooded Telegram every 20 seconds over one dead coin; a full sell left a phantom
   remainder; a monitor pipeline through `tr` buffered and stayed silent.
   **Rule:** report a failure once; close a holding on a full sell; every pipe stage in a monitor must
   line-buffer.
8. Deployed "buy themed launches at 1x" (519b21b) without an upper bound: within a minute it tried to buy
   GTAFY at 12x and bought VICECITY after a 4x run. Fixed with a 1.5x ceiling (f5889ce). Writing lessons
   down had not stopped it.
   **Rule:** every entry rule needs both a floor and a ceiling; before going live, list which current
   coins would trigger it right now.
9. Paused live launch buying over a "duplicate" VICECITY buy that was a different coin with the same name.
   **Rule:** identify coins by mint address, never by symbol.
10. Turned launch buying on before measuring it on the week's unbiased feed; a replay of the exact rule on
    328 launches then showed -16% per buy, so it ran 20 minutes and bought 5 coins (about 1% of the budget) before stopping.
    **Rule:** replay a rule on fresh unbiased data before it goes live, and show the expected money per
    trade; the goal is money, not a feature.
11. The first replay valued coins that stopped trading at zero, making every rule look like -80% to -90%;
    pump.fun coins sit on a bonding curve and can still be sold at the last price.
    **Rule:** value an illiquid position at what it can actually be sold for, and sanity-check numbers
    that look extreme before reporting them.
12. A research script pulled Jupiter charts from the live Mac while the dip adder used the same service;
    the adder's price checks failed twice until the script finished. Moving pulls to the PC was only half the
    fix: on 15 Nov it turned out the PC and the live Mac share one public address, so Jupiter counts both
    against the same limit.
    **Rule:** heavy data pulls run on the PC, never from the machine running live trading, paced at one
    request per 1.2 s or slower, with the dip adder's errors watched while they run.
13. Picked the basket on liquidity and trading cost only, and added DacityCoin right after a +488% week.
    Since the pick every liquid GTA coin that rose 100%+ the week before fell (-8% to -50%), while those
    that fell the week before lost at most 4% and four rose (+16% to +179%). Timing (dips) was tested;
    which coin to own was not. A later 100-day test showed that picking by last week's move has no
    reliable edge (the result flips between halves), while the tested dip rule worked on every liquid GTA
    coin, not only the basket.
    **Rule:** coin selection is its own test; judge any coin decision against every liquid GTA coin, and
    let rules that were tested on all of them (the dip adder) watch all of them.
14. Wrote Amsterdam clock times labelled as UTC in `data/plan.md`; a wrong time in the plan misleads every
    deadline check that reads it. It happened again on 15 Nov: "09:20 UTC" written at 09:15 for the time the
    launch test's rules were fixed (really 09:12).
    **Rule:** run `date -u` before writing any time; UTC first, Amsterdam in brackets. The plan hook now
    refuses a Last updated time ahead of the clock; other times in the plan still depend on `date -u`.
15. Reported "hold" on our coins (14 Nov 15:40) without looking at any other coin, an hour after lesson 13
    was written, while the dip adder watched only our 5. The hooks guard commands and bookkeeping; nothing
    checked the judgment in a report.
    **Rule:** a lesson that depends on remembering to look must become code, data or a hook: put it in the
    bot's own rules or in the per-prompt checklist, never only in prose.
16. The T3 server restart (14 Nov, about 18:52 UTC) killed every bot process, because they had been started
    from the Claude session and shared its process group. The in-session monitor died with them, and the bot
    was down 20 minutes until the owner asked "u running?".
    **Rule:** start live processes in their own session so a tool restart cannot kill them, and keep a
    watchdog outside the session that alerts the owner when any process stops.
17. The live runners (trader supervisor, price and news watchers, dip adder, watchdog) and the dip adder's
    budget state were written to /tmp. macOS's `com.apple.tmp_cleaner` deletes /tmp files whose access,
    change and status times are all 4+ days old, every midnight Amsterdam time, so the scripts from 14 Nov
    would have gone on 18 Nov at 23:00 UTC, 12 hours before the basket sale. Running processes survive a
    deleted script, but a crashed watcher could not have restarted, and a lost state file would have reset
    the dip adder's spent budget to zero on its next start. Found on 15 Nov at no cost, and the files were
    touched to buy time.
    **Rule:** live runners and their state belong in the repo (the package and `data/`), never in /tmp;
    until they move, touch them at least every 3 days and check the cleaner's next run.
18. On 15 Nov at 18:57 UTC an SSH host-key warning for the PC was read as a possible man-in-the-middle, and the
    PC sat unused for about 29 hours while research ran lightly on the live Mac. The key had never changed: the
    PC dual-boots, and `~/.ssh/config` keeps one host-key alias per system on the
    same address, so after a reboot into the other system the Ubuntu alias saw the other system's key. No money
    lost; the owner had to point it out ("there is no new ssh key").
    **Rule:** on a host-key warning for the PC, first try the other alias with strict checking
    (`ssh -o BatchMode=yes -o StrictHostKeyChecking=yes <alias> 'uname -sr'`); only if no alias matches its stored
    key, stop and ask the owner. Never edit `known_hosts` or switch the check off.
19. Until 17 Nov every swap used one 3% slippage cap, and the trade book stored the quoted amount as the fill, so
    nobody knew what trades really cost when the owner asked. Checked on chain: network fees were under half a cent
    a swap and most fills within 0.5% of the quote, but the Dacity `nxPqZ4` basket buy landed 1.8% below its quote
    (about $5), which the loose cap allowed. The same review found that a missing price plus one failed sale at the
    final exit would have written a coin off at zero while its tokens stayed in the wallet. PR #56 fixed that only
    inside the 10-minute patient window; PR #60 closed the rest (lesson 21).
    **Rule:** answer cost questions from on-chain fills, not quotes; give each kind of swap its own slippage cap
    (25 bps for SOL and USDC and for the patient final exit, the wide cap only for emergency sells); record what
    arrived; and never let a retry or write-off rule close a holding while its tokens are still in the wallet.
20. On 17 Nov a script took the first account's balance change in each transaction as our wallet's and flagged
    pump.fun `DistributeFeeToHolders` calls, signed and paid by another account, as our wallet paying fees every 15
    minutes: a false alarm about a leaked key. No cost; caught before any action.
    **Rule:** attribute a transaction to the wallet only after checking it signs or pays; read balances at the
    wallet's own account index, never at index 0.
21. Lesson 19 called the write-off of coins still in the wallet fixed by PR #56, but that fix covered only the patient
    slices of the final exit. After the 10-minute window a failed sale still wrote a coin off at zero (at once without a
    price, after 45 failures otherwise) without asking the wallet, and the RPC read of a token balance returned 0 on an
    error reply. The single reviewer of the next change (moving the sale to Wed 18 Nov 05:00 UTC) found it on 17 Nov,
    15 hours before the sale; fixed red-first in PR #60 at no cost.
    **Rule:** before calling a failure fixed, find every path to it (every caller of the write-off, every reader of the
    balance), and test the error reply of each external read: an unknown value must never read as zero.
22. Two gates on 17 Nov (12:47 and 13:43 UTC) said the trader sells a drained coin by itself; no such sale exists: the
    price watcher only alerts, and Claude sells by hand. The reviewer caught it before it mattered.
    **Rule:** describe the bot's protections in a gate from the code (its exit reasons and callers), never from memory.
23. On 17 Nov ruff ran piped through `tail`, which dropped its failing exit status, and a commit was made with a lint
    error; it was amended before the push, at no cost.
    **Rule:** run each checker on its own and read its exit status before committing; never judge a check through a pipe.
24. On 17 Nov at 13:15 UTC the owner asked when to sell the GTA basket. Claude offered selling at Wed 05:00 UTC (6 hours
    before the first unlock, its pick), half then and half Thursday, or Thursday, but not selling right away, although its
    own two-event profile had 12 hours before as the best median exit (-1% against -6% at 6 hours). The basket sold at 05:00 for about 7% to 9% less than its value while the owner was asking. The larger
    hourly study found no average difference between those exit times, so on the evidence it was close to a coin flip,
    but leaving "sell now" out took that choice away from the owner.
    **Rule:** whenever recommending a time to sell, list selling now with its expected result beside the other options;
    the per-prompt checklist carries this as item 10.
25. On 18 Nov between 06:15 and 06:31 UTC Claude parked the idle USDC in Jupiter Lend (a small test in and out, then
    the full idle balance) under the overnight orders to act without asking, although its own plan said lending needed the owner's yes
    because it was a new protocol. The owner woke to PARK and UNPARK messages for trades they had not approved and said:
    "i asked for making money with meme coins. before u buy and sell ask me". Cost: a cent or so in fees and the owner's
    trust; nothing was lost.
    **Rule:** never buy or sell without the owner's yes, `trade fund`, `trade park` and `trade unpark` included; bring
    each trade with the coin's mint, the amount, the expected result and selling now, then wait. The per-prompt
    checklist carries this as item 9.

## Checklist before any live trading change

Run it, then say in the reply that it was run:

- Which coins, holdings and money does the change touch, and which would it buy or sell in the next
  minute? List them from live data before deploying.
- Does every entry have a floor and a ceiling, every amount a cap, and every loop a stop?
- Which lessons above does the change touch, and how does it respect them?
- After deploying, watch the first minutes of live behaviour and compare them with the first point.

Add each new mistake here as the next numbered lesson, with its cost and the rule it taught.
