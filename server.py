import os
import time
import datetime
import urllib.request
import csv
import io
import pandas as pd
import yfinance as yf
from curl_cffi import requests as cffi_requests
from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from fyers_apiv3 import fyersModel

app = FastAPI()
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

FYERS_CLIENT_ID = os.getenv("FYERS_CLIENT_ID", "").strip()
FYERS_SECRET_KEY = os.getenv("FYERS_SECRET_KEY", "").strip()
FYERS_REDIRECT_URI = os.getenv("FYERS_REDIRECT_URI", "https://127.0.0").strip()
TOKEN_STORAGE = {"access_token": os.getenv("FYERS_ACCESS_TOKEN", "").strip()}
CACHE = {}
SYMBOL_CATALOG = []

INDEX_ALIASES = {
    "NIFTY": ("NSE:NIFTY50-INDEX", "^NSEI"),
    "NIFTY50": ("NSE:NIFTY50-INDEX", "^NSEI"),
    "NSE:NIFTY50-INDEX": ("NSE:NIFTY50-INDEX", "^NSEI"),
    "SENSEX": ("BSE:SENSEX-INDEX", "^BSESN"),
    "BSE:SENSEX-INDEX": ("BSE:SENSEX-INDEX", "^BSESN"),
    "BANKNIFTY": ("NSE:NIFTYBANK-INDEX", "^NSEBANK"),
    "NSE:NIFTYBANK-INDEX": ("NSE:NIFTYBANK-INDEX", "^NSEBANK"),
    "FINNIFTY": ("NSE:FINNIFTY-INDEX", "^NSEI"),
    "MIDCPNIFTY": ("NSE:MIDCPNIFTY-INDEX", "^NSEMDCP50"),
    "NIFTYIT": ("NSE:NIFTYIT-INDEX", "^CNXIT"),
    "NSE:NIFTYIT-INDEX": ("NSE:NIFTYIT-INDEX", "^CNXIT"),
    "INDIAVIX": ("NSE:INDIAVIX-INDEX", "^INDIAVIX"),
    "GOLDBEES": ("NSE:GOLDBEES-EQ", "GOLDBEES.NS"),
    "NSE:GOLDBEES-EQ": ("NSE:GOLDBEES-EQ", "GOLDBEES.NS"),
    "NIFTYBEES": ("NSE:NIFTYBEES-EQ", "NIFTYBEES.NS"),
    "SILVERBEES": ("NSE:SILVERBEES-EQ", "SILVERBEES.NS"),
    "DOW": (None, "^DJI"),
    "^DJI": (None, "^DJI"),
    "NASDAQ": (None, "^IXIC"),
    "SPX": (None, "^GSPC"),
    "GOLD": (None, "GC=F"),
    "XAUUSD": (None, "GC=F"),
    "XAUUSD=X": (None, "GC=F"),
    "GC=F": (None, "GC=F"),
    "SILVER": (None, "SI=F"),
    "XAGUSD=X": (None, "SI=F"),
    "OIL": (None, "CL=F"),
    "CRUDE": (None, "CL=F"),
    "BTC": (None, "BTC-USD"),
    "BTC-USD": (None, "BTC-USD")
}

def load_fyers_symbols():
    global SYMBOL_CATALOG
    items = [
        {"sym": "NSE:NIFTY50-INDEX", "desc": "Nifty 50 Index (NSE)"},
        {"sym": "BSE:SENSEX-INDEX", "desc": "BSE Sensex Index (BSE)"},
        {"sym": "NSE:NIFTYBANK-INDEX", "desc": "Nifty Bank Index (NSE)"},
        {"sym": "NSE:NIFTYIT-INDEX", "desc": "Nifty IT Index (NSE)"},
        {"sym": "NSE:INDIAVIX-INDEX", "desc": "India VIX (NSE)"},
        {"sym": "^DJI", "desc": "Dow Jones Industrial Average"},
        {"sym": "^GSPC", "desc": "S&P 500 Index"},
        {"sym": "GC=F", "desc": "Gold Futures (XAU)"},
        {"sym": "SI=F", "desc": "Silver Futures (XAG)"},
        {"sym": "CL=F", "desc": "Crude Oil WTI Futures"},
        {"sym": "BTC-USD", "desc": "Bitcoin / US Dollar"}
    ]
    urls = [
        "https://fyers.in",
        "https://fyers.in"
    ]
    for u in urls:
        try:
            req = urllib.request.urlopen(u, timeout=8)
            lines = req.read().decode("utf-8", errors="ignore").splitlines()
            reader = csv.reader(lines)
            for row in reader:
                if len(row) > 9:
                    ticker = row[9].strip()
                    name = row[1].strip()
                    if ticker.endswith("-EQ") or ticker.endswith("-INDEX"):
                        items.append({"sym": ticker, "desc": name})
        except Exception:
            pass
    SYMBOL_CATALOG = items

load_fyers_symbols()

@app.get("/api/search")
def search_symbols(q: str = ""):
    query = q.strip().upper()
    if not query:
        return SYMBOL_CATALOG[:15]
    matches = [x for x in SYMBOL_CATALOG if query in x["sym"].upper() or query in x["desc"].upper()]
    return matches[:25]
def resolve_symbol(raw_sym: str):
    s = raw_sym.strip().upper()
    if s in INDEX_ALIASES:
        return INDEX_ALIASES[s]
    if ":" in s:
        base = s.split(":", 1)[1]
        yf_guess = base.replace("-EQ", ".NS") if s.startswith("NSE:") else base.replace("-EQ", ".BO")
        return (s, yf_guess)
    if "." in s or "^" in s or "=" in s or "-" in s:
        return (None, s)
    # Check loaded Fyers catalog first (finds BSE or NSE matches automatically)
    for item in SYMBOL_CATALOG:
        sym = item["sym"]
        if sym == "NSE:" + s + "-EQ" or sym == "BSE:" + s + "-EQ" or sym == "NSE:" + s + "-INDEX" or sym == "BSE:" + s + "-INDEX":
            base = sym.split(":", 1)[1]
            yf_guess = base.replace("-EQ", ".NS") if sym.startswith("NSE:") else base.replace("-EQ", ".BO")
            return (sym, yf_guess)
    return ("NSE:" + s + "-EQ", s + ".NS")

def parse_tf(tf: str):
    tf = tf.strip()
    num = int("".join(filter(str.isdigit, tf)) or 1)
    unit = "".join(filter(str.isalpha, tf)).lower() or "d"
    return num, unit

def fetch_yahoo(yf_sym: str, unit: str) -> pd.DataFrame:
    if unit in ["m", "h"]:
        yf_interval = "5m" if unit == "m" else "60m"
        yf_period = "60d"
    else:
        yf_interval = "1d"
        yf_period = "5y"
    session = cffi_requests.Session(impersonate="chrome")
    yf_df = yf.download(yf_sym, period=yf_period, interval=yf_interval, progress=False, session=session)
    if yf_df.empty:
        raise HTTPException(status_code=400, detail="Yahoo returned empty data for " + yf_sym)
    if isinstance(yf_df.columns, pd.MultiIndex):
        yf_df.columns = yf_df.columns.get_level_values(0)
    yf_df.index = pd.to_datetime(yf_df.index).tz_localize(None)
    return yf_df.rename(columns={"Open": "open", "High": "high", "Low": "low", "Close": "close", "Volume": "volume"})[["open", "high", "low", "close", "volume"]]

def fetch_series(raw_symbol: str, tf: str = "1D") -> pd.DataFrame:
    fyers_sym, yf_sym = resolve_symbol(raw_symbol)
    num, unit = parse_tf(tf)
    end_dt = datetime.datetime.now()

    if fyers_sym and TOKEN_STORAGE["access_token"]:
        fyers = fyersModel.FyersModel(client_id=FYERS_CLIENT_ID, token=TOKEN_STORAGE["access_token"], is_async=False, log_path="")
        res_str = str(num) if unit == "m" else (str(num * 60) if unit == "h" else "D")
        days_back = 60 if unit == "m" else (180 if unit == "h" else 1825)
        start_dt = end_dt - datetime.timedelta(days=days_back)
        valid_res = ["1", "2", "3", "5", "10", "15", "20", "30", "45", "60", "120", "240", "D"]
        chosen_res = res_str if res_str in valid_res else ("5" if unit in ["m", "h"] else "D")
        res = fyers.history(data={
            "symbol": fyers_sym,
            "resolution": chosen_res,
            "date_format": "1",
            "range_from": start_dt.strftime("%Y-%m-%d"),
            "range_to": end_dt.strftime("%Y-%m-%d"),
            "cont_flag": "1"
        })
        if res.get("s") == "ok" and res.get("candles"):
            df = pd.DataFrame(res["candles"], columns=["timestamp", "open", "high", "low", "close", "volume"])
            df["dt"] = pd.to_datetime(df["timestamp"], unit="s")
            df = df.set_index("dt")[["open", "high", "low", "close", "volume"]]
        else:
            fyers_err = str(res.get("message", res))
            if yf_sym:
                try:
                    df = fetch_yahoo(yf_sym, unit)
                except Exception:
                    raise HTTPException(status_code=400, detail="Fyers error (" + fyers_sym + "): " + fyers_err)
            else:
                raise HTTPException(status_code=400, detail="Fyers error (" + fyers_sym + "): " + fyers_err)
    else:
        if not yf_sym:
            raise HTTPException(status_code=400, detail="Connect Fyers first to load " + raw_symbol)
        df = fetch_yahoo(yf_sym, unit)

    rule_map = {"m": str(num) + "min", "h": str(num) + "h", "d": str(num) + "D", "w": str(num) + "W", "mo": str(num) + "ME"}
    rule = rule_map.get(unit, "1D")
    return df.resample(rule).agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}).dropna()

def apply_chart_style(df: pd.DataFrame, style: str) -> pd.DataFrame:
    if style == "heikin_ashi" and len(df) > 0:
        ha = df.copy()
        ha["close"] = (df["open"] + df["high"] + df["low"] + df["close"]) / 4
        ha_open = [df["open"].iloc[0]]
        for i in range(1, len(df)):
            ha_open.append((ha_open[i - 1] + ha["close"].iloc[i - 1]) / 2)
        ha["open"] = ha_open
        ha["high"] = ha[["open", "close", "high"]].max(axis=1)
        ha["low"] = ha[["open", "close", "low"]].min(axis=1)
        return ha

    if style == "renko" and len(df) > 2:
        brick = float((df["high"] - df["low"]).tail(30).mean()) or (float(df["close"].iloc[-1]) * 0.01)
        bricks = []
        last_close = float(df["close"].iloc[0])
        for ts, row in df.iterrows():
            price = float(row["close"])
            diff = price - last_close
            while abs(diff) >= brick:
                step = brick if diff > 0 else -brick
                new_close = last_close + step
                bricks.append({"dt": ts, "open": last_close, "high": max(last_close, new_close), "low": min(last_close, new_close), "close": new_close, "volume": float(row["volume"])})
                last_close = new_close
                diff = price - last_close
        if bricks:
            renko_df = pd.DataFrame(bricks)
            renko_df["dt"] = pd.date_range(end=df.index[-1], periods=len(renko_df), freq="1min")
            return renko_df.set_index("dt")
    return df

@app.get("/api/fyers-login-url")
def get_fyers_login_url():
    session = fyersModel.SessionModel(client_id=FYERS_CLIENT_ID, secret_key=FYERS_SECRET_KEY, redirect_uri=FYERS_REDIRECT_URI, response_type="code", grant_type="authorization_code")
    return {"url": session.generate_authcode()}

@app.post("/api/set-auth-code")
def set_auth_code(auth_code: str):
    session = fyersModel.SessionModel(client_id=FYERS_CLIENT_ID, secret_key=FYERS_SECRET_KEY, redirect_uri=FYERS_REDIRECT_URI, response_type="code", grant_type="authorization_code")
    session.set_token(auth_code.strip())
    res = session.generate_token()
    if "access_token" in res:
        TOKEN_STORAGE["access_token"] = res["access_token"]
        CACHE.clear()
        return {"status": "ok", "message": "Fyers connected!"}
    raise HTTPException(status_code=400, detail="Fyers auth failed: " + str(res))

@app.get("/api/candles")
def get_candles(symbol: str = "NSE:NIFTY50-INDEX", tf: str = "1D", style: str = "standard"):
    cache_key = symbol + "|" + tf + "|" + style + "|" + str(bool(TOKEN_STORAGE["access_token"]))
    now = time.time()
    if cache_key in CACHE and (now - CACHE[cache_key]["ts"] < 60):
        return CACHE[cache_key]["data"]

    if "/" in symbol:
        left, right = symbol.split("/", 1)
        df_a = fetch_series(left, tf)
        df_b = fetch_series(right, tf)
        if tf.lower().endswith(("d", "w", "mo")):
            df_a.index = df_a.index.normalize()
            df_b.index = df_b.index.normalize()
        joined = df_a.join(df_b, lsuffix="_a", rsuffix="_b", how="inner").dropna()
        out = pd.DataFrame(index=joined.index)
        out["open"] = joined["open_a"] / joined["open_b"]
        out["high"] = joined["high_a"] / joined["low_b"]
        out["low"] = joined["low_a"] / joined["high_b"]
        out["close"] = joined["close_a"] / joined["close_b"]
        out["volume"] = joined["volume_a"]
    else:
        out = fetch_series(symbol, tf)

    out = apply_chart_style(out, style)

    candles = []
    for ts_idx, row in out.iterrows():
        candles.append({
            "timestamp": int(ts_idx.timestamp() * 1000),
            "open": round(float(row["open"]), 4),
            "high": round(float(row["high"]), 4),
            "low": round(float(row["low"]), 4),
            "close": round(float(row["close"]), 4),
            "volume": float(row["volume"])
        })
    CACHE[cache_key] = {"ts": now, "data": candles}
    return candles

if os.path.exists("public"):
    app.mount("/", StaticFiles(directory="public", html=True), name="static")
