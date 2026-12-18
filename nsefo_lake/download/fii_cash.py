"""FII/FPI cash-market net flow (Rs crore), one row per session, kept in <aux>/fii_cash_daily.csv
(columns date, fii_net). Provisional exchange figures, known after the close.

Sources: NSE's FII/DII API (the latest session only) and Moneycontrol's FII/DII page (about the
last 30 sessions; same numbers as NSE). Neither serves older history, so run this daily to build
it up, or put an older series you already have into the CSV: rows are merged by date and the
newest download wins.
"""
import json
import os
import re

import pandas as pd
import requests

from .. import config

NSE_HOME = "https://www.nseindia.com"
NSE_FII_API = "https://www.nseindia.com/api/fiidiiTradeReact"
MONEYCONTROL_PAGE = "https://www.moneycontrol.com/markets/fii-dii-data/"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"


def _num(v):
    try:
        return float(str(v).replace(",", "").strip())
    except ValueError:
        return float("nan")


def nse_rows():
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept": "application/json,text/plain,*/*",
                      "Referer": "https://www.nseindia.com/reports/fii-dii"})
    try:
        s.get(NSE_HOME, timeout=12)            # cookies; the API is more reliable with them
    except requests.RequestException:
        pass
    r = s.get(NSE_FII_API, timeout=15)
    r.raise_for_status()
    return [{"date": pd.to_datetime(x["date"], format="%d-%b-%Y").date(), "fii_net": _num(x.get("netValue"))}
            for x in r.json() or [] if str(x.get("category", "")).upper() in ("FII/FPI", "FII", "FPI")]


def moneycontrol_rows():
    r = requests.get(MONEYCONTROL_PAGE, headers={"User-Agent": UA}, timeout=20)
    r.raise_for_status()
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', r.text, re.S)
    if not m:
        raise RuntimeError("Moneycontrol FII/DII page: no __NEXT_DATA__ payload")
    data = json.loads(m.group(1))["props"]["pageProps"]["FiiDiiData"]["fiiDiiData"]
    return [{"date": pd.to_datetime(d["date"]).date(), "fii_net": _num(d.get("fiiCM"))} for d in data if d.get("date")]


def refresh():
    path = config.fii_file()
    frames = [pd.read_csv(path)] if os.path.exists(path) else []
    for name, fn in (("Moneycontrol", moneycontrol_rows), ("NSE", nse_rows)):
        try:
            rows = fn()
            if rows:
                frames.append(pd.DataFrame(rows))
            print(f"  {name}: {len(rows)} row(s)")
        except Exception as e:
            print(f"  {name} failed: {e}")
    if not frames:
        raise RuntimeError("no FII data downloaded and no existing file")
    x = pd.concat(frames, ignore_index=True)
    x["date"] = pd.to_datetime(x.date).dt.date
    x["fii_net"] = pd.to_numeric(x.fii_net, errors="coerce")
    x = x.dropna().sort_values("date").drop_duplicates("date", keep="last")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    x.to_csv(path, index=False)
    print(f"  {len(x)} sessions, {x.date.min()} -> {x.date.max()} -> {path}")
    return x


def load():
    """FII net by date (pd.Series, ascending)."""
    df = pd.read_csv(config.fii_file(), parse_dates=["date"])
    return df.set_index(df.date.dt.date).fii_net.sort_index()
