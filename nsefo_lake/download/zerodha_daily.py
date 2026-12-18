"""Daily 1-minute download from Zerodha Kite, for NIFTY or SENSEX:

  * options: every strike within --band-pct (default 3%) of the day's spot low/high, for the
    current, next and month-end expiries        -> options lake
  * the spot index (+ INDIAVIX for NIFTY)       -> indexes lake
  * front and next month futures (_F1 / _F2)    -> futures lake

Run it after the close (15:30 IST); a run during the session writes a partial day. With no
--start-date it starts at the first day this month whose options file is missing, so a daily run
re-downloads only today and a run after a few missed days catches up.

Limits of Kite's API: its instrument list holds only live contracts, so a past day whose weekly
has expired can't be fetched under its own expiry labels (use `dhan-backfill`), and an expired
futures contract is gone for good. Every run saves the day's instrument list under
<cache>/instruments/ in case a token is needed later.
"""
import datetime
import os
import time

import pandas as pd

from .. import config, schema, underlyings
from ..brokers import zerodha

MARKET_OPEN = datetime.time(9, 15)
MARKET_CLOSE = datetime.time(15, 30)
RATE_SLEEP_SEC = 0.35
DEFAULT_BAND_PCT = 0.03


def all_symbols(underlying):
    u = underlyings.get(underlying)
    syms = ["OPTIONS", underlying, f"{underlying}_F1", f"{underlying}_F2"]
    if u["vix_symbol"]:
        syms.insert(2, u["vix_symbol"])
    return syms


def find_start_date(underlying, end_date):
    """First day (scanning back from end_date) whose options file is missing, not before the 1st."""
    month_start = end_date.replace(day=1)
    start, d = end_date, end_date - datetime.timedelta(days=1)
    while d >= month_start and not os.path.exists(schema.options_file(config.lake(config.OPTIONS), underlying, d)):
        start = d
        d -= datetime.timedelta(days=1)
    return max(start, month_start)


def target_expiries(option_instruments, day):
    expiries = sorted({r["expiry"] for r in option_instruments if r["expiry"] and r["expiry"] >= day})
    if not expiries:
        return []
    month_end = [e for e in expiries if (e.year, e.month) == (day.year, day.month)]
    return sorted({e for e in (expiries[0], expiries[1] if len(expiries) > 1 else None,
                               max(month_end) if month_end else None) if e})


def option_instruments(instruments, underlying):
    """Kite's tradingsymbol scheme differs between weeklies and monthlies, so the lake symbol is
    rebuilt from expiry / strike / type."""
    u = underlyings.get(underlying)
    return [{"tradingsymbol": r["tradingsymbol"], "instrument_token": int(r["instrument_token"]),
             "expiry": r["expiry"], "strike": float(r["strike"]), "instrument_type": r["instrument_type"],
             "symbol": schema.option_symbol(underlying, r["expiry"], float(r["strike"]), r["instrument_type"])}
            for r in instruments
            if r.get("name") == underlying and r.get("segment") == u["kite_options_segment"]]


def front_futures(instruments, underlying, day):
    fut = sorted((r for r in instruments if r.get("name") == underlying and r.get("instrument_type") == "FUT"
                  and r.get("expiry") and r["expiry"] >= day), key=lambda r: r["expiry"])
    return (fut[0] if fut else None), (fut[1] if len(fut) > 1 else None)


def write_bars(candles, lake_dir, symbol, day):
    if not candles:
        print(f"   no candles for {symbol}, nothing written")
        return
    df = pd.DataFrame([{"timestamp": schema.to_lake_time(c["date"]), "open": c["open"], "high": c["high"],
                        "low": c["low"], "close": c["close"], "volume": c["volume"], "value": 0.0}
                       for c in candles], columns=schema.BAR_COLUMNS)
    df["timestamp"] = pd.to_datetime(df["timestamp"]).astype("datetime64[ns]")
    df["volume"] = df["volume"].astype("int64")
    df["value"] = df["value"].astype("float64")
    path = schema.bar_file(lake_dir, symbol, day)
    schema.write_parquet(df, path)
    print(f"   wrote {len(df)} rows -> {path}")


def download_day(k, underlying, day, band_pct, instruments, opt_instruments, symbols):
    u = underlyings.get(underlying)
    print(f"\n=== {underlying} {day} ===")
    from_dt = datetime.datetime.combine(day, MARKET_OPEN)
    to_dt = min(datetime.datetime.combine(day, MARKET_CLOSE), datetime.datetime.now())
    if to_dt <= from_dt:
        print(f"   no session data yet for {day}")
        return
    idx, fut = config.lake(config.INDEXES), config.lake(config.FUTURES)

    spot, spot_close = [], pd.Series(dtype=float)
    if underlying in symbols or "OPTIONS" in symbols:
        spot = zerodha.minute_candles(k, u["kite_spot_token"], from_dt, to_dt)
        time.sleep(RATE_SLEEP_SEC)
        if not spot:
            print(f"   no {underlying} spot data for {day} (holiday?)")
        else:
            spot_close = pd.Series({schema.to_lake_time(c["date"]): c["close"] for c in spot}).sort_index()
        if underlying in symbols:
            write_bars(spot, idx, underlying, day)

    if u["vix_symbol"] and u["vix_symbol"] in symbols:
        write_bars(zerodha.minute_candles(k, u["kite_vix_token"], from_dt, to_dt), idx, u["vix_symbol"], day)
        time.sleep(RATE_SLEEP_SEC)

    f1, f2 = f"{underlying}_F1", f"{underlying}_F2"
    if f1 in symbols or f2 in symbols:
        cur, nxt = front_futures(instruments, underlying, day)
        for sym, inst in ((f1, cur), (f2, nxt)):
            if sym in symbols and inst:
                print(f"   {sym} = {inst['tradingsymbol']} (expiry {inst['expiry']})")
                write_bars(zerodha.minute_candles(k, int(inst["instrument_token"]), from_dt, to_dt), fut, sym, day)
                time.sleep(RATE_SLEEP_SEC)

    if "OPTIONS" not in symbols or not spot:
        return
    exps = target_expiries(opt_instruments, day)
    if not exps:
        print(f"   no upcoming {underlying} expiries listed for {day}")
        return
    lo = min(c["low"] for c in spot) * (1 - band_pct)
    hi = max(c["high"] for c in spot) * (1 + band_pct)
    selected = sorted((r for r in opt_instruments if r["expiry"] in exps and r["instrument_type"] in ("CE", "PE")
                       and lo <= r["strike"] <= hi), key=lambda r: (r["expiry"], r["strike"], r["instrument_type"]))
    print(f"   expiries {exps}; strikes {lo:.0f}..{hi:.0f} -> {len(selected)} contracts")
    rows = []
    for i, inst in enumerate(selected, 1):
        candles = zerodha.minute_candles(k, inst["instrument_token"], from_dt, to_dt, oi=True)
        print(f"   [{i}/{len(selected)}] {inst['symbol']}: {len(candles)} candles")
        for c in candles:
            ts = schema.to_lake_time(c["date"])
            rows.append({"timestamp": ts, "symbol": inst["symbol"], "open": c["open"], "high": c["high"],
                         "low": c["low"], "close": c["close"], "volume": c["volume"], "oi": c.get("oi", 0),
                         "iv": None, "delta": None, "theta": None, "vega": None,
                         "underlying_price": spot_close.iloc[spot_close.index.get_indexer([ts], method="nearest")[0]]})
        time.sleep(RATE_SLEEP_SEC)
    if not rows:
        print("   no option candles downloaded")
        return
    df = schema.option_frame(rows)
    path = schema.options_file(config.lake(config.OPTIONS), underlying, day)
    schema.write_parquet(df, path)
    print(f"   wrote {len(df)} rows, {df['symbol'].nunique()} symbols -> {path}")


def save_instrument_snapshot(exchange, instruments):
    if not instruments:
        return
    d = os.path.join(config.cache_dir(), "instruments")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, f"{exchange.lower()}_instruments_{datetime.date.today()}.csv")
    if not os.path.exists(path):
        pd.DataFrame(instruments).to_csv(path, index=False)


def run(underlying="NIFTY", start_date=None, end_date=None, band_pct=DEFAULT_BAND_PCT, symbols=None,
        contracts_limit=None):
    """contracts_limit keeps only the N option contracts nearest the day's open (for a quick test)."""
    underlying = underlying.upper()
    end_date = end_date or datetime.date.today()
    start_date = start_date or find_start_date(underlying, end_date)
    symbols = set(symbols or all_symbols(underlying))
    bad = symbols - set(all_symbols(underlying))
    if bad:
        raise ValueError(f"unknown symbols {sorted(bad)}; valid: {all_symbols(underlying)}")
    k = zerodha.kite()
    instruments, opts = [], []
    if symbols & {"OPTIONS", f"{underlying}_F1", f"{underlying}_F2"}:
        exchange = underlyings.get(underlying)["kite_options_exchange"]
        instruments = k.instruments(exchange)
        save_instrument_snapshot(exchange, instruments)
        opts = option_instruments(instruments, underlying)
    days = [start_date + datetime.timedelta(days=i) for i in range((end_date - start_date).days + 1)]
    days = [d for d in days if d.weekday() < 5]
    print(f"{underlying}: {sorted(symbols)}; {start_date} -> {end_date} ({len(days)} weekdays)")
    for d in days:
        o = opts
        if contracts_limit:
            first = zerodha.minute_candles(k, underlyings.get(underlying)["kite_spot_token"],
                                           datetime.datetime.combine(d, MARKET_OPEN),
                                           datetime.datetime.combine(d, MARKET_OPEN) + datetime.timedelta(minutes=1))
            if first:
                ref, exps = first[0]["open"], target_expiries(opts, d)[:1]
                o = sorted((r for r in opts if r["expiry"] in exps), key=lambda r: abs(r["strike"] - ref))[:contracts_limit]
        try:
            download_day(k, underlying, d, band_pct, instruments, o, symbols)
        except Exception as e:
            print(f"   {d} failed: {e}; continuing")
