# SENTRA GOLD — FAST ENTRY V2

Mobile-first XAUUSD analysis website with Hybrid scanning:
- Manual **SCAN NOW**
- Optional automatic scan every 5 minutes
- 4H direction → 1H alignment → 15M confirmed swing structure → 5M precision
- EARLY / CONFIRMED / NO TRADE states
- Entry band, stop and three ATR/risk-based targets when the filters qualify
- Uses closed candles only for confirmation; excludes newest returned candle because it may still be forming
- 5M TradingView chart plus 4H, 1H, 15M context charts

## Termux installation
Download and extract `SENTRA_GOLD_FAST_V2.zip` into your Termux home folder, then:

```bash
pkg update -y
pkg install python unzip -y
termux-setup-storage
cd ~
unzip -o ~/storage/downloads/SENTRA_GOLD_FAST_V2.zip
cd ~/SENTRA_GOLD_FAST_V2
python -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
export TWELVE_DATA_API_KEY="YOUR_TWELVE_DATA_API_KEY"
export SYMBOL="XAU/USD"
python app.py
```
Open `http://127.0.0.1:8000` in Chrome. Keep Termux running while using the website.

## Notes
- Hybrid means manual scans plus automatic checks every five minutes; auto monitoring can be switched off. The first scan runs after page load.
- The backend fetches 4 intervals from Twelve Data on each uncached scan. Check your API plan/rate limits. The server caches results briefly.
- TradingView charts use OANDA:XAUUSD while analysis uses Twelve Data's configured symbol. Small feed/price differences are possible.
- Structure, rejection, FVG and confluence are transparent rule-based heuristics, not institutional order-flow data or a trained AI model.
- Score is a confluence score, **not a win probability**. EARLY is not a confirmed entry. Even CONFIRMED is not a guarantee.
- Spot-metal volume can be absent; volume-based indicators are intentionally not used to create false confidence.
- No broker orders are placed. Verify current broker quote, spread, contract size, slippage and news before any decision.
- This is educational analysis software, not financial advice. Backtest and forward-test before risking money.
