# MemeScanner

MemeScanner finds memecoins tied to a theme, screens them for market and token risks, and ranks the survivors. Its event study measures how token prices moved around past news. The project focuses on Solana and also supports historical data for other chains where providers supply it.

## Setup

Use Python 3.15 or newer and `uv`. Run these commands from the repository root.

```sh
uv sync
cp .env.example .env
uv run meme-scanner --help
```

| Variable | Purpose |
| --- | --- |
| `MEME_SCANNER_HOME` | Location for the SQLite archive, reports and trained models. Defaults to the repository's `data/` directory. |
| `MEME_SCANNER_BIRDEYE_API_KEY` | Optional candle source for older history and supported EVM chains. |
| `MEME_SCANNER_HELIUS_API_KEY` | Helius access for dataset and on-chain wallet research. |
| `MEME_SCANNER_TELEGRAM_BOT_TOKEN`, `MEME_SCANNER_TELEGRAM_CHAT_ID` | Bot credentials and chat for alerts and optional trade messages. |
| `MEME_SCANNER_WALLET_KEY` | Base58 Solana wallet private key read by commands that execute transactions with `--live`. |

## Scans and research

The default theme is `gta6`. The repository also bundles `events` for cross-token event studies. Pass a bundled name or the path to a custom JSON file with `--theme`. A theme defines discovery queries, include and exclude words, pinned contracts and past catalysts. Themes can also define official links, a release schedule and a scheduled trading basket.

```sh
uv run meme-scanner scan
uv run meme-scanner scan --no-study --top 25
uv run meme-scanner scan --theme events
uv run meme-scanner scan --offline
uv run meme-scanner events
uv run meme-scanner release
```

- `scan` discovers tokens through DEX Screener, GeckoTerminal and Jupiter, applies market and risk rules, scores the survivors and runs the event study by default. It writes Markdown and JSON reports under `reports/`.
- `scan --offline` replays stored responses. `scan --refresh` fetches fresh responses. `history ADDRESS` displays stored token snapshots.
- `events` lists upcoming events from Polymarket and Kalshi. `release` shows regional unlock times from the selected theme's configured schedule.
- `dataset build` collects training data and `dataset status` shows progress. `model train` runs a walk-forward evaluation and saves the trained model. `model show` displays the saved evaluation.
- `wallets trace`, `wallets top` and `wallets test` find and evaluate early buyers. `wallets profits` and `wallets profit-test` collect and assess outcomes for sampled wallets.

The SQLite archive retains scan responses, candle history and token snapshots. Alembic applies migrations when the archive opens. Search results can favour surviving tokens, and screening results depend on the data available from each provider.

## Telegram alerts

Set the bot token, send a message to the bot and run `uv run meme-scanner telegram chats` to find the chat ID. Set the chat ID and run `uv run meme-scanner telegram test` to check delivery.

`uv run meme-scanner watch` scans every five minutes and alerts on changes in screening results, tracked positions and release countdowns. Failed deliveries stay in the outbox for retry. Use `position open`, `position list` and `position close` to manage alert thresholds. The watcher only sends alerts.

## Trading

Transaction commands under `trade` run in paper mode by default. They sign and submit real Solana transactions only with `--live` and a valid `MEME_SCANNER_WALLET_KEY`. Paper swaps use Jupiter quotes and simulated settlement. Swap commands in live mode sign Jupiter transactions locally and submit them through Solana RPC. `trade status` reads the paper ledger, while `trade status --live` selects the live ledger without signing a transaction.

| Command under `trade` | Purpose |
| --- | --- |
| `buy` / `sell` | Buy a token with SOL or sell a held token. Identify tokens by mint address. |
| `fund` / `sweep` | Swap USDC into SOL or return SOL above the fee reserve to USDC. |
| `park` / `unpark` | Deposit USDC into Jupiter Lend or withdraw the held jlUSDC. |
| `basket` | Run the weighted basket on the selected theme's schedule. |
| `run` | Monitor positions and apply the configured exit rules. A positive `--momentum-usd` enables momentum entries. The optional `--launch-stream` requires momentum mode and adds pump.fun websocket data. |
| `status` | Display holdings and trade records for the selected mode. |

The paper and live modes share the launch watch list within a data directory. Use a separate `MEME_SCANNER_HOME` for a paper run alongside a live process.

## Development checks

```sh
make lint
make typecheck
make test
```

`make format` applies Ruff fixes. `make check` runs formatting, lint, type checking and tests. The repository's Claude Code setup is documented in [.claude/CLAUDE.md](.claude/CLAUDE.md).

## Licence

Proprietary. All rights reserved. No licence is granted; see [LICENSE](LICENSE).
