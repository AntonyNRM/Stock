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

## Live dashboard (runs continuously)

1. Start it:  `./start.sh`  then open **http://localhost:8000**
2. It re-analyses every 5 minutes while markets are open (every 30 minutes when closed) and re-reads news every 15 minutes. The page updates by itself.
3. To start it automatically on every login, and restart it if it crashes:  `./scripts/install_autostart.sh`
   (remove with `./scripts/install_autostart.sh --remove`). Logs: `logs/server.log`.
4. To open it from your phone on the same Wi-Fi: set `server.host: 0.0.0.0` in `config/settings.yaml`, then open `http://<your-mac-ip>:8000`.
5. It runs only while your Mac is awake. For 24/7 it will move to the GCP server later.

Tabs: Overview, My holdings (hold / sell / buy more / average down), Stocks, Commodities, Futures, Options (buying and selling), News, All data.
Every signal has 6 reason boxes: chart, trusted news, fake or manipulative news found, Reddit discussions, world events, and the verdict.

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
