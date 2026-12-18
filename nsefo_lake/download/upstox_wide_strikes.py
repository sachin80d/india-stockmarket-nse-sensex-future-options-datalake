"""Add far-OTM strikes missing from the options lake, from Upstox (every listed strike, expired
contracts included: Expired Instruments API, Upstox Plus plan).

Dhan-backfilled days hold only ATM+-10 strikes for the current expiry and ATM+-3 for the others;
strategies with far hedges need more. Per trading day:
  1. read the day's options file and the spot minute bars;
  2. for each expiry already in the file, list the strikes within [day low - band, day high + band]
     that the file lacks (fewer than MIN_BARS minute bars);
  3. download those contracts' 1-minute candles (one call per contract per window, not per day);
  4. compute iv / delta / theta / vega with Black-Scholes from each minute's close and spot
     (lake units: iv in %, theta per calendar day, vega per vol point) and write ONLY the added
     rows to the Upstox staging lake.

Nothing in the lakes the readers use changes until merge(): it checks each staged file (schema,
no duplicate (symbol, timestamp), no overlap with the original), backs the original up, and
rewrites it as original + added rows (original rows always win).
"""
import datetime as dt
import gzip
import io
import json
import math
import os
import shutil

import pandas as pd
import requests

from .. import config, options, schema, underlyings
from ..greeks import add_greeks
from ..brokers.upstox import Upstox, UpstoxError

MIN_BARS = 30
PARTIAL_FRACTION = 0.95
WINDOW_DAYS = 28


def staged_file(underlying, day):
    return schema.options_file(config.lake(config.UPSTOX_BACKFILL), underlying, day)


def parse_symbols(sym, underlying):
    m = sym.str.extract(rf"^{underlying}(\d\d[A-Z]{{3}}\d\d)(\d+)(CE|PE)$")
    return pd.DataFrame({"expiry": pd.to_datetime(m[0], format="%d%b%y", errors="coerce").dt.date,
                         "strike": pd.to_numeric(m[1], errors="coerce"), "type": m[2]})


def spot_minutes(underlying, day):
    from .. import bars
    s = bars.load_day_raw(underlying, day)
    if s is None:
        return None
    s = s[["timestamp", "close", "high", "low"]].copy()
    s["timestamp"] = pd.to_datetime(s["timestamp"]).astype("datetime64[ns]")
    return s.set_index("timestamp")


def _bad_labels(underlying, labels):
    """Labels that are not actual exchange expiries (a shifted label): such a file mixes contracts
    under wrong names, so nothing may be added to it until it is relabelled."""
    from ..expiries import exchange_expiries
    ex = exchange_expiries(underlying, with_futures=False)
    if not ex["coverage"]:
        return []
    lo = ex["coverage"][0]
    return sorted(e for e in set(labels) if lo <= e < dt.date.today() and e not in ex["options"])


def plan_day(underlying, day, band, partial=False):
    """({expiry: [(strike, type), ...]} still missing, spot frame, reason skipped or None)."""
    f = options.options_file_for_date(day, underlying)
    if not os.path.exists(f):
        return None, None, "no options file"
    spot = spot_minutes(underlying, day)
    if spot is None or spot.empty:
        return None, None, "no spot bars"
    step = underlyings.get(underlying)["strike_step"]
    x = pd.read_parquet(f, columns=["symbol", "timestamp"])
    p = parse_symbols(x["symbol"], underlying).dropna()
    bad = _bad_labels(underlying, p["expiry"].unique())
    if bad:
        return None, None, f"labels {', '.join(map(str, bad))} are not exchange expiries -- relabel first"
    need = MIN_BARS
    if partial:
        uf = staged_file(underlying, day)
        if os.path.exists(uf):
            x = pd.concat([x, pd.read_parquet(uf, columns=["symbol", "timestamp"])]).drop_duplicates()
        need = int(PARTIAL_FRACTION * len(spot))
    have = parse_symbols(x["symbol"], underlying).dropna().groupby(["expiry", "strike", "type"]).size()
    have = {k for k, n in have.items() if n >= need}
    lo = math.floor((spot["low"].min() - band) / step) * step
    hi = math.ceil((spot["high"].max() + band) / step) * step
    out = {}
    for e in sorted(p["expiry"].unique()):
        if e < day:
            continue
        miss = [(k, t) for k in range(int(lo), int(hi) + 1, step) for t in ("CE", "PE") if (e, float(k), t) not in have]
        if miss:
            out[e] = miss
    return out, spot, None


def contracts(api, underlying, expiry):
    """{(strike, 'CE'|'PE'): instrument_key} for one expiry (cached under <cache>/upstox/)."""
    u = underlyings.get(underlying)
    d = os.path.join(config.cache_dir(), "upstox")
    os.makedirs(d, exist_ok=True)
    cache = os.path.join(d, f"{underlying.lower()}_contracts_{expiry}.json")
    if os.path.exists(cache):
        rows = json.load(open(cache))
    else:
        if expiry < dt.date.today():
            rows = api.get("/v2/expired-instruments/option/contract",
                           {"instrument_key": u["upstox_index_key"], "expiry_date": f"{expiry}"}) or []
            rows = [{"k": r["instrument_key"], "strike": r["strike_price"], "type": r["instrument_type"]} for r in rows]
        else:
            raw = requests.get(u["upstox_instruments"], timeout=120).content
            rows = []
            for r in json.load(io.TextIOWrapper(gzip.GzipFile(fileobj=io.BytesIO(raw)))):
                if (r.get("segment") == u["upstox_fo_segment"] and r.get("underlying_key") == u["upstox_index_key"]
                        and r.get("instrument_type") in ("CE", "PE")):
                    e = (dt.datetime.fromtimestamp(int(r["expiry"]) / 1000).date()
                         if isinstance(r.get("expiry"), (int, float)) else pd.Timestamp(r["expiry"]).date())
                    if e == expiry:
                        rows.append({"k": r["instrument_key"], "strike": r["strike_price"], "type": r["instrument_type"]})
        if rows:
            with open(cache, "w") as f:
                json.dump(rows, f)
    return {(float(r["strike"]), r["type"]): r["k"] for r in rows}


def candles(api, key, expired, d0, d1):
    """1-minute candles d0..d1 (inclusive) with a naive-UTC 'timestamp'."""
    frames, a = [], d0
    while a <= d1:
        b = min(a + dt.timedelta(days=WINDOW_DAYS - 1), d1)
        k = requests.utils.quote(key, safe="")
        p = (f"/v2/expired-instruments/historical-candle/{k}/1minute/{b}/{a}" if expired
             else f"/v3/historical-candle/{k}/minutes/1/{b}/{a}")
        c = (api.get(p) or {}).get("candles") or []
        if c:
            frames.append(pd.DataFrame([row[:7] for row in c], columns=["ts", "open", "high", "low", "close", "volume", "oi"]))
        a = b + dt.timedelta(days=1)
    if not frames:
        return pd.DataFrame()
    df = pd.concat(frames, ignore_index=True)
    df["timestamp"] = pd.to_datetime(df.pop("ts"), utc=True).dt.tz_localize(None).astype("datetime64[ns]")
    return df


def trading_days(a, b):
    d = a
    while d <= b:
        if d.weekday() < 5:
            yield d
        d += dt.timedelta(days=1)


def run(underlying, start, end, band=900, plan_only=False, partial=False, contracts_limit=None):
    """contracts_limit downloads only the first N planned contracts (for a quick test)."""
    underlying = underlying.upper()
    plans, spots = {}, {}
    for day in trading_days(start, end):
        if os.path.exists(staged_file(underlying, day)) and not plan_only and not partial:
            continue
        p, s, why = plan_day(underlying, day, band, partial)
        if why:
            if why != "no options file":
                print(f"{day}: skipped ({why})")
            continue
        if p:
            plans[day], spots[day] = p, s
    need = {}
    for day, p in plans.items():
        for e, miss in p.items():
            for k, t in miss:
                need.setdefault((e, float(k), t), []).append(day)
    print(f"{underlying}: {len(plans)} day(s) with missing strikes, {len(need)} contract(s) (band +-{band})")
    for e in sorted({k[0] for k in need}):
        print(f"  expiry {e}: {sum(1 for k in need if k[0] == e)} contracts")
    if plan_only or not need:
        return []
    if contracts_limit:
        need = dict(sorted(need.items())[:contracts_limit])
    api = Upstox()
    added = {d: [] for d in plans}
    unlisted = 0
    for e in sorted({k[0] for k in need}):
        try:
            cmap = contracts(api, underlying, e)
        except UpstoxError as err:
            print(f"expiry {e}: contract list failed ({err}) -- skipped")
            continue
        for (_, strike, typ) in sorted(k for k in need if k[0] == e):
            ik = cmap.get((strike, typ))
            if not ik:
                unlisted += 1
                continue
            days = need[(e, strike, typ)]
            try:
                c = candles(api, ik, e < dt.date.today(), min(days), max(days))
            except UpstoxError as err:
                print(f"  {schema.option_symbol(underlying, e, strike, typ)}: {err}")
                continue
            if c.empty:
                continue
            ist = c["timestamp"] + schema.IST_OFFSET
            c = c[ist.dt.strftime("%H:%M").between("09:15", "15:29")].copy()
            c["day"] = (c["timestamp"] + schema.IST_OFFSET).dt.date
            for day in days:
                z = c[c["day"] == day].drop(columns="day")
                if not z.empty:
                    added[day].append(z.assign(symbol=schema.option_symbol(underlying, e, strike, typ),
                                               strike=strike, type=typ))
        print(f"  expiry {e} done, {api.calls} calls", flush=True)
    written = []
    for day, parts in sorted(added.items()):
        if not parts:
            continue
        df = pd.concat(parts, ignore_index=True)
        df["underlying_price"] = df["timestamp"].map(spots[day]["close"])
        df = pd.concat([add_greeks(g.copy(), pd.to_datetime(e, format="%d%b%y").date())
                        for e, g in df.groupby(df["symbol"].str[len(underlying):len(underlying) + 7])],
                       ignore_index=True)
        out = staged_file(underlying, day)
        if partial and os.path.exists(out):
            df = pd.concat([pd.read_parquet(out), df[schema.OPTION_COLUMNS]], ignore_index=True)
        df = schema.option_frame(df)
        schema.write_parquet(df, out)
        written.append(day)
        print(f"{day}: +{len(df)} rows, {df['symbol'].nunique()} contracts -> {out}")
    print(f"\nDone: {len(written)} day file(s) staged; {api.calls} API calls; {unlisted} contract(s) not listed.")
    print("Review, then run with --merge to add them to the options lake.")
    return written


def merge(underlying, start, end):
    underlying = underlying.upper()
    done = 0
    for day in trading_days(start, end):
        add_f = staged_file(underlying, day)
        if not os.path.exists(add_f):
            continue
        orig_f = options.options_file_for_date(day, underlying)
        orig = pd.read_parquet(orig_f)
        bad = _bad_labels(underlying, parse_symbols(orig["symbol"], underlying).dropna()["expiry"].unique())
        if bad:
            print(f"{day}: NOT merged -- labels {', '.join(map(str, bad))} are not exchange expiries")
            continue
        add = pd.read_parquet(add_f)
        if list(add.columns) != schema.OPTION_COLUMNS or add.duplicated(["symbol", "timestamp"]).any():
            print(f"{day}: staged file has unexpected columns or duplicate rows -- skipped")
            continue
        key = set(orig["symbol"] + "|" + orig["timestamp"].astype(str))
        add = add[~(add["symbol"] + "|" + add["timestamp"].astype(str)).isin(key)]
        if add.empty:
            continue
        lake_dir = os.path.dirname(os.path.dirname(orig_f))
        bak = os.path.join(config.lake(config.UPSTOX_BACKUP), os.path.basename(lake_dir), f"date={day:%Y-%m-%d}")
        os.makedirs(bak, exist_ok=True)
        if not os.path.exists(os.path.join(bak, os.path.basename(orig_f))):
            shutil.copy2(orig_f, bak)
        add = add.reindex(columns=list(orig.columns)).astype(orig.dtypes.to_dict())
        out = pd.concat([orig, add], ignore_index=True).sort_values(["symbol", "timestamp"]).reset_index(drop=True)
        schema.write_parquet(out, orig_f)
        done += 1
        print(f"{day}: {len(orig)} -> {len(out)} rows (+{add['symbol'].nunique()} contracts)")
    print(f"Merged {done} day(s); originals backed up under {config.lake(config.UPSTOX_BACKUP)}")
