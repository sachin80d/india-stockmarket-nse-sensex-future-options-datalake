"""Backfill options days missing from the options lake (NIFTY or SENSEX) with Dhan's expired-options
rolling API, into the separate Dhan backfill lake (same layout; readers fall back to it for days the
primary lake lacks).

Dhan keys expired options by strike relative to spot (ATM, ATM+1, ...) and by expiry bucket, not
by contract. Each minute's row carries its real strike, and the bucket is turned into an expiry
date with the expiry calendar (`expiries.backfill_calendar`): WEEK/1 -> current expiry, WEEK/2 ->
next, MONTH/1 -> the month's last expiry. Coverage is ATM+-10 strikes for the current expiry and
ATM+-3 for the others; use `upstox-wide-strikes` afterwards for far strikes.

A wrong calendar date silently mislabels a whole series, so a day is refused (not written) when:
  * two buckets give one symbol different prices at the same minute (two contracts, one label);
  * one bucket's rows are a copy of another's under a different label;
  * the time to expiry implied by Dhan's own iv does not fit the label;
  * on an expiry day, the contract labelled with that day does not settle (ATM straddle at the
    close above SETTLE_MAX_PCT of spot).
"""
import datetime
import os
import time
from collections import defaultdict
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from .. import config, expiries, schema, underlyings
from ..brokers.dhan import Dhan

IST = ZoneInfo("Asia/Kolkata")
RATE_SLEEP_SEC = 0.5
SETTLE_MAX_PCT = 0.5
COLLISION_TOL = 0.05
COPY_SHARE = 0.85
IMPLIED_RATIO = (0.4, 3.0)
WINDOW_DAYS = 2            # Dhan rejects fromDate->toDate gaps over one day (DH-905)
CLUSTER_GAP_DAYS = 10

# (bucket, expiryFlag, expiryCode, strike offsets)
BUCKETS = [("CURRENT", "WEEK", 1, list(range(-10, 11))),
           ("NEXT", "WEEK", 2, list(range(-3, 4))),
           ("MONTH_END", "MONTH", 1, list(range(-3, 4)))]


def ist_naive(epoch):
    return datetime.datetime.fromtimestamp(epoch, tz=IST).replace(tzinfo=None)


def find_missing_dates(underlying, start, end):
    main, dhan = config.lake(config.OPTIONS), config.lake(config.DHAN_BACKFILL)
    out, d = [], start
    while d <= end:
        if (d.weekday() < 5 and not os.path.exists(schema.options_file(main, underlying, d))
                and not os.path.exists(schema.options_file(dhan, underlying, d))):
            out.append(d)
        d += datetime.timedelta(days=1)
    return out


def windows(dates, gap_days=CLUSTER_GAP_DAYS, max_span=WINDOW_DAYS):
    """Group dates into (start, end) request windows no longer than max_span days."""
    if not dates:
        return []
    clusters, c0, prev = [], dates[0], dates[0]
    for d in dates[1:]:
        if (d - prev).days > gap_days:
            clusters.append((c0, prev))
            c0 = d
        prev = d
    clusters.append((c0, prev))
    out = []
    for a, b in clusters:
        while a <= b:
            e = min(a + datetime.timedelta(days=max_span - 1), b)
            out.append((a, e))
            a = e + datetime.timedelta(days=1)
    return out


def expiries_for(calendar, d):
    """(current, next, month-end) expiries as of day d."""
    up = [e for e in calendar if e >= d]
    if not up:
        return None, None, None
    month = [e for e in up if (e.year, e.month) == (d.year, d.month)]
    return up[0], (up[1] if len(up) > 1 else None), (max(month) if month else None)


def _iv_implied_days(g):
    """Median calendar days to expiry that reproduce each row's close at Dhan's own iv (BS, r=0)."""
    from scipy.special import ndtr
    S, K, s = g.underlying_price.values, g._k.astype(float).values, g.iv.values / 100
    cp = np.where(g._t.values == "CE", 1, -1)
    lo, hi = np.full(len(g), 0.2 / 365), np.full(len(g), 400 / 365)
    for _ in range(40):
        T = (lo + hi) / 2
        v = s * np.sqrt(T)
        d1 = (np.log(S / K) + 0.5 * v * v) / v
        up = cp * (S * ndtr(cp * d1) - K * ndtr(cp * (d1 - v))) < g.close.values
        lo, hi = np.where(up, T, lo), np.where(up, hi, T)
    return float(np.median((lo + hi) / 2)) * 365


def label_problems(df, underlying, day, strike_step):
    """Reasons this day's rows must not be written (empty list = OK). df has a 'bucket' column."""
    problems = []
    dup = df[df.duplicated(["symbol", "timestamp"], keep=False)]
    if not dup.empty:
        spread = dup.groupby(["symbol", "timestamp"]).agg(n=("bucket", "nunique"), lo=("close", "min"),
                                                          hi=("close", "max"))
        clash = spread[(spread.n > 1) & (spread.hi - spread.lo > COLLISION_TOL)]
        if not clash.empty:
            syms = sorted({s for s, _ in clash.index})[:5]
            problems.append(f"{len(clash)} symbol-minutes where two buckets disagree under one label "
                            f"(e.g. {', '.join(syms)})")
    m = df.symbol.str.extract(r"^[A-Z]+?(\d{2}[A-Z]{3}\d{2})(\d+)(CE|PE)$")
    px = df.assign(_lab=m[0], _k=m[1], _t=m[2])[df.close > 1].dropna(subset=["_lab"])
    for (ba, la), a in px.groupby(["bucket", "_lab"]):
        for (bb, lb), b in px.groupby(["bucket", "_lab"]):
            if la == lb or ba == bb or len(a) < 50:
                continue
            j = a.merge(b, on=["timestamp", "_k", "_t"], suffixes=("", "_o"))
            share = (j.close == j.close_o).sum() / len(a)
            if share >= COPY_SHARE:
                problems.append(f"{ba} rows labelled {la} copy {bb} rows labelled {lb} ({share:.0%} identical)")
    near = px[(px._k.astype(float) / px.underlying_price - 1).abs() < 0.01]
    near = near[(near.iv > 1) & (near.underlying_price > 0) & near.timestamp.dt.hour.between(4, 9)]
    for lab, g in near.groupby("_lab"):
        label_days = (datetime.datetime.strptime(lab, "%d%b%y").date() - day).days + 0.6
        if len(g) < 100 or label_days < 3:
            continue
        ratio = _iv_implied_days(g) / label_days
        if not IMPLIED_RATIO[0] <= ratio <= IMPLIED_RATIO[1]:
            problems.append(f"rows labelled {lab} price like {ratio * label_days:.0f} days to expiry, "
                            f"not {label_days:.0f}")
    last = df[df.timestamp >= df.timestamp.max() - pd.Timedelta(minutes=3)]
    spot = last.underlying_price.dropna()
    spot = spot[spot > 1000].median()
    if spot == spot:
        atm = round(spot / strike_step) * strike_step
        close = last.sort_values("timestamp").groupby("symbol").close.last()
        ce = close.get(schema.option_symbol(underlying, day, atm, "CE"))
        pe = close.get(schema.option_symbol(underlying, day, atm, "PE"))
        if ce is not None and pe is not None and 100 * (ce + pe) / spot > SETTLE_MAX_PCT:
            problems.append(f"today's expiry does not settle (ATM straddle {ce + pe:.1f} = "
                            f"{100 * (ce + pe) / spot:.2f}% of spot)")
    return problems


def run(underlying, start, end, max_offset=None, validate_calendar=True):
    """max_offset limits every bucket to ATM-n..ATM+n (fewer calls, for a quick test)."""
    underlying = underlying.upper()
    u = underlyings.get(underlying)
    missing = find_missing_dates(underlying, start, end)
    if not missing:
        print(f"{underlying}: no missing options days between {start} and {end}")
        return []
    needed = set(missing)
    wins = windows(missing)
    print(f"{underlying}: {len(missing)} missing weekday(s) {missing[0]} .. {missing[-1]}, {len(wins)} window(s)")
    calendar = expiries.backfill_calendar(underlying)
    if validate_calendar and underlying != "NIFTY":     # NIFTY's calendar is the exchange's own bhavcopy
        try:
            expiries.validate_expiries(underlying, [e for e in calendar
                                                    if start <= e <= end + datetime.timedelta(days=70)])
        except expiries.InvalidExpiryError:
            raise
        except Exception as e:
            print(f"WARNING: calendar not checked against the exchange ({e})")
    api = Dhan()
    rows = defaultdict(list)
    for w0, w1 in wins:
        print(f"\n=== window {w0} -> {w1} ===")
        for bucket, flag, code, offsets in BUCKETS:
            if max_offset is not None:
                offsets = [o for o in offsets if abs(o) <= max_offset]
            n = 0
            for off in offsets:
                for opt, typ in (("CALL", "CE"), ("PUT", "PE")):
                    d = api.rolling_option(u["dhan_segment"], u["dhan_security_id"], flag, code, off, opt, w0, w1)
                    time.sleep(RATE_SLEEP_SEC)
                    if not d or not d.get("timestamp"):
                        continue
                    strikes, spots, ivs, ois = d.get("strike", []), d.get("spot", []), d.get("iv", []), d.get("oi", [])
                    for i, ts in enumerate(d["timestamp"]):
                        t = ist_naive(ts)
                        if t.date() not in needed:
                            continue
                        cur, nxt, month = expiries_for(calendar, t.date())
                        exp = {"CURRENT": cur, "NEXT": nxt, "MONTH_END": month}[bucket]
                        if exp is None or i >= len(strikes) or strikes[i] is None:
                            continue
                        rows[t.date()].append({
                            "timestamp": t - schema.IST_OFFSET, "bucket": bucket,
                            "symbol": schema.option_symbol(underlying, exp, strikes[i], typ),
                            "open": d["open"][i], "high": d["high"][i], "low": d["low"][i], "close": d["close"][i],
                            "volume": d["volume"][i], "oi": ois[i] if i < len(ois) else 0,
                            "iv": ivs[i] if i < len(ivs) else None, "delta": None, "theta": None, "vega": None,
                            "underlying_price": spots[i] if i < len(spots) else None})
                        n += 1
            print(f"   {bucket}: {n} rows")
    written, refused = [], []
    for day in sorted(rows):
        df = pd.DataFrame(rows[day])
        df["timestamp"] = pd.to_datetime(df["timestamp"])
        problems = label_problems(df, underlying, day, u["strike_step"])
        if problems:
            refused.append(day)
            print(f"  REFUSED {day}: " + "; ".join(problems))
            continue
        out = schema.option_frame(df)
        path = schema.options_file(config.lake(config.DHAN_BACKFILL), underlying, day)
        schema.write_parquet(out, path)
        written.append(day)
        print(f"  wrote {len(out)} rows, {out['symbol'].nunique()} symbols -> {path}")
    print(f"\nDone: {len(written)} day(s) written, {len(missing) - len(written) - len(refused)} without data "
          f"(holidays?), {len(refused)} refused")
    return written
