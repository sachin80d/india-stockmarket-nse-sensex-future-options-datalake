"""NIFTY next-monthly options (Dhan MONTH/2, ATM-3..ATM+3, 1-minute) into the far-month lake, for
45-DTE monthly strategies: the options lake holds the nearest weeklies and the current monthly only.

Labels come from the NSE bhavcopy (run `nse-bhavcopy` for the range first): MONTH/2 is the second
monthly expiry still listed that day. Each day's last prices are compared with the bhavcopy close
and the median gap is printed. Rows of another index that Dhan sometimes mixes in are dropped.

    main(start, end)     next monthly, every bhavcopy day in the range not yet written
    weekend()            special weekend sessions (Budget days, DR drills): current + next monthly,
                         ATM-10..ATM+10, labelled from the previous session's bhavcopy
    current(start, end)  current monthly (MONTH/1, ATM-10..ATM+10) for days whose options file
                         does not list it, appended to that day's far-month file
"""
import datetime
import os
import time
from collections import defaultdict

import numpy as np
import pandas as pd

from .. import bars, config, options, schema
from ..brokers.dhan import Dhan
from .dhan_backfill import ist_naive
from .nse_bhavcopy import load_day

OFFSETS = range(-3, 4)
RATE_SLEEP_SEC = 0.5


def path(d):
    return schema.options_file(config.lake(config.DHAN_FAR_MONTH), "NIFTY", d)


def monthlies(bh, d):
    exps = sorted(set(e for e in bh[bh.kind != "FUT"].expiry if e >= d))
    return sorted({max(e for e in exps if (e.year, e.month) == ym) for ym in {(e.year, e.month) for e in exps}})


def next_monthly(bh, d):
    m = monthlies(bh, d)
    return m[1] if len(m) > 1 else None


def windows(days):
    out, i = [], 0
    while i < len(days):
        if i + 1 < len(days) and (days[i + 1] - days[i]).days == 1:
            out.append((days[i], days[i + 1]))
            i += 2
        else:
            out.append((days[i], days[i]))
            i += 1
    return out


def drop_other_underlyings(df):
    med = df.underlying_price.median()
    return df[(df.underlying_price / med - 1).abs() < 0.1]


def to_rows(data, label, typ):
    out = []
    for i, ts in enumerate(data["timestamp"]):
        if data["strike"][i] is None:
            continue
        out.append({
            "timestamp": ist_naive(ts) - schema.IST_OFFSET,
            "symbol": schema.option_symbol("NIFTY", label, data["strike"][i], typ),
            "open": data["open"][i], "high": data["high"][i], "low": data["low"][i], "close": data["close"][i],
            "volume": data["volume"][i], "oi": data["oi"][i] if i < len(data.get("oi") or []) else 0,
            "iv": data["iv"][i] if i < len(data.get("iv") or []) else None,
            "delta": None, "theta": None, "vega": None,
            "underlying_price": data["spot"][i] if i < len(data.get("spot") or []) else None})
    return out


def _session(r):
    return (r["timestamp"] + schema.IST_OFFSET).date()


def main(start, end, max_offset=None):
    offsets = [o for o in OFFSETS if max_offset is None or abs(o) <= max_offset]
    bhav = {}
    d = start
    while d <= end:
        b = load_day(d) if d.weekday() < 5 else None
        if b is not None:
            bhav[d] = b
        d += datetime.timedelta(days=1)
    days = [d for d in sorted(bhav) if not os.path.exists(path(d))]
    print(f"{len(days)} session(s) to fetch, {start} -> {end}")
    if not days:
        return []
    api, written = Dhan(), []
    for w0, w1 in windows(days):
        label = {d: next_monthly(bhav[d], d) for d in (w0, w1)}
        rows = defaultdict(list)
        for off in offsets:
            for opt, typ in (("CALL", "CE"), ("PUT", "PE")):
                data = api.rolling_option("NSE_FNO", 13, "MONTH", 2, off, opt, w0, w0 + datetime.timedelta(days=1))
                time.sleep(RATE_SLEEP_SEC)
                if not data or not data.get("timestamp"):
                    continue
                for day, lab in label.items():
                    if lab:
                        rows[day] += [r for r in to_rows(data, lab, typ) if _session(r) == day]
        for d in sorted({w0, w1}):
            if not rows[d]:
                print(f"{d} no rows (next monthly {label[d]})")
                continue
            df = schema.option_frame(drop_other_underlyings(pd.DataFrame(rows[d])))
            last = df.groupby("symbol").close.last()
            b = bhav[d]
            b = b[(b.kind != "FUT") & (b.expiry == label[d])]
            ref = {schema.option_symbol("NIFTY", label[d], k, t): c for k, t, c in zip(b.strike, b.kind, b.close)}
            gap = np.median([abs(v - ref[s]) / ref[s] for s, v in last.items() if s in ref and ref[s] > 0] or [np.nan])
            schema.write_parquet(df, path(d))
            written.append(d)
            print(f"{d} {label[d]} {df.symbol.nunique()} symbols {len(df)} rows, median |last - bhav close| {gap:.1%}")
    return written


def fetch_day(api, d, code, label, offsets):
    rows = []
    for off in offsets:
        for opt, typ in (("CALL", "CE"), ("PUT", "PE")):
            data = api.rolling_option("NSE_FNO", 13, "MONTH", code, off, opt, d, d)
            time.sleep(RATE_SLEEP_SEC)
            if data and data.get("timestamp"):
                rows += [r for r in to_rows(data, label, typ) if _session(r) == d]
    return rows


def weekend():
    spot = bars.load_bars("NIFTY")
    api = Dhan()
    for d in sorted({t.date() for t in spot.index if t.weekday() >= 5}):
        if os.path.exists(path(d)):
            continue
        prev = d - datetime.timedelta(days=1)
        while load_day(prev) is None:
            prev -= datetime.timedelta(days=1)
        labels = monthlies(load_day(prev), d)[:2]
        rows = []
        for code, label in enumerate(labels, 1):
            rows += fetch_day(api, d, code, label, range(-10, 11))
        if not rows:
            print(f"{d} weekend: no rows")
            continue
        df = schema.option_frame(drop_other_underlyings(pd.DataFrame(rows)))
        schema.write_parquet(df, path(d))
        print(f"{d} weekend {labels} {df.symbol.nunique()} symbols {len(df)} rows")


def current(start, end):
    lx = options.listed_expiries("NIFTY")
    api = Dhan()
    d = start
    while d <= end:
        b = load_day(d) if d.weekday() < 5 else None
        if b is not None:
            cur = monthlies(b, d)[0]
            if not [x for x in lx.get(d, []) if abs((x - cur).days) <= 7]:
                rows = fetch_day(api, d, 1, cur, range(-10, 11))
                if rows:
                    df = drop_other_underlyings(pd.DataFrame(rows))
                    if os.path.exists(path(d)):
                        df = pd.concat([pd.read_parquet(path(d)), df])
                    schema.write_parquet(schema.option_frame(df), path(d))
                print(f"{d} current monthly {cur}: {len(rows)} rows")
        d += datetime.timedelta(days=1)
