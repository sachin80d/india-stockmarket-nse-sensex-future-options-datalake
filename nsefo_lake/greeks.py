"""Black-Scholes iv / delta / theta / vega from each minute's option close and spot, in the lake's
units: iv in %, theta per calendar day, vega per 1 vol point. Expiry is taken at 15:30 IST.

fill_day() fills only the cells that are empty (NaN): values already in a file, for example
from a broker's own feed, are never overwritten.
"""
import datetime as dt
import math
import os

import numpy as np
import pandas as pd

from . import options, schema

RISK_FREE = 0.065


def add_greeks(df, expiry):
    """df: close, underlying_price, strike, type ('CE'/'PE'), timestamp (naive UTC).
    Sets iv, delta, theta, vega (NaN where the price leaves no time value to solve)."""
    from scipy.special import ndtr

    def npdf(x):
        return np.exp(-0.5 * x * x) / math.sqrt(2 * math.pi)

    exp_utc = pd.Timestamp(dt.datetime.combine(expiry, dt.time(10, 0)))      # 15:30 IST
    T = ((exp_utc - pd.to_datetime(df["timestamp"])).dt.total_seconds() / (365.0 * 86400)).to_numpy()
    S, K, C = (df[c].to_numpy(float) for c in ("underlying_price", "strike", "close"))
    call = (df["type"] == "CE").to_numpy()
    r = RISK_FREE
    disc = np.exp(-r * np.clip(T, 0, None))
    intrinsic = np.where(call, np.maximum(S - K * disc, 0), np.maximum(K * disc - S, 0))
    ok = (T > 1e-6) & (S > 0) & (C > intrinsic + 0.05) & np.isfinite(C)

    def price(v):
        sq = np.sqrt(T) * v
        d1 = (np.log(S / K) + (r + 0.5 * v * v) * T) / sq
        d2 = d1 - sq
        return np.where(call, S * ndtr(d1) - K * disc * ndtr(d2), K * disc * ndtr(-d2) - S * ndtr(-d1))

    lo, hi = np.full(len(C), 1e-3), np.full(len(C), 5.0)
    with np.errstate(all="ignore"):
        for _ in range(60):                        # bisection: robust for deep OTM wings
            mid = 0.5 * (lo + hi)
            above = price(mid) > C
            hi, lo = np.where(above, mid, hi), np.where(above, lo, mid)
        v = 0.5 * (lo + hi)
        sq = np.sqrt(T) * v
        d1 = (np.log(S / K) + (r + 0.5 * v * v) * T) / sq
        d2 = d1 - sq
        delta = np.where(call, ndtr(d1), ndtr(d1) - 1)
        vega = S * npdf(d1) * np.sqrt(T) / 100.0
        theta = (-(S * npdf(d1) * v) / (2 * np.sqrt(T))
                 - np.where(call, r * K * disc * ndtr(d2), -r * K * disc * ndtr(-d2))) / 365.0
    ok &= (v > 1.5e-3) & (v < 4.99)
    df["iv"], df["delta"] = np.where(ok, v * 100, np.nan), np.where(ok, delta, np.nan)
    df["theta"], df["vega"] = np.where(ok, theta, np.nan), np.where(ok, vega, np.nan)
    return df


def fill_frame(df, underlying):
    """Return df with empty iv/delta/theta/vega cells filled; rows are unchanged otherwise."""
    m = df["symbol"].str.extract(rf"^{underlying}(\d\d[A-Z]{{3}}\d\d)(\d+)(CE|PE)$")
    need = df[["iv", "delta", "theta", "vega"]].isna().any(axis=1) & m[0].notna() & df["underlying_price"].notna()
    if not need.any():
        return df, 0
    x = df.loc[need, ["timestamp", "close", "underlying_price"]].copy()
    x["strike"], x["type"], x["_lab"] = m.loc[need, 1].astype(float), m.loc[need, 2], m.loc[need, 0]
    parts = [add_greeks(g.copy(), dt.datetime.strptime(lab, "%d%b%y").date()) for lab, g in x.groupby("_lab")]
    calc = pd.concat(parts)
    out = df.copy()
    for c in ("iv", "delta", "theta", "vega"):
        out.loc[calc.index, c] = out.loc[calc.index, c].fillna(calc[c])
    return out, int(need.sum())


def fill_day(underlying, day, lake=None):
    path = schema.options_file(lake, underlying, day) if lake else options.options_file_for_date(day, underlying)
    if not os.path.exists(path):
        return 0
    df = pd.read_parquet(path)
    out, n = fill_frame(df, underlying)
    if n:
        schema.write_parquet(out.astype(df.dtypes.to_dict()), path)
    return n


def fill(underlying, start, end, lake=None):
    d, total = start, 0
    while d <= end:
        if d.weekday() < 5:
            n = fill_day(underlying, d, lake)
            if n:
                print(f"  {underlying} {d}: greeks computed for {n} rows")
            total += n
        d += dt.timedelta(days=1)
    print(f"Done: {total} rows filled")
