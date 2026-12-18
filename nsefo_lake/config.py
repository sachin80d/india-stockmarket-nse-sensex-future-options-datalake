"""Where the lake lives. Every path is read from the environment when it is used, so a test
or a script can point the package at another lake by setting a variable first.

NSEFO_LAKE_ROOT   the lake root (default ~/nse_fo_lake); every folder below sits inside it
NSEFO_AUX_DIR     end-of-day NSE files: bhavcopy, participant OI (default <root>/aux)
NSEFO_FII_FILE    FII cash-market net flows CSV (default <aux>/fii_cash_daily.csv)
NSEFO_CACHE_DIR   derived caches such as listed expiries (default <root>/cache)
"""
import os

OPTIONS = "market_data_lake"                          # primary 1-minute options lake
INDEXES = "indexes_data_lake"                         # spot indices + INDIAVIX
FUTURES = "futures_data_lake"                         # continuous front / next month futures
DHAN_BACKFILL = "market_data_lake_dhan_backfill"      # options days the primary lake lacks
UPSTOX_BACKFILL = "market_data_lake_upstox_backfill"  # far-OTM strikes, staged before --merge
UPSTOX_BACKUP = "market_data_lake_backup_pre_upstox"  # originals kept by the Upstox merge
DHAN_FAR_MONTH = "market_data_lake_dhan_far_month"    # next monthly series, for 45-DTE strategies


def _path(var, default):
    return os.path.expanduser(os.getenv(var) or default)


def lake_root():
    return _path("NSEFO_LAKE_ROOT", "~/nse_fo_lake")


def lake(name):
    """Absolute path of one of the lake folders named above."""
    return os.path.join(lake_root(), name)


def aux_dir():
    return _path("NSEFO_AUX_DIR", os.path.join(lake_root(), "aux"))


def fii_file():
    return _path("NSEFO_FII_FILE", os.path.join(aux_dir(), "fii_cash_daily.csv"))


def cache_dir():
    return _path("NSEFO_CACHE_DIR", os.path.join(lake_root(), "cache"))
