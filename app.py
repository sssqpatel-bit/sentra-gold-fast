import os, time, threading
from datetime import datetime, timezone
from flask import Flask, jsonify, render_template, request
import requests
import pandas as pd
import numpy as np

app = Flask(__name__)
API_KEY = os.getenv("TWELVE_DATA_API_KEY", "").strip()
SYMBOL = os.getenv("SYMBOL", "XAU/USD").strip()
BASE_URL = "https://api.twelvedata.com/time_series"
CACHE = {"at": 0, "data": None}
LOCK = threading.Lock()

def fetch_candles(interval, outputsize=260):
    if not API_KEY:
        raise RuntimeError("TWELVE_DATA_API_KEY missing. Set your Twelve Data API key.")
    params = {"symbol": SYMBOL, "interval": interval, "outputsize": outputsize,
              "apikey": API_KEY, "timezone": "UTC", "format": "JSON"}
    try:
        r = requests.get(BASE_URL, params=params, timeout=22)
        r.raise_for_status()
        payload = r.json()
    except requests.RequestException as e:
        raise RuntimeError(f"Market data connection failed: {e}")
    if payload.get("status") == "error" or "values" not in payload:
        raise RuntimeError(payload.get("message", "Twelve Data returned no candle values."))
    df = pd.DataFrame(payload["values"])
    required = ["datetime", "open", "high", "low", "close"]
    if not all(c in df.columns for c in required):
        raise RuntimeError("Unexpected candle response from data provider.")
    for c in ["open", "high", "low", "close", "volume"]:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    df["datetime"] = pd.to_datetime(df["datetime"], utc=True, errors="coerce")
    df = df.dropna(subset=["datetime", "open", "high", "low", "close"])
    df = df.sort_values("datetime").drop_duplicates("datetime").reset_index(drop=True)
    # Exclude the newest candle: it may still be forming. All confirmation uses closed bars.
    if len(df) > 1:
        df = df.iloc[:-1].copy().reset_index(drop=True)
    if len(df) < 205:
        raise RuntimeError(f"Not enough closed {interval} candles ({len(df)}). Need at least 205 for EMA200.")
    return df

def ema(s, n): return s.ewm(span=n, adjust=False).mean()
def rsi(s, n=14):
    d=s.diff(); up=d.clip(lower=0); down=-d.clip(upper=0)
    au=up.ewm(alpha=1/n, adjust=False).mean()
    ad=down.ewm(alpha=1/n, adjust=False).mean().replace(0, np.nan)
    return 100-(100/(1+au/ad))
def atr(df, n=14):
    pc=df.close.shift(1)
    tr=pd.concat([(df.high-df.low),(df.high-pc).abs(),(df.low-pc).abs()],axis=1).max(axis=1)
    return tr.ewm(alpha=1/n, adjust=False).mean()
def adx_di(df, n=14):
    up=df.high.diff(); dn=-df.low.diff()
    plus=pd.Series(np.where((up>dn)&(up>0),up,0),index=df.index)
    minus=pd.Series(np.where((dn>up)&(dn>0),dn,0),index=df.index)
    a=atr(df,n).replace(0,np.nan)
    p=100*plus.ewm(alpha=1/n,adjust=False).mean()/a
    m=100*minus.ewm(alpha=1/n,adjust=False).mean()/a
    dx=100*(p-m).abs()/(p+m).replace(0,np.nan)
    return dx.ewm(alpha=1/n,adjust=False).mean(),p,m

def enrich(df):
    x=df.copy()
    x["ema9"]=ema(x.close,9); x["ema21"]=ema(x.close,21)
    x["ema50"]=ema(x.close,50); x["ema200"]=ema(x.close,200)
    x["rsi"]=rsi(x.close); x["atr"]=atr(x)
    x["adx"],x["di_plus"],x["di_minus"]=adx_di(x)
    x["vol_avg"]=x.volume.rolling(20).mean() if "volume" in x else np.nan
    return x

def pivots(df, left=3, right=3):
    highs=[]; lows=[]
    # Confirmed pivots only; right bars have already closed.
    for i in range(left, len(df)-right):
        h=df.high.iloc[i]; l=df.low.iloc[i]
        if h >= df.high.iloc[i-left:i+right+1].max(): highs.append((i,float(h)))
        if l <= df.low.iloc[i-left:i+right+1].min(): lows.append((i,float(l)))
    return highs,lows

def structure(df):
    hi,lo=pivots(df)
    last=df.iloc[-1]
    prev_high=hi[-1][1] if hi else None
    prev_low=lo[-1][1] if lo else None
    prior_high=hi[-2][1] if len(hi)>1 else None
    prior_low=lo[-2][1] if len(lo)>1 else None
    bos_up=bool(prev_high and last.close>prev_high)
    bos_dn=bool(prev_low and last.close<prev_low)
    trend="BULLISH" if bos_up else "BEARISH" if bos_dn else "RANGE"
    return {"trend":trend,"swing_high":prev_high,"swing_low":prev_low,
            "prior_high":prior_high,"prior_low":prior_low,"bos_up":bos_up,"bos_down":bos_dn}

def candle_read(df):
    c=df.iloc[-1]; p=df.iloc[-2]
    body=abs(c.close-c.open); rng=max(c.high-c.low,1e-9)
    upper=c.high-max(c.open,c.close); lower=min(c.open,c.close)-c.low
    bull_engulf=(c.close>c.open and p.close<p.open and c.close>=p.open and c.open<=p.close)
    bear_engulf=(c.close<c.open and p.close>p.open and c.close<=p.open and c.open>=p.close)
    bull_reject=(lower/rng>.48 and c.close>c.open)
    bear_reject=(upper/rng>.48 and c.close<c.open)
    return {"bull":bool(bull_engulf or bull_reject),"bear":bool(bear_engulf or bear_reject),
            "label":"Bullish engulfing" if bull_engulf else "Bearish engulfing" if bear_engulf else "Lower-wick rejection" if bull_reject else "Upper-wick rejection" if bear_reject else "No strong rejection"}

def detect_fvg(df):
    a,b,c=df.iloc[-3],df.iloc[-2],df.iloc[-1]
    if c.low>a.high: return {"type":"BULLISH","low":float(a.high),"high":float(c.low)}
    if c.high<a.low: return {"type":"BEARISH","low":float(c.high),"high":float(a.low)}
    return None

def scan_market(force=False):
    now=time.time()
    with LOCK:
        if not force and CACHE["data"] and now-CACHE["at"]<45:
            return CACHE["data"]
    frames={}
    for tf, interval in [("4H","4h"),("1H","1h"),("15M","15min"),("5M","5min")]:
        frames[tf]=enrich(fetch_candles(interval))
    h4,h1,m15,m5=[frames[k] for k in ("4H","1H","15M","5M")]
    a4,a1,a15,a5=[d.iloc[-1] for d in (h4,h1,m15,m5)]
    dirs={
      "4H":"LONG" if a4.ema50>a4.ema200 and a4.close>a4.ema50 else "SHORT" if a4.ema50<a4.ema200 and a4.close<a4.ema50 else "NEUTRAL",
      "1H":"LONG" if a1.ema9>a1.ema21 and a1.close>a1.ema50 else "SHORT" if a1.ema9<a1.ema21 and a1.close<a1.ema50 else "NEUTRAL",
      "15M":"LONG" if a15.ema9>a15.ema21 else "SHORT" if a15.ema9<a15.ema21 else "NEUTRAL"
    }
    st=structure(m15); cndl=candle_read(m5); fvg=detect_fvg(m5)
    price=float(a5.close); av=float(a5.atr)
    if not np.isfinite(av) or av<=0: raise RuntimeError("ATR is unavailable; cannot calculate a risk zone.")
    # 5m micro trend + momentum
    micro="LONG" if a5.ema9>a5.ema21 and a5.close>a5.ema9 else "SHORT" if a5.ema9<a5.ema21 and a5.close<a5.ema9 else "NEUTRAL"
    long_score=0; short_score=0; reasons=[]
    weights={"4H":20,"1H":20,"15M":15}
    for tf,w in weights.items():
        if dirs[tf]=="LONG": long_score+=w
        elif dirs[tf]=="SHORT": short_score+=w
    if st["bos_up"]: long_score+=15; reasons.append("15M confirmed swing-break upward")
    if st["bos_down"]: short_score+=15; reasons.append("15M confirmed swing-break downward")
    if cndl["bull"]: long_score+=15; reasons.append(cndl["label"])
    if cndl["bear"]: short_score+=15; reasons.append(cndl["label"])
    if micro=="LONG": long_score+=15; reasons.append("5M EMA momentum bullish")
    if micro=="SHORT": short_score+=15; reasons.append("5M EMA momentum bearish")
    if fvg and fvg["type"]=="BULLISH": long_score+=5; reasons.append("Bullish 3-candle imbalance detected")
    if fvg and fvg["type"]=="BEARISH": short_score+=5; reasons.append("Bearish 3-candle imbalance detected")
    # volatility guard: reject extreme 5m range relative to ATR
    candle_range=float(a5.high-a5.low)
    volatility_ok=candle_range <= av*2.4
    direction="LONG" if long_score>short_score else "SHORT" if short_score>long_score else "NONE"
    score=max(long_score,short_score)
    aligned=(sum(1 for v in dirs.values() if v==direction)>=2) if direction!="NONE" else False
    confirm=(direction=="LONG" and cndl["bull"] and micro=="LONG") or (direction=="SHORT" and cndl["bear"] and micro=="SHORT")
    if direction=="NONE" or score<50 or not aligned or not volatility_ok:
        status="NO TRADE"
    elif confirm and score>=65:
        status="CONFIRMED"
    else:
        status="EARLY"
    # Price zone uses 5m EMA retest band, not a market order instruction.
    if direction=="LONG":
        anchor=min(float(a5.ema9),float(a5.ema21))
        entry_low=anchor-av*.12; entry_high=anchor+av*.08
        swing=st["swing_low"]
        sl=min(swing if swing and swing<entry_low else entry_low-av*.9, entry_low-av*.65)
        risk=max(entry_high-sl,av*.8)
        tps=[entry_high+risk*x for x in (1.0,1.8,2.5)]
    elif direction=="SHORT":
        anchor=max(float(a5.ema9),float(a5.ema21))
        entry_low=anchor-av*.08; entry_high=anchor+av*.12
        swing=st["swing_high"]
        sl=max(swing if swing and swing>entry_high else entry_high+av*.9, entry_high+av*.65)
        risk=max(sl-entry_low,av*.8)
        tps=[entry_low-risk*x for x in (1.0,1.8,2.5)]
    else:
        entry_low=entry_high=sl=price; tps=[price,price,price]
    # Do not publish a tradable zone for NO TRADE; retain indicative levels only.
    latest=m5.datetime.iloc[-1]
    age_min=max(0,(datetime.now(timezone.utc)-latest.to_pydatetime()).total_seconds()/60)
    result={
      "status":status,"direction":direction,"score":int(score),"score_label":"Confluence score (not win probability)",
      "price":round(price,3),"entry_low":round(float(entry_low),3),"entry_high":round(float(entry_high),3),
      "stop":round(float(sl),3),"targets":[round(float(x),3) for x in tps],
      "rr":[1.0,1.8,2.5],"timeframe":dirs,"micro":micro,"structure":st,
      "candle":cndl["label"],"fvg":fvg,"reasons":reasons,
      "rsi":round(float(a5.rsi),1) if np.isfinite(a5.rsi) else None,
      "adx":round(float(a5.adx),1) if np.isfinite(a5.adx) else None,
      "atr":round(av,3),"closed_candle_time":latest.isoformat(),
      "data_age_minutes":round(age_min,1),"fresh":age_min<=12,
      "volatility_ok":bool(volatility_ok),
      "note":"EARLY is a developing setup, not a confirmed entry. CONFIRMED means closed-candle rule confirmation only. NO TRADE means filters disagree or risk conditions fail.",
      "source":f"Twelve Data · {SYMBOL} · UTC candles"
    }
    with LOCK: CACHE.update({"at":time.time(),"data":result})
    return result

@app.get("/")
def home(): return render_template("index.html", symbol=SYMBOL)

@app.post("/api/scan")
def api_scan():
    try:
        body=request.get_json(silent=True) or {}
        data=scan_market(force=bool(body.get("force",False)))
        return jsonify({"ok":True,"result":data})
    except Exception as e:
        return jsonify({"ok":False,"error":str(e)}), 502

@app.get("/api/health")
def health():
    return jsonify({"ok":True,"key_configured":bool(API_KEY),"symbol":SYMBOL})

if __name__=="__main__":
    app.run(host="0.0.0.0",port=int(os.getenv("PORT","8000")),debug=False)
