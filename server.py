import os
import time
import datetime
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

INDEX_ALIASES = {
    "NIFTY": ("NSE:NIFTY50-INDEX", "^NSEI"),
    "NIFTY50": ("NSE:NIFTY50-INDEX", "^NSEI"),
    "NSE:NIFTY50-INDEX": ("NSE:NIFTY50-INDEX", "^NSEI"),
    "BANKNIFTY": ("NSE:NIFTYBANK-INDEX", "^NSEBANK"),
    "NSE:NIFTYBANK-INDEX": ("NSE:NIFTYBANK-INDEX", "^NSEBANK"),
    "NIFTYIT": ("NSE:NIFTYIT-INDEX", "^CNXIT"),
    "NSE:NIFTYIT-INDEX": ("NSE:NIFTYIT-INDEX", "^CNXIT"),
    "GOLDBEES": ("NSE:GOLDBEES-EQ", "GOLDBEES.NS"),
    "NSE:GOLDBEES-EQ": ("NSE:GOLDBEES-EQ", "GOLDBEES.NS"),
    "NIFTYBEES": ("NSE:NIFTYBEES-EQ", "NIFTYBEES.NS"),
    "SILVERBEES": ("NSE:SILVERBEES-EQ", "SILVERBEES.NS"),
    "DOW": (None, "^DJI"),
    "^DJI": (None, "^DJI"),
    "GOLD": (None, "GC=F"),
    "XAUUSD": (None, "GC=F"),
    "XAUUSD=X": (None, "GC=F"),
    "GC=F": (None, "GC=F"),
    "SILVER": (None, "SI=F"),
    "XAGUSD=X": (None, "SI=F"),
    "BTC": (None, "BTC-USD"),
    "BTC-USD": (None, "BTC-USD")
}

def resolve_symbol(raw_sym: str):
    s = raw_sym.strip().upper()
    if s in INDEX_ALIASES:
        return INDEX_ALIASES[s]
    # Explicit Fyers format e.g. NSE:TATASTEEL-EQ or MCX:GOLD...
    if ":" in s:
        base = s.split(":", 1)[1]
        yf_guess = base.replace("-EQ", ".NS") if s.startswith("NSE:") else base.replace("-EQ", ".BO")
        return (s, yf_guess)
    # Explicit Yahoo format e.g. TATASTEEL.NS, ^GSPC, EURUSD=X, AAPL
    if "." in s or "^" in s or "=" in s or "-" in s:
        return (None, s)
    # Plain word typed by user e.g. "tatasteel" or "reliance" -> treat as NSE Equity!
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
    fyers_err = ""

    if fyers_sym and TOKEN_STORAGE["access_token"]:
        fyers = fyersModel.FyersModel(
            client_id=FYERS_CLIENT_ID,
            token=TOKEN_STORAGE["access_token"],
            is_async=False,
            log_path=""
        )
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
