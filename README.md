# Stock – intraday trading toolkit (Angel One SmartAPI)

Automated, news-aware intraday trading. **Paper mode only for now** (no real orders).

## Roadmap

| Step | What | Status |
|---|---|---|
| 1 | Project setup, SmartAPI login (TOTP), instrument list + JSON cache, news interface | ✅ this version |
| 2 | Candles for 10 timeframes (5m → 1 month), JSON cache | ✅ |
| 3 | Storage: JSON only for now (no database) | ✅ |
| 4 | News + Reddit, credibility / pump / fear check, sentiment | ✅ (rule-based filter; your scam app can replace it) |
| 5 | Signals + dashboard: stocks, commodities, futures, option buying, option selling | ✅ |
| 6 | Risk limits + kill switch | ⏳ |
| 7 | Paper trading for 2–4 weeks | ⏳ |
| 8 | Pipeline on a GCP Mumbai VM with static IP | ⏳ |

## Setup on your Mac (one time)

1. Open Terminal and go to the project folder:
   ```bash
   cd "/Users/ace/Coding/Claude Stock Trading"
   ```
2. Create a Python environment (Python 3.10+):
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
3. Create your secrets file:
   ```bash
   cp .env.example .env
   open -e .env
   ```
4. Fill in `.env`:
   - `ANGEL_API_KEY` – from smartapi.angelone.in → My Apps
   - `ANGEL_CLIENT_CODE` – your Angel One login ID
   - `ANGEL_MPIN` – your 4-digit MPIN
   - `ANGEL_TOTP_SECRET` – the text secret shown when you enable TOTP (not the 6-digit code)
   - `ANGEL_PUBLIC_IP` – the same IP you entered as Primary Static IP on the app

## Set up on another Mac, Linux or Windows computer

1. Install Python 3.10+, git and GitHub's tool `gh` (https://cli.github.com). On Windows tick "Add Python to PATH".
2. Sign in to GitHub once: `gh auth login`
3. Download the code: `gh repo clone AntonyNRM/Stock -- -b claude/project-thread-ilhjh1`, then `cd Stock`
4. Run the setup: `./setup.sh` (Windows: `setup.bat`). It installs the packages, restores the newest data backup,
   downloads the local AI models and builds your trader model again. Options: `--no-ai`, `--no-restore`, `--autostart`.
5. Fill in your keys in `.env`. They are never in the backup, so keep them in a password manager.
6. If the internet connection is different, register its IP address on your SmartAPI app.
7. Start: `./start.sh` (Windows: `start.bat`), then open http://localhost:8000

Run Auto buy on ONE computer at a time. Updates: `./update.sh` (Windows: `update.bat`).

## Backup and restore

1. `./backup.sh` (Windows: `backup.bat`) saves trades, decisions, lessons, news archive and the database to this repository,
   as files on the "Data backup" release. It refuses to upload while the repository is public. After the first one,
   the dashboard repeats it every day at 23:50 IST and the newest 14 are kept.
2. `./backup.sh list` shows them. `./backup.sh restore` brings the newest back (run `./stop.sh` first); the files it
   replaces are kept in `data-before-restore-...`.
3. `./backup.sh file FOLDER` writes the backup to a USB disk or cloud folder instead.
4. Not included: `.env`, the price cache and the AI model files, which are downloaded or built again.
5. Never make the repository public again while it holds backups: they would become public too.

## Live dashboard (runs continuously)

1. Start it:  `./start.sh`  then open **http://localhost:8000**
2. It re-analyses every 5 minutes while markets are open (every 30 minutes when closed) and re-reads news every 15 minutes. The page updates by itself.
3. To start it automatically on every login, and restart it if it crashes:  `./scripts/install_autostart.sh`
   (remove with `./scripts/install_autostart.sh --remove`). Logs: `logs/server.log`.
4. To open it from your phone on the same Wi-Fi: set `server.host: 0.0.0.0` in `config/settings.yaml`, then open `http://<your-mac-ip>:8000`.
5. It runs only while your Mac is awake. For 24/7 it will move to the GCP server later.

Tabs: Overview, My holdings (hold / sell / buy more / average down), Stocks, Commodities, Futures, Options (buying and selling), News, All data.
Every signal has 6 reason boxes: chart, trusted news, fake or manipulative news found, Reddit discussions, world events, and the verdict.

## Trading from the dashboard

1. Every signal and holding has 4 buttons: **Buy**, **Sell** (real money), **Paper Buy**, **Paper Sell** (simulated with live prices).
2. The order ticket pre-fills quantity, limit price, target and stop. Tick:
   - place the target order right after the entry fills
   - smart stop: watch the drop, explain why (real news / whole market / likely manipulation), exit at your max loss %
   - exit early on real (trusted) negative news
   - let Claude exit if it advises EXIT (only if the Claude analyst is on)
3. **Positions** tab: open trades, live P&L, loss vs your max loss, status and reasons, Exit / Edit buttons.
4. **Journal** tab: paper and real results kept separate (win rate, total P&L, accuracy when following the signal). Download as CSV.
5. Real orders are **off** until you set `trading.allow_live: true` in `config/settings.yaml`. Then each real order needs a confirm tick.
   Guards: daily loss limit (kill switch turns on by itself), max open trades, max order value, funds/margin check, price must be within 5% of live.
6. Only LIMIT orders are sent (SEBI's April 2026 rules ban market orders for API trading). Orders must come from your registered static IP.

## Claude analyst (optional)

1. Get an API key at console.anthropic.com and add `ANTHROPIC_API_KEY=...` to `.env`. Then run `./update.sh` or restart the service.
2. It reviews the top signals every 15 minutes during market hours (every 2 hours when closed), and advises HOLD/EXIT when a trade falls below its soft stop.
3. Cost with the default `claude-opus-5-5`: about $1 to $3 per market day. `claude-haiku-5-5` in settings is roughly 40x cheaper.

## Updating

`./update.sh` downloads the latest code, installs packages, runs tests and restarts the dashboard.

## One-off run (static file)

```bash
source .venv/bin/activate
python scripts/run_analysis.py --open     # fresh data, then opens the dashboard
python scripts/run_analysis.py --offline  # no login, uses cached data
```

How a signal is made:
1. Candles for 5m, 10m, 20m, 30m, 1h, 2h, 3h, 4h, 1 day, 1 month are analysed (trend, RSI, MACD, Supertrend, breakouts, higher highs/lows, candle patterns).
2. News from trusted outlets + Google News + Reddit is collected.
3. Each article gets a trust score. Pump language, fear/rumour language, clickbait and unknown sites lower it. Low-trust items are ignored and listed as flagged.
4. Social hype or panic with no trusted news behind it is marked as a possible pump or fear campaign and ignored.
5. Overall score = 45% news + 40% chart + 15% social (chart only if there is no news). Strong news overrides the chart.
6. Score ≥ 0.20 → BUY, ≤ −0.20 → SELL, otherwise WAIT. Stop = 1.5 × ATR(30m), target = 2 × risk.

## Step 1 checks

```bash
source .venv/bin/activate
python scripts/update_instruments.py   # downloads instrument list -> data/cache/*.json
python scripts/check_login.py          # logs in, shows funds + live prices, logs out
python scripts/check_news.py           # pulls RSS news through the (placeholder) scam filter
pytest -q                              # offline tests
```

## Folder layout

```
config/settings.yaml   watchlist, segments, risk limits, news feeds (no secrets)
trader/config.py       loads .env + settings
trader/broker/angel.py SmartAPI login, funds, LTP, quotes, candles
trader/data/           JSON cache + instrument list (stocks / F&O / MCX)
trader/news/           news interfaces (Article, NewsSource, ScamFilter) + RSS source
scripts/               runnable checks
tests/                 offline tests
data/, logs/           created at runtime, git-ignored
```

## Safety notes

- `.env`, `data/` and `logs/` are git-ignored. Never commit them.
- The SmartAPI library writes error logs (which include your API key) into `logs/`. Don't share that folder.
- A home internet IP can change. If login or orders start failing, check your current IP
  (`curl -4 ifconfig.me`, use the IPv4 address) against the one on your SmartAPI app.

## Analysis tab (best / worst sectors)

1. **What it shows**
   - The best and worst sectors for the next 2, 3, 5 and 10 years, with the reasons for each.
   - Your holdings grouped by sector, with an advice line (SELL / REDUCE / SWITCH / HOLD) and Sell / Paper Sell buttons.
   - All 22 sectors: their scores, latest news, and a month-by-month news vs price table showing whether news predicted price for that sector.
   - A trend heat-map and a "Why ratings changed" table: the month, what moved the rating, and the news from that month.
2. **Where the data comes from**
   - Every article the app reads is saved permanently in `data/news_archive/` (one file per month).
   - The first run also reads the last 12 months of news for each sector (about 250 searches, spread over the first hour), then only adds new news.
   - Sector prices are 5-stock baskets compared with the Nifty 50 (Yahoo, cached for a day). Company revenue growth also comes from Yahoo.
   - Claude's view is added once a day when the analyst is on.
3. **History**
   - A daily snapshot is saved in `data/analysis/sector_history.jsonl`, so you can compare against 7 and 30 days ago.
   - Settings: `config/settings.yaml` → `analysis`.

## Related companies, court cases and the database

1. **Related companies**
   - Each signal looks at the company's suppliers, customers, parent companies, partners, peers and raw materials, including global ones such as Microsoft, Suzuki, JLR, the US FDA and the China economy.
   - Their news moves the score a little (up to ±0.12).
   - Built-in links live in `trader/graph/relations.py`. With Claude on, links for other stocks are added automatically.
2. **Events**
   - Court cases, lawsuits, regulator action (SEBI, CCI, raids, tax), fraud, disputes, plant problems, management exits, order wins, deals, results and rating changes are picked out of trusted news.
   - These events move the score by up to ±0.10.
   - A daily search per stock covers the last 30 days.
3. **Flow diagram**
   - Every signal shows "How it connects": chart, own news, related companies and events → the stock → BUY / SELL / WAIT.
4. **Database**
   - Everything is saved in `data/market.db` (SQLite). Tables: companies, relations, news, news_links, events, signals.
   - `MarketDB.export_json()` dumps all tables to JSON, for moving to another database later.
   - Claude gets the same structured block for each signal.

## Daily P&L, charges and tax

1. **Daily P&L tab**: one row per day, paper and real side by side. Shows trades, gross profit, charges, net profit, estimated income tax and take-home.
2. **Charges** (`trader/trading/charges.py`) at Angel One and Dec 2026 rates:
   - brokerage, STT/CTT (F&O rates raised from 1 Apr 2026), exchange fees, SEBI fee, stamp duty and 18% GST
   - you can override any rate under `charges:` in `config/settings.yaml`
3. **Income tax** is an estimate at `tax.income_tax_pct` (default 30%) plus 4% cess. Real tax is worked out for the whole year.
4. **Open trades** show charges, net profit and take-home live.
5. **The day profit target** counts take-home by default (`trading.daily_target_basis: after_tax`). You can change it under Day rules.

## Estimated profit per lot

Every signal shows the expected profit or loss for 1 lot. It is built from:

- India VIX
- Nifty trend and market breadth
- volume compared with the 20-day average, and open interest
- buy quantity against sell quantity
- news

It is refreshed every 30 seconds through `/api/estimates`. See `trader/strategy/estimate.py`.

## Index options (NSE and BSE)

1. The **Index options** tab covers these indices, wherever Angel One lists options:
   - NSE: Nifty, Bank Nifty, Fin Nifty, Midcap Nifty (MIDCPNIFTY), Nifty Next 50
   - BSE: Sensex, Bankex, Sensex 50
2. Expiries:
   - Weekly: Nifty (Tuesday) and Sensex (Thursday).
   - Monthly: all the others.
   - On an expiry day, the same-day contract is shown as well as the next one. It is marked EXPIRY TODAY and gets a tighter stop.
3. The **Stock options** tab now holds stock options only.

## Auto buy / Auto sell and Claude buy / Claude sell

1. **Every row** has:
   - Qty (or Lots) and Entry price boxes
   - Auto buy and Auto sell tick boxes
   - Claude buy and Claude sell buttons
2. **Auto**:
   - If you give a price, it enters when the price reaches it.
   - With no price, it enters when the signal still holds, the price is back at the signal's entry level, the win chance is 50% or more, and there is no news against the trade.
3. **Claude buy / sell**: Claude checks every 5 minutes and enters when it is at least 65% sure, using a LIMIT price within 0.5% of live. If Claude is off, the Auto rules are used instead.
4. **Checks that always apply**:
   - the real-trading switch and your confirmation (given once, when you set it up)
   - day rules and the kill switch
   - LIMIT orders only
   - the order is cancelled at the end of the day
5. **Fast exit**: with Claude SL or Claude exit on, if trusted news turns against a trade in its first 45 minutes, Claude is asked immediately. If Claude is unavailable, the trade exits by rule.

### Claude buy / Claude sell (tick boxes)

1. Tick **Claude buy** or **Claude sell** on any row. You can tick several rows.
2. Claude decides everything for that trade: when to enter, the price, how many (from your **Claude money** in the top bar, split over the ticked rows), the stop-loss, the target, the max loss, and the exit.
3. Claude uses the quick model (`ai.fast_model`, Haiku 5.5): it checks the entry every minute and reviews open trades every 2 minutes.
4. The trade exits instantly by rule, without waiting for Claude, if:
   - the price makes an abnormal move against the trade within 2 minutes
   - a pump or fear campaign is flagged while the trade is losing
   - the loss reaches 60% of the max loss and the win chance from here is 30% or lower
5. The **Claude trades** panel on the right shows each trade live: entry, LTP, points, %, ₹ P&L and net.

## Start and stop everything (Mac)

1. Start: `./start.sh` (dashboard in the background, plus Ollama if Engine is Local). Open http://localhost:8000
2. Stop: `./stop.sh` (stops the dashboard, unloads the Ollama models, quits Ollama)
3. Don't start at login: `./scripts/install_autostart.sh --login-off` (back on: `--login-on`)

### Run it as a 24/7 server
1. Keep the Mac on the charger with the lid open, and the internet on.
2. `./scripts/install_autostart.sh --login-on`: starts at login, restarts after a crash, and keeps the Mac awake
   (caffeinate) for as long as the dashboard runs. Let it sleep again: `--sleep-ok` (back: `--awake`).
3. Optional, so the Mac also restarts by itself after a power cut: `sudo pmset -c sleep 0 autorestart 1`.
4. On the page: tick tabs in **Auto buy best picks**, then tick **⏰ Run by itself every trading day** with a start and stop time.
   It switches on every trading day at the start time (when the ticked market is open) and off at the stop time.
   Weekends are skipped; add NSE holidays to `trading.market_holidays` in `config/settings.yaml`.
5. Angel login is renewed automatically each morning (TOTP from `.env`).
6. At login the browser opens http://localhost:8000 by itself once the dashboard answers (off: `--browser-off`).
   The scan starts right away, and the ⏰ schedule and Auto buy settings are kept in `data/trades/trades.json`.
4. Run in this Terminal window instead: `./start.sh --here` (Ctrl+C stops it)

On an 8 GB Mac the Local engine runs in low-power mode (`local_ai.low_power`): one LLM in memory at a time, the second LLM only to confirm an exit, the same trade re-checked at most every 3 minutes, FinBERT/Chronos limited to 2 CPU cores.

## Local AI engine (no API credit)

The dashboard opens Ollama by itself when Engine is Local and Ollama is installed but not running (also at login, since the dashboard auto-starts). If Ollama is not installed, the top bar says so and points to `./scripts/install_local_ai.sh`.

Top bar → **Engine: Claude / Local (on this Mac)**. With Local, four models work together on every
Claude buy / SL / exit decision and in Auto Trade:

1. **gemma3:4b** (Ollama): main reasoning model; same questions and answers as Claude.
2. **llama3.2:3b** (Ollama): independent second opinion.
3. **FinBERT**: scores the trade's news headlines.
4. **Chronos-Bolt**: forecasts the next hour from 5-minute candles (10/50/90% range).

They vote; the reason on the trade names each model's view. Missing models are skipped.
Install once: `./scripts/install_local_ai.sh` (pulls the two LLMs, PyTorch, FinBERT and Chronos; ~6 GB disk).
Models and limits are in `config/settings.yaml` → `local_ai`.

### What the local models know (the "overlay")

Every question the app asks a local model (and the **Ask AI** tab) now carries:

1. **Option maths, calculated in code** (`trader/strategy/optcalc.py`): fair premium at normal volatility, implied
   volatility, IV vs normal (overpriced / fair / cheap), time decay per day (per unit and per lot), delta, gamma,
   vega, chance of expiring in the money, break-even, "what if the underlying moves ±0.5% / ±1%" and tomorrow's
   premium if nothing moves. The model quotes these numbers instead of guessing them.
2. **Memory of your own history** (`trader/ai/memory.py`): track record (overall, this stock/index, this kind of
   trade, this time of day, by who placed it), the closest past trades with their result, and the most relevant
   headlines from `data/news_archive` (credibility and pump / fear flags kept). Settings: `ai_memory`.
3. **The playbook** (`trader/ai/playbook.py`): the app's features, your day rules, option rules, order rules and the
   lessons from the December reviews, rebuilt from `config/settings.yaml` at every start.

**Ask AI tab**: type a question ("Is the NIFTY put overpriced? How much does it lose per day?", "How did my SENSEX
trades go?", "What is the news on HDFC Bank, and is any of it a pump?"). The local model answers from the live data.

**Your own model**: `.venv/bin/python scripts/build_trader_model.py` creates **trader-gemma** in Ollama (gemma3:4b
plus the playbook; no extra disk). Use it anywhere with `ollama run trader-gemma`, or set `local_ai.model: trader-gemma`.

**Training data** (optional): `.venv/bin/python scripts/export_training.py` writes `data/training/trades.jsonl`,
`news.jsonl` and `options.jsonl` (chat format) for a later LoRA fine-tune. Fine-tuning is not run automatically:
on an 8 GB M1 it takes hours and needs far more trades than exist so far.
