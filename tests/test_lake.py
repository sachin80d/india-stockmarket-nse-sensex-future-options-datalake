"""Unit tests on a small synthetic lake (no network, no broker credentials)."""
import datetime as dt

import numpy as np
import pandas as pd
import pytest

from nsefo_lake import bars, config, expiries, greeks, options, schema
from nsefo_lake.download import dhan_backfill


@pytest.fixture
def lake(tmp_path, monkeypatch):
    monkeypatch.setenv("NSEFO_LAKE_ROOT", str(tmp_path))
    return tmp_path


def _options_day(underlying, day, labels, strikes=(25000, 25050), spot=25020.0):
    rows = []
    for minute in range(3):
        ts = dt.datetime.combine(day, dt.time(3, 45)) + dt.timedelta(minutes=minute)
        for e in labels:
            for k in strikes:
                for t in ("CE", "PE"):
                    rows.append({"timestamp": ts, "symbol": schema.option_symbol(underlying, e, k, t),
                                 "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0 + minute,
                                 "volume": 10, "oi": 1000, "iv": None, "delta": None, "theta": None,
                                 "vega": None, "underlying_price": spot})
    return schema.option_frame(rows)


def _bars_day(day, n=3):
    ts = [dt.datetime.combine(day, dt.time(3, 45)) + dt.timedelta(minutes=i) for i in range(n)]
    return pd.DataFrame({"timestamp": pd.to_datetime(ts).astype("datetime64[ns]"), "open": 1.0, "high": 2.0,
                         "low": 0.5, "close": 1.5, "volume": np.int64(0), "value": 0.0})


def test_symbol_and_paths():
    assert schema.option_symbol("NIFTY", dt.date(2024, 1, 18), 19650.0, "CE") == "NIFTY18JAN2419650CE"
    assert schema.options_file("/l", "SENSEX", dt.date(2026, 8, 7)).endswith(
        "date=2026-08-07/SENSEX_07Aug2026_stocksrin.parquet")
    assert schema.to_lake_time(dt.datetime(2026, 1, 1, 9, 15)) == dt.datetime(2026, 1, 1, 3, 45)


def test_bars_roundtrip_ist_index(lake):
    d = dt.date(2026, 1, 5)
    schema.write_parquet(_bars_day(d), schema.bar_file(config.lake(config.INDEXES), "NIFTY", d))
    df = bars.load_bars("NIFTY", d, d)
    assert list(df.columns) == ["Open", "High", "Low", "Close", "Volume"]
    assert df.index[0] == pd.Timestamp("2026-01-05 09:15") and df.index.name == "Date"
    assert bars.lake_for("NIFTY_F1") == config.lake(config.FUTURES)


def test_options_routing_and_load_day(lake):
    d1, d2, e = dt.date(2026, 1, 5), dt.date(2026, 1, 6), dt.date(2026, 1, 8)
    schema.write_parquet(_options_day("NIFTY", d1, [e]), schema.options_file(config.lake(config.OPTIONS), "NIFTY", d1))
    schema.write_parquet(_options_day("NIFTY", d2, [e]),
                         schema.options_file(config.lake(config.DHAN_BACKFILL), "NIFTY", d2))
    schema.write_parquet(_options_day("SENSEX", d1, [e], strikes=(80000,)),
                         schema.options_file(config.lake(config.OPTIONS), "SENSEX", d1))
    assert options.options_lake_for_date(d1) == config.lake(config.OPTIONS)
    assert options.options_lake_for_date(d2) == config.lake(config.DHAN_BACKFILL)     # fallback
    by_sym, df = options.load_day(d1)
    assert df.symbol.str.startswith("NIFTY").all() and len(by_sym) == 4             # SENSEX file not mixed in
    assert df.index[0] == pd.Timestamp("2026-01-05 09:15")
    _, one = options.load_day(d1, timestamp=pd.Timestamp("2026-01-05 09:16"))
    assert set(one.index) == {pd.Timestamp("2026-01-05 09:16")}
    _, ce = options.load_day(d1, user_filters=[("symbol", "==", "NIFTY08JAN2625000CE")])
    assert ce.symbol.unique().tolist() == ["NIFTY08JAN2625000CE"]
    missing, empty = options.load_day(dt.date(2026, 1, 7))
    assert missing == {} and empty.empty


def test_listed_and_option_expiries(lake):
    # weekly 08-Jan listed until 07-Jan (a holiday moved it a day earlier); 15-Jan still live
    days = [dt.date(2026, 1, 5), dt.date(2026, 1, 6), dt.date(2026, 1, 7), dt.date(2026, 1, 9)]
    for d in days:
        labels = [x for x in (dt.date(2026, 1, 8), dt.date(2026, 1, 15)) if x >= d]
        if d == dt.date(2026, 1, 7):
            labels = [dt.date(2026, 1, 8), dt.date(2026, 1, 15)]
        schema.write_parquet(_options_day("NIFTY", d, labels), schema.options_file(config.lake(config.OPTIONS), "NIFTY", d))
    lx = options.listed_expiries("NIFTY")
    assert lx[dt.date(2026, 1, 9)] == [dt.date(2026, 1, 15)]
    assert expiries.option_expiries("NIFTY") == [dt.date(2026, 1, 7), dt.date(2026, 1, 15)]


def test_greeks_recover_iv_and_fill_only_empty(lake):
    d, e = dt.date(2026, 1, 5), dt.date(2026, 1, 29)
    df = _options_day("NIFTY", d, [e], strikes=(25000,), spot=25000.0)
    df.loc[df.symbol.str.endswith("CE"), "close"] = 400.0
    df.loc[df.symbol.str.endswith("PE"), "close"] = 300.0
    df.loc[0, "iv"] = 99.0                                   # an existing value must survive
    path = schema.options_file(config.lake(config.OPTIONS), "NIFTY", d)
    schema.write_parquet(df, path)
    greeks.fill_day("NIFTY", d)
    out = pd.read_parquet(path)
    assert out.loc[0, "iv"] == 99.0
    rest = out.iloc[1:]
    assert rest.iv.between(5, 40).all()
    assert rest[rest.symbol.str.endswith("CE")].delta.between(0.4, 0.7).all()
    assert rest[rest.symbol.str.endswith("PE")].delta.between(-0.6, -0.3).all()
    assert list(out.dtypes) == list(df.dtypes)


def test_dhan_windows_and_expiries_for():
    d = [dt.date(2026, 1, 5), dt.date(2026, 1, 6), dt.date(2026, 1, 7), dt.date(2026, 3, 2)]
    assert dhan_backfill.windows(d) == [(d[0], d[1]), (d[2], d[2]), (d[3], d[3])]
    cal = [dt.date(2026, 1, 8), dt.date(2026, 1, 15), dt.date(2026, 1, 27), dt.date(2026, 2, 5)]
    assert dhan_backfill.expiries_for(cal, dt.date(2026, 1, 9)) == (cal[1], cal[2], cal[2])


def test_option_frame_dedup_and_types():
    t = dt.datetime(2026, 1, 5, 3, 45)
    row = {"timestamp": t, "symbol": "NIFTY08JAN2625000CE", "open": 1, "high": 1, "low": 1, "close": 1,
           "volume": None, "oi": 5.0, "iv": None, "delta": None, "theta": None, "vega": None, "underlying_price": 1}
    df = schema.option_frame([row, dict(row, close=2)])
    assert len(df) == 1 and df.close.iloc[0] == 1.0
    assert df.volume.dtype == "int64" and df.oi.dtype == "int64" and df.iv.dtype == "float64"
