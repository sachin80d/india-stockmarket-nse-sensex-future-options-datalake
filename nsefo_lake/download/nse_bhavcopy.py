"""NSE F&O end-of-day bhavcopy for one index (default NIFTY): every listed future and option
strike with OHLC, settle price and OI. Public, no login.

    from Jul 2024 (UDiFF): https://nsearchives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_YYYYMMDD_F_0000.csv.zip
    before            : https://nsearchives.nseindia.com/content/historical/DERIVATIVES/YYYY/MON/foDDMONYYYYbhav.csv.zip

Stored as <aux>/fo_bhavcopy/YYYY-MM-DD.parquet (other symbols: fo_bhavcopy_<SYMBOL>/) with columns
    date, kind (FUT / CE / PE), expiry, strike, open, high, low, close, settle, oi, chg_oi, volume
Days already on disk (or marked .none: holiday, no file) are skipped. Values are known after the close.
"""
import datetime
import glob
import io
import os
import time
import zipfile

import pandas as pd
import requests

from .. import config

NEW = "https://nsearchives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_{:%Y%m%d}_F_0000.csv.zip"
OLD = "https://nsearchives.nseindia.com/content/historical/DERIVATIVES/{y}/{m}/fo{d}{m}{y}bhav.csv.zip"
COLS = ["date", "kind", "expiry", "strike", "open", "high", "low", "close", "settle", "oi", "chg_oi", "volume"]


def raw_dir(symbol="NIFTY"):
    return os.path.join(config.aux_dir(), "fo_bhavcopy" if symbol == "NIFTY" else f"fo_bhavcopy_{symbol}")


def _parse_new(df, d, symbol):
    df = df[(df.TckrSymb == symbol) & df.FinInstrmTp.isin(["IDF", "IDO"])]
    return pd.DataFrame({"date": d, "kind": df.OptnTp.where(df.FinInstrmTp == "IDO", "FUT").values,
                         "expiry": pd.to_datetime(df.XpryDt).dt.date.values, "strike": df.StrkPric.fillna(0).values,
                         "open": df.OpnPric.values, "high": df.HghPric.values, "low": df.LwPric.values,
                         "close": df.ClsPric.values, "settle": df.SttlmPric.values, "oi": df.OpnIntrst.values,
                         "chg_oi": df.ChngInOpnIntrst.values, "volume": df.TtlTradgVol.values})


def _parse_old(df, d, symbol):
    df = df.rename(columns=str.strip)
    df = df[(df.SYMBOL.str.strip() == symbol) & df.INSTRUMENT.str.strip().isin(["FUTIDX", "OPTIDX"])]
    kind = df.OPTION_TYP.str.strip().where(df.INSTRUMENT.str.strip() == "OPTIDX", "FUT")
    return pd.DataFrame({"date": d, "kind": kind.values,
                         "expiry": pd.to_datetime(df.EXPIRY_DT.str.strip(), format="%d-%b-%Y").dt.date.values,
                         "strike": df.STRIKE_PR.values, "open": df.OPEN.values, "high": df.HIGH.values,
                         "low": df.LOW.values, "close": df.CLOSE.values, "settle": df.SETTLE_PR.values,
                         "oi": df.OPEN_INT.values, "chg_oi": df.CHG_IN_OI.values, "volume": df.CONTRACTS.values})


def fetch(s, d, symbol="NIFTY"):
    for url, parse in ((NEW.format(d), _parse_new),
                       (OLD.format(y=d.year, m=d.strftime("%b").upper(), d=f"{d.day:02d}"), _parse_old)):
        r = s.get(url, timeout=30)
        if r.status_code == 200 and r.content[:2] == b"PK":
            z = zipfile.ZipFile(io.BytesIO(r.content))
            return parse(pd.read_csv(z.open(z.namelist()[0]), low_memory=False), d, symbol)
        time.sleep(0.2)
    return None


def download(start, end, symbol="NIFTY"):
    out = raw_dir(symbol)
    os.makedirs(out, exist_ok=True)
    s = requests.Session()
    s.headers["User-Agent"] = "Mozilla/5.0"
    d, got, none = start, 0, 0
    while d <= end:
        path = os.path.join(out, f"{d}.parquet")
        if d.weekday() < 5 and not os.path.exists(path) and not os.path.exists(path + ".none"):
            try:
                df = fetch(s, d, symbol)
            except requests.RequestException as e:
                print(f"  {d}: {type(e).__name__}, will retry next run")
                df = False
            if df is None:
                open(path + ".none", "w").close()
                none += 1
            elif df is not False:
                df.to_parquet(path, index=False)
                got += 1
            time.sleep(0.3)
        d += datetime.timedelta(days=1)
    print(f"  bhavcopy {symbol}: {got} new day(s), {none} without a file (holidays)")


def load_day(d, symbol="NIFTY"):
    path = os.path.join(raw_dir(symbol), f"{d}.parquet")
    return pd.read_parquet(path) if os.path.exists(path) else None


def load_range(start, end, symbol="NIFTY"):
    paths = [p for p in sorted(glob.glob(os.path.join(raw_dir(symbol), "*.parquet")))
             if str(start) <= os.path.basename(p)[:10] <= str(end)]
    return pd.concat([pd.read_parquet(p) for p in paths], ignore_index=True) if paths else pd.DataFrame(columns=COLS)
