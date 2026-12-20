import os
import time
import datetime
import pandas as pd
import yfinance as yf
from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from fyers_apiv3 import fyersModel

app = FastAPI()
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

FYERS_CLIENT_ID = os.getenv("FYERS_CLIENT_ID", "")
FYERS_SECRET_KEY = os.getenv("FYERS_SECRET_KEY", "")
FYERS_REDIRECT_URI = os.getenv("FYERS_REDIRECT_URI", "https://127.0.0")
TOKEN_STORAGE = {"access_token": os.getenv("FYERS_ACCESS_TOKEN", "")}
CACHE = {}

YF_FALLBACK_MAP = {
    "NSE:NIFTY50-INDEX": "^NSEI",
    "NSE:NIFTYBANK-INDEX": "^NSEBANK",
    "NSE:NIFTYIT-INDEX": "^CNXIT",
    "NSE:GOLDBEES-EQ": "GOLDBEES.NS",
    "NSE:NIFTYBEES-EQ": "NIFTYBEES.NS",
    "NSE:SILVERBEES-EQ": "SILVERBEES.NS",
    "XAUUSD=X": "GC=F",
    "XAGUSD=X": "SI=F"
}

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
    yf_df = yf.download(yf_sym, period=yf_period, interval=yf_interval, progress=False)
    if yf_df.empty:
        raise HTTPException(status_code=400, detail="No data found for " + yf_sym)
    if isinstance(yf_df.columns, pd.MultiIndex):
        yf_df.columns = yf_df.columns.get_level_values(0)
    yf_df.index = pd.to_datetime(yf_df.index).tz_localize(None)
    return yf_df.rename(columns={"Open": "open", "High": "high", "Low": "low", "Close": "close", "Volume": "volume"})[["open", "high", "low", "close", "volume"]]

def fetch_series(symbol: str, tf: str = "1D") -> pd.DataFrame:
    symbol = symbol.strip()
    num, unit = parse_tf(tf)
    end_dt = datetime.datetime.now()

    use_fyers = (":" in symbol) and bool(TOKEN_STORAGE["access_token"])
    if use_fyers:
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
            "symbol": symbol,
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
            yf_sym = YF_FALLBACK_MAP.get(symbol.upper(), symbol.split(":")[-1].replace("-EQ", ".NS"))
            df = fetch_yahoo(yf_sym, unit)
    else:
        yf_sym = YF_FALLBACK_MAP.get(symbol.upper(), symbol)
        if ":" in yf_sym:
            yf_sym = yf_sym.split(":")[-1].replace("-EQ", ".NS")
        df = fetch_yahoo(yf_sym, unit)

    rule_map = {"m": str(num) + "min", "h": str(num) + "h", "d": str(num) + "D", "w": str(num) + "W", "mo": str(num) + "ME"}
    rule = rule_map.get(unit, "1D")
    return df.resample(rule).agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}).dropna()
