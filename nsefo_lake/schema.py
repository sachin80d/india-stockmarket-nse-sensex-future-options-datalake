"""Lake layout and column schemas. See SCHEMA.md for the full description.

Timestamps in every lake file are naive UTC: IST minus 5:30, so 09:15 IST is stored as 03:45.
Each bar is labelled with the minute it opens.
"""
import datetime
import os

import pandas as pd

# options: <lake>/date=YYYY-MM-DD/<UNDERLYING>_<ddMonYYYY>_stocksrin.parquet
OPTION_COLUMNS = ["timestamp", "symbol", "open", "high", "low", "close", "volume", "oi",
                  "iv", "delta", "theta", "vega", "underlying_price"]
# index / futures: <lake>/<SYMBOL>/1min/YYYY-MM-DD.parquet ('value' is always 0.0)
BAR_COLUMNS = ["timestamp", "open", "high", "low", "close", "volume", "value"]

IST_OFFSET = datetime.timedelta(hours=5, minutes=30)


def to_lake_time(ist_dt):
    """Naive (or IST-aware) IST datetime -> the lake's naive-UTC timestamp."""
    return ist_dt.replace(tzinfo=None) - IST_OFFSET


def option_symbol(underlying, expiry, strike, option_type):
    """{UNDERLYING}{DD}{MMM}{YY}{STRIKE}{CE|PE}, e.g. NIFTY18JAN2419650CE."""
    return f"{underlying}{expiry.strftime('%d%b%y').upper()}{int(strike)}{option_type}"


def options_file(lake_dir, underlying, day):
    return os.path.join(lake_dir, f"date={day:%Y-%m-%d}", f"{underlying}_{day:%d%b%Y}_stocksrin.parquet")


def bar_file(lake_dir, symbol, day):
    return os.path.join(lake_dir, symbol, "1min", f"{day:%Y-%m-%d}.parquet")


def option_frame(rows):
    """Rows (dicts with OPTION_COLUMNS) -> a frame with the lake's dtypes, sorted, one row per
    (symbol, timestamp) (the first wins)."""
    df = pd.DataFrame(rows, columns=OPTION_COLUMNS) if not isinstance(rows, pd.DataFrame) else rows[OPTION_COLUMNS].copy()
    df = df.drop_duplicates(subset=["symbol", "timestamp"], keep="first")
    df["timestamp"] = pd.to_datetime(df["timestamp"]).astype("datetime64[ns]")
    for c in ("volume", "oi"):
        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0).astype("int64")
    for c in ("open", "high", "low", "close", "iv", "delta", "theta", "vega", "underlying_price"):
        df[c] = pd.to_numeric(df[c], errors="coerce").astype("float64")
    return df.sort_values(["symbol", "timestamp"]).reset_index(drop=True)


def write_parquet(df, path):
    """Write atomically: a crash never leaves a half-written day file."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    df.to_parquet(tmp, index=False)
    os.replace(tmp, path)
