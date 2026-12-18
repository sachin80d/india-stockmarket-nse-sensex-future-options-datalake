"""Expiry calendars, built from data rather than kept by hand.

option_expiries(u)   the day each option series actually stopped trading. For NIFTY, from the NSE
                     bhavcopy where it has been downloaded (exact). Otherwise from the options
                     lake: a label counts when its last listed day falls 0-4 days before the label
                     (a holiday moves an expiry earlier), so a day missing from the lake can shift
                     one date. Labels still listed on the lake's last day are added as scheduled.
future_expiries()    NIFTY futures expiries from the NSE bhavcopy (needs `nse-bhavcopy` run).
exchange_expiries(u) what Upstox lists as expired + live contracts (needs UPSTOX_ACCESS_TOKEN);
                     validate_expiries() uses it to refuse a calendar date no contract expired on.
"""
import datetime
import glob
import os
import time

import pandas as pd

from . import options


def option_expiries(underlying="NIFTY"):
    out = set(_lake_option_expiries(underlying))
    files = _bhav_files(underlying) if underlying == "NIFTY" else []
    if files:
        lo = datetime.date.fromisoformat(os.path.basename(files[0])[:10])
        hi = datetime.date.fromisoformat(os.path.basename(files[-1])[:10])
        out = {e for e in out if not lo <= e <= hi} | set(bhav_option_expiries(underlying))
    return sorted(out)


def _lake_option_expiries(underlying):
    lx = options.listed_expiries(underlying)
    days = [d for d, v in lx.items() if v]
    if not days:
        return []
    last_day = days[-1]
    last_seen = {}
    for d in days:
        for e in lx[d]:
            last_seen[e] = d
    out = {ls for e, ls in last_seen.items() if e <= last_day and 0 <= (e - ls).days <= 4}
    out |= {e for e in lx[last_day] if e >= last_day}
    return sorted(out)


def _bhav_files(symbol="NIFTY"):
    from .download.nse_bhavcopy import raw_dir
    return sorted(glob.glob(os.path.join(raw_dir(symbol), "*.parquet")))


def future_expiries(symbol="NIFTY"):
    """Futures expiries: days a futures contract traded on its own expiry date, plus the
    expiries still listed in the latest bhavcopy."""
    files = _bhav_files(symbol)
    out = set()
    for f in files:
        d = datetime.date.fromisoformat(os.path.basename(f)[:10])
        b = pd.read_parquet(f, columns=["kind", "expiry"])
        fut = b[b.kind == "FUT"].expiry
        if (fut == d).any():
            out.add(d)
    if files:
        last = pd.read_parquet(files[-1], columns=["kind", "expiry"])
        out |= set(last[last.kind == "FUT"].expiry)
    return sorted(out)


def bhav_option_expiries(symbol="NIFTY"):
    """Option expiries from the NSE bhavcopy: days options traded on their own expiry date,
    plus every expiry listed in the latest file."""
    files = _bhav_files(symbol)
    out = set()
    for f in files:
        d = datetime.date.fromisoformat(os.path.basename(f)[:10])
        b = pd.read_parquet(f, columns=["kind", "expiry"])
        if (b[b.kind != "FUT"].expiry == d).any():
            out.add(d)
    if files:
        last = pd.read_parquet(files[-1], columns=["kind", "expiry"])
        out |= set(last[last.kind != "FUT"].expiry)
    return sorted(out)


# ── exchange check (Upstox) ──────────────────────────────────────────────────────────
_CACHE = {}
# Actual expiries missing from Upstox's expired list, each proven from contract data.
UPSTOX_GAPS = {
    # SENSEX 25-Oct-2024: Upstox lists no contracts, but the 25OCT24 series settled at intrinsic
    # that day (ATM time value 0.25% of spot at the close).
    "SENSEX": {"options": {datetime.date(2024, 10, 25)}, "futures": set()},
}


class InvalidExpiryError(ValueError):
    pass


def exchange_expiries(underlying, with_futures=True):
    """{'options': set, 'futures': set, 'coverage': (first, last) of the expired list}."""
    from .brokers.upstox import Upstox
    from . import underlyings
    key = (underlying, with_futures)
    if key in _CACHE:
        return _CACHE[key]
    api = Upstox()
    ikey = underlyings.get(underlying)["upstox_index_key"]
    expired = sorted(datetime.date.fromisoformat(x) for x in
                     api.get("/v2/expired-instruments/expiries", {"instrument_key": ikey}) or [])
    live = {datetime.date.fromisoformat(r["expiry"]) for r in api.get("/v2/option/contract", {"instrument_key": ikey}) or []}
    futures = set()
    if with_futures:
        for e in expired:
            if api.get("/v2/expired-instruments/future/contract", {"instrument_key": ikey, "expiry_date": str(e)}):
                futures.add(e)
            time.sleep(0.35)
    gaps = UPSTOX_GAPS.get(underlying, {})
    out = {"options": set(expired) | live | gaps.get("options", set()),
           "futures": futures | gaps.get("futures", set()),
           "coverage": (expired[0], expired[-1]) if expired else None}
    _CACHE[key] = out
    return out


def validate_expiries(underlying, dates):
    """Raise InvalidExpiryError if a date inside Upstox's coverage is not an actual expiry."""
    ex = exchange_expiries(underlying, with_futures=False)
    if not ex["coverage"]:
        return None
    lo, hi = ex["coverage"]
    bad = sorted(d for d in dates if lo <= d <= hi and d not in ex["options"])
    if bad:
        raise InvalidExpiryError(f"{underlying}: calendar dates no contract expired on: {', '.join(map(str, bad))}")
    return lo, datetime.date.today()


def backfill_calendar(underlying):
    """The calendar a backfill labels contracts with: the NSE bhavcopy for NIFTY (exact, every
    listed series); otherwise the exchange list from Upstox (Oct 2024 onward plus live series)
    joined with what the options lake shows for earlier dates."""
    if underlying == "NIFTY" and _bhav_files("NIFTY"):
        return bhav_option_expiries("NIFTY")
    lake = set(option_expiries(underlying))
    try:
        ex = exchange_expiries(underlying, with_futures=False)
    except Exception as e:
        print(f"WARNING: Upstox expiry list unavailable ({e}); using the options lake's own labels only")
        return sorted(lake)
    lo = ex["coverage"][0] if ex["coverage"] else datetime.date.max
    return sorted({e for e in lake if e < lo} | ex["options"])
