# india-stockmarket-nse-historic-sensex-future-options-datalake

Build and read a **1-minute HISTORIC NIFTY and SENSEX data lake** (Python package `nsefo_lake`, command `nsefo-lake`): spot indices, India VIX, front and
next month futures, and option chains. The downloaders cover Zerodha, Dhan, Upstox and NSE's
public end-of-day files. Data is stored as one parquet file per day (layout in
[SCHEMA.md](SCHEMA.md)), and small readers give it back as pandas frames in IST.

This repository holds **code only, no market data**. Exchange and broker terms do not allow
data to be redistributed, so you download your own with your own API access.

## Install

```bash
git clone https://github.com/sachin80d/india-stockmarket-nse-sensex-future-options-datalake
cd india-stockmarket-nse-sensex-future-options-datalake
python -m venv .venv && . .venv/bin/activate
pip install -e ".[zerodha,test]"
cp .env.example .env        # fill in what you have, then:
set -a; . ./.env; set +a
nsefo-lake info             # where the lake is and what it holds
```

## What each command needs

| command | writes | needs |
|---|---|---|
| `nsefo-lake zerodha-daily` | options, spot, VIX, futures for one day or more | Kite Connect + historical data add-on |
| `nsefo-lake dhan-backfill` | options days the lake is missing (expired contracts) | Dhan Data APIs |
| `nsefo-lake dhan-far-month` | NIFTY next-monthly options | Dhan Data APIs, `nse-bhavcopy` first |
| `nsefo-lake upstox-wide-strikes` | far-OTM strikes for days already in the lake | Upstox (Plus plan for expired contracts) |
| `nsefo-lake nse-bhavcopy` | NSE F&O end-of-day file (every contract, OI, settle) | nothing (public) |
| `nsefo-lake nse-participant-oi` | client / DII / FII / pro open interest | nothing (public) |
| `nsefo-lake fii-cash` | FII cash-market net flows (about the last 30 sessions) | nothing (public) |
| `nsefo-lake fill-greeks` | iv / delta / theta / vega where a file has none | nothing |
| `nsefo-lake expiries` | prints the expiry calendar the data implies | the lake / bhavcopy |

Every command takes `-h`. Typical use:

```bash
# every trading day, after 15:30 IST
nsefo-lake zerodha-daily
nsefo-lake zerodha-daily --underlying SENSEX
nsefo-lake nse-bhavcopy && nsefo-lake nse-participant-oi && nsefo-lake fii-cash
nsefo-lake fill-greeks --start-date 2026-12-17 --end-date 2026-12-17

# building history
nsefo-lake nse-bhavcopy --start-date 2021-01-01
nsefo-lake dhan-backfill --start-date 2021-01-01 --end-date 2021-12-31
nsefo-lake upstox-wide-strikes --start-date 2021-01-01 --end-date 2021-12-31 --plan   # then without --plan, then --merge
```

## Reading the lake

```python
from datetime import date
from nsefo_lake.bars import load_bars
from nsefo_lake import options, expiries

nifty = load_bars("NIFTY", "2024-01-01", "2024-12-31", session_only=True)   # IST index, OHLCV
by_symbol, chain = options.load_day(date(2024, 6, 3))                         # one day's NIFTY options
lx = options.listed_expiries("NIFTY")                                         # {day: expiries listed}
cal = expiries.option_expiries("NIFTY")                                       # actual expiry days
```

## Things worth knowing

- **Zerodha lists only live contracts.** A past day whose weekly has expired can't be
  downloaded from Kite under its own labels, and an expired futures contract is gone for
  good (Dhan's historical endpoint returns nothing for it either). Run `zerodha-daily` every
  day, and use `dhan-backfill` for older option days.
- **Dhan's expired-options API is keyed by strike relative to spot**, not by contract. The
  backfill labels each minute with its expiry from the calendar (the NSE bhavcopy for NIFTY,
  Upstox's exchange list for SENSEX). It refuses to write a day whose labels look wrong: two
  contracts under one name, a series copied under another label, implied time to expiry that
  doesn't fit the label, or an expiry that doesn't settle. Coverage is ATM±10 strikes for the
  current expiry and ATM±3 for the others.
- **Dhan's API quirks were found by testing:** `expiryCode` is 1-based, windows are at most
  one day, and responses sometimes include another index's rows (these are dropped).
- **Greeks.** No source gives a full historical set. `fill-greeks` computes Black-Scholes
  values from each minute's price. They are close to brokers' live values but not identical:
  median difference about 0.5 vol points for iv and 0.015 for delta.
- **FII cash flows.** The free sources serve only recent sessions. Run `fii-cash` daily to build
  history, or merge a series you already have into the CSV.
- **One price, several vendors.** Zerodha, Dhan and Upstox build 1-minute bars from ticks
  slightly differently. The same minute can differ by a few paise between sources.

## Tests

```bash
pytest -q        # synthetic lake; no network, no credentials
```

## License

MIT. See [LICENSE](LICENSE). Not affiliated with NSE, BSE, Zerodha, Dhan, Upstox or
Moneycontrol. Use of their APIs and data is subject to their own terms.
