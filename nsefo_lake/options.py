"""Reading the 1-minute options lake.

A day's options come from the primary lake when it holds that underlying's file for the day,
else from the Dhan backfill lake (days the primary lake missed).

    from nsefo_lake import options
    by_symbol, df = options.load_day(date, user_filters=[('symbol', '>=', 'NIFTY25JAN24'), ...])
    lx = options.listed_expiries('NIFTY')   # {date: [expiry labels listed that day]}
"""
import datetime
import glob
import json
import os
import re

import pandas as pd
import pyarrow.parquet as pq

from . import config, schema

RENAME = {"open": "Open", "high": "High", "low": "Low", "close": "Close", "volume": "Volume", "oi": "OI",
          "iv": "IV", "timestamp": "Date", "delta": "Delta", "theta": "Theta", "vega": "Vega"}


def options_lake_for_date(day, underlying="NIFTY"):
    """The lake folder that holds `underlying`'s options for `day`."""
    main = config.lake(config.OPTIONS)
    if os.path.exists(schema.options_file(main, underlying, day)):
        return main
    backfill = config.lake(config.DHAN_BACKFILL)
    if os.path.exists(schema.options_file(backfill, underlying, day)):
        return backfill
    return main


def options_file_for_date(day, underlying="NIFTY"):
    return schema.options_file(options_lake_for_date(day, underlying), underlying, day)


def load_day(day, symbols=None, user_filters=None, timestamp=None, underlying="NIFTY", lake=None):
    """One day of `underlying`'s options as ({symbol: frame}, frame). Frames have an IST
    DatetimeIndex 'Date' and columns symbol, Open, High, Low, Close, Volume, OI, IV, Delta,
    Theta, Vega, underlying_price. Filters are pyarrow filters on the stored columns
    (naive-UTC 'timestamp'); `timestamp` (IST) keeps that minute only. `lake` reads a
    specific lake folder instead of the default routing. Returns ({}, empty frame) if absent."""
    if isinstance(day, datetime.datetime):
        day = day.date()
    path = schema.options_file(lake, underlying, day) if lake else options_file_for_date(day, underlying)
    if not os.path.exists(path):
        return {}, pd.DataFrame()
    filters = [("symbol", "in", list(symbols))] if symbols else []
    if timestamp is not None:
        filters.append(("timestamp", "==", pd.Timestamp(timestamp) - schema.IST_OFFSET))
    if user_filters:
        filters.extend(user_filters)
    df = pd.read_parquet(path, filters=filters or None)
    if df.empty:
        return {}, df
    df = df.rename(columns=RENAME)
    df["Date"] = pd.to_datetime(df["Date"]) + schema.IST_OFFSET
    df = df.set_index("Date").sort_index()
    return {sym: g for sym, g in df.groupby("symbol")}, df


def _label_re(underlying):
    return re.compile(rf"^{underlying}(\d{{2}}[A-Z]{{3}}\d{{2}})\d+(CE|PE)$")


def _labels_on(day, underlying):
    path = options_file_for_date(day, underlying)
    if not os.path.exists(path):
        return []
    rx, out = _label_re(underlying), set()
    for s in set(pq.read_table(path, columns=["symbol"]).column("symbol").to_pylist()):
        m = rx.match(s)
        if m:
            out.add(datetime.datetime.strptime(m.group(1), "%d%b%y").date().isoformat())
    return sorted(out)


def option_days(underlying="NIFTY"):
    """Every day either options lake holds a file for `underlying`."""
    days = set()
    for name in (config.OPTIONS, config.DHAN_BACKFILL):
        for p in glob.glob(os.path.join(config.lake(name), "date=*", f"{underlying}_*.parquet")):
            days.add(datetime.date.fromisoformat(os.path.basename(os.path.dirname(p))[5:]))
    return sorted(days)


def listed_expiries(underlying="NIFTY", refresh=False):
    """{day: [expiry label dates listed in that day's options file, ascending]}. Cached in
    <cache>/listed_expiries_<UNDERLYING>.json; days new since the last call are added."""
    os.makedirs(config.cache_dir(), exist_ok=True)
    cache_path = os.path.join(config.cache_dir(), f"listed_expiries_{underlying}.json")
    cache = {} if refresh or not os.path.exists(cache_path) else json.load(open(cache_path))
    new = [d for d in option_days(underlying) if d.isoformat() not in cache]
    for i, d in enumerate(new, 1):
        cache[d.isoformat()] = _labels_on(d, underlying)
        if i % 200 == 0:
            print(f"    listed_expiries {underlying}: {i}/{len(new)} new days scanned", flush=True)
    if new:
        with open(cache_path, "w") as f:
            json.dump(cache, f)
    return {datetime.date.fromisoformat(d): [datetime.date.fromisoformat(x) for x in v]
            for d, v in sorted(cache.items())}
