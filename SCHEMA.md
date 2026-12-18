# Lake layout and schema

Everything sits under `NSEFO_LAKE_ROOT`. All files are parquet, one file per day.

```
<root>/
├── market_data_lake/                 primary 1-minute options
│   └── date=YYYY-MM-DD/
│       ├── NIFTY_<ddMonYYYY>_stocksrin.parquet
│       └── SENSEX_<ddMonYYYY>_stocksrin.parquet
├── market_data_lake_dhan_backfill/   options days the primary lake lacks (same layout)
├── market_data_lake_dhan_far_month/  NIFTY next-monthly series, for 45-DTE strategies (same layout)
├── market_data_lake_upstox_backfill/ far-OTM strikes staged by upstox-wide-strikes, before --merge
├── market_data_lake_backup_pre_upstox/ originals saved by the --merge step
├── indexes_data_lake/<SYMBOL>/1min/YYYY-MM-DD.parquet     NIFTY, SENSEX, INDIAVIX
├── futures_data_lake/<SYMBOL>/1min/YYYY-MM-DD.parquet     NIFTY_F1, NIFTY_F2, SENSEX_F1, SENSEX_F2
├── aux/                              end-of-day NSE files
│   ├── fo_bhavcopy/YYYY-MM-DD.parquet        (.none marks a day with no file: a holiday)
│   ├── participant_oi/YYYY-MM-DD.csv + participant_oi.csv
│   └── fii_cash_daily.csv
└── cache/                            derived, safe to delete (listed expiries, instrument lists)
```

The `stocksrin` suffix in option file names is a historical naming convention, kept so older
lakes stay readable.

## Timestamps

Stored timestamps are **naive UTC**: IST minus 5:30, so 09:15 IST is `03:45`. Each bar is
labelled with the minute it opens; a session runs 09:15–15:29 (375 bars). The readers
(`nsefo_lake.bars`, `nsefo_lake.options`) convert to IST for you.

## Options files

| column | type | meaning |
|---|---|---|
| timestamp | datetime64[ns] | bar open, naive UTC |
| symbol | string | `{UNDERLYING}{DD}{MMM}{YY}{STRIKE}{CE|PE}`, e.g. `NIFTY18JAN2419650CE` |
| open, high, low, close | float64 | premium |
| volume | int64 | contracts traded in the minute (units as the source reports them) |
| oi | int64 | open interest at the bar |
| iv | float64 | implied volatility, % (may be NaN) |
| delta, theta, vega | float64 | theta per calendar day, vega per 1 vol point (may be NaN) |
| underlying_price | float64 | spot index close for the minute |

One row per (symbol, timestamp), sorted by symbol then time. The symbol's date is the
contract's expiry as the exchange listed it on that day.

Which strikes a day holds depends on the source:

| source | strikes | expiries |
|---|---|---|
| `zerodha-daily` | every strike within 3% of the day's spot low/high | current, next, month-end |
| `dhan-backfill` | ATM±10 (current), ATM±3 (others), relative to spot each minute | current, next, month-end |
| `upstox-wide-strikes` | adds strikes out to ±900 points (default) | those already in the file |
| `dhan-far-month` | ATM±3 | next monthly |

Greeks: the Zerodha and Upstox APIs carry none and Dhan only `iv`. `fill-greeks` computes all
four with Black-Scholes (r = 6.5%) from close and spot, filling only empty cells.

## Index and futures files

| column | type | meaning |
|---|---|---|
| timestamp | datetime64[ns] | bar open, naive UTC |
| open, high, low, close | float64 | price |
| volume | int64 | 0 for indices |
| value | float64 | always 0.0 (kept for compatibility) |

`_F1` is the front-month future, `_F2` the next month. They roll to the next contract after
the front month expires.

## NSE bhavcopy (aux/fo_bhavcopy)

`date, kind (FUT|CE|PE), expiry, strike, open, high, low, close, settle, oi, chg_oi, volume`,
one row per listed contract. End-of-day values, known after the close.
