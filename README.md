# Stock – intraday trading toolkit (Angel One SmartAPI)

Automated, news-aware intraday trading. **Paper mode only for now** (no real orders).

## Roadmap

| Step | What | Status |
|---|---|---|
| 1 | Project setup, SmartAPI login (TOTP), instrument list + JSON cache, news interface | ✅ this version |
| 2 | Live prices (WebSocket) + candles for stocks, F&O, MCX | ⏳ |
| 3 | Cloud database for history (JSON cache stays for speed) | ⏳ |
| 4 | News sources + your scam filter plugged in + sentiment score | ⏳ |
| 5 | Strategy: chart signals + news score → buy / sell / hold | ⏳ |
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

## Daily use (step 1 checks)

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
