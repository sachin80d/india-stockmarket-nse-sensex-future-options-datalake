"""1-minute bars of spot indices (NIFTY, SENSEX, INDIAVIX) and continuous futures
(NIFTY_F1 / NIFTY_F2 / SENSEX_F1 / SENSEX_F2: front and next month, rolled on expiry).

    from nsefo_lake.bars import load_bars
    df = load_bars('NIFTY', '2024-01-01', '2024-12-31')   # IST index 'Date'; Open High Low Close Volume
"""
import datetime
import glob
import os

import pandas as pd

from . import config, schema

INDEX_SYMBOLS = {"NIFTY", "SENSEX", "INDIAVIX"}


def lake_for(symbol):
    return config.lake(config.INDEXES if symbol.upper() in INDEX_SYMBOLS else config.FUTURES)


def _as_date(x):
    return x if isinstance(x, datetime.date) and not isinstance(x, datetime.datetime) else pd.Timestamp(x).date()


def available_days(symbol):
    return sorted(datetime.date.fromisoformat(os.path.basename(p)[:10])
                  for p in glob.glob(os.path.join(lake_for(symbol), symbol, "1min", "*.parquet")))


def load_day_raw(symbol, day):
    """One day's file as stored (naive-UTC timestamps), or None."""
    p = schema.bar_file(lake_for(symbol), symbol, _as_date(day))
    return pd.read_parquet(p) if os.path.exists(p) else None


def load_bars(symbol, start=None, end=None, session_only=False):
    """Bars from start to end (inclusive dates, default everything) with an IST index named 'Date'
    and columns Open, High, Low, Close, Volume. session_only keeps 09:15-15:29 bars only (the
    files also hold a few pre-open minutes on some days)."""
    days = available_days(symbol)
    if start is not None:
        days = [d for d in days if d >= _as_date(start)]
    if end is not None:
        days = [d for d in days if d <= _as_date(end)]
    if not days:
        return pd.DataFrame(columns=["Open", "High", "Low", "Close", "Volume"],
                            index=pd.DatetimeIndex([], name="Date"))
    root = lake_for(symbol)
    df = pd.concat([pd.read_parquet(schema.bar_file(root, symbol, d), columns=["timestamp", "open", "high", "low",
                                                                             "close", "volume"]) for d in days],
                   ignore_index=True)
    df.index = pd.DatetimeIndex(pd.to_datetime(df.pop("timestamp")) + schema.IST_OFFSET, name="Date")
    df.columns = ["Open", "High", "Low", "Close", "Volume"]
    df = df[~df.index.duplicated(keep="last")].sort_index()
    df["Volume"] = df["Volume"].astype("int64")
    if session_only:
        t = df.index.time
        df = df[(t >= datetime.time(9, 15)) & (t < datetime.time(15, 30))]
    return df
