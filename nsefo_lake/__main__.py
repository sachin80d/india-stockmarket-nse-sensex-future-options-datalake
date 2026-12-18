"""nsefo-lake command line. Run `nsefo-lake <command> -h` for each command's options."""
import argparse
import datetime
import os

from . import config


def _date(s):
    return datetime.date.fromisoformat(s)


def _yesterday():
    return datetime.date.today() - datetime.timedelta(days=1)


def cmd_info(a):
    from . import bars, options
    print(f"lake root : {config.lake_root()}\naux dir   : {config.aux_dir()}\ncache dir : {config.cache_dir()}")
    for name in (config.OPTIONS, config.DHAN_BACKFILL, config.DHAN_FAR_MONTH, config.UPSTOX_BACKFILL):
        print(f"{name:34s} {'present' if os.path.isdir(config.lake(name)) else 'missing'}")
    for u in ("NIFTY", "SENSEX"):
        days = options.option_days(u)
        print(f"{u} options: {len(days)} days" + (f", {days[0]} -> {days[-1]}" if days else ""))
    for s in ("NIFTY", "INDIAVIX", "SENSEX", "NIFTY_F1", "NIFTY_F2", "SENSEX_F1", "SENSEX_F2"):
        days = bars.available_days(s)
        print(f"{s:10s} 1-min bars: {len(days)} days" + (f", {days[0]} -> {days[-1]}" if days else ""))


def cmd_zerodha(a):
    from .download import zerodha_daily
    zerodha_daily.run(a.underlying, a.start_date, a.end_date, a.band_pct,
                      {s.strip().upper() for s in a.symbols.split(",")} if a.symbols else None, a.contracts_limit)


def cmd_dhan(a):
    from .download import dhan_backfill
    dhan_backfill.run(a.underlying, a.start_date, a.end_date, a.max_offset)


def cmd_far_month(a):
    from .download import dhan_far_month
    if a.weekend:
        dhan_far_month.weekend()
    elif a.current:
        dhan_far_month.current(a.start_date, a.end_date)
    else:
        dhan_far_month.main(a.start_date, a.end_date, a.max_offset)


def cmd_upstox(a):
    from .download import upstox_wide_strikes as w
    if a.merge:
        w.merge(a.underlying, a.start_date, a.end_date)
    else:
        w.run(a.underlying, a.start_date, a.end_date, a.band, a.plan, a.fill_partial, a.contracts_limit)


def cmd_bhavcopy(a):
    from .download import nse_bhavcopy
    nse_bhavcopy.download(a.start_date, a.end_date, a.symbol)


def cmd_participant_oi(a):
    from .download import nse_participant_oi
    nse_participant_oi.download(a.start_date, a.end_date)
    nse_participant_oi.combine()


def cmd_fii(a):
    from .download import fii_cash
    fii_cash.refresh()


def cmd_fill_greeks(a):
    from . import greeks
    greeks.fill(a.underlying, a.start_date, a.end_date)


def cmd_expiries(a):
    from . import expiries
    ex = expiries.future_expiries() if a.futures else expiries.option_expiries(a.underlying)
    ex = [e for e in ex if (not a.start_date or e >= a.start_date) and (not a.end_date or e <= a.end_date)]
    print("\n".join(map(str, ex)))


def main(argv=None):
    p = argparse.ArgumentParser(prog="nsefo-lake", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, fn, help_, dates=True, need_dates=False, underlying=True):
        s = sub.add_parser(name, help=help_)
        s.set_defaults(fn=fn)
        if underlying:
            s.add_argument("--underlying", default="NIFTY", choices=["NIFTY", "SENSEX"])
        if dates:
            s.add_argument("--start-date", type=_date, required=need_dates)
            s.add_argument("--end-date", type=_date, required=need_dates)
        return s

    add("info", cmd_info, "show configured paths and what the lake holds", dates=False, underlying=False)
    s = add("zerodha-daily", cmd_zerodha, "daily options / spot / futures download from Zerodha (run after 15:30)")
    s.add_argument("--band-pct", type=float, default=0.03)
    s.add_argument("--symbols", help="subset, e.g. NIFTY,INDIAVIX (default: OPTIONS + spot + VIX + F1 + F2)")
    s.add_argument("--contracts-limit", type=int, help="only the N option contracts nearest the open (testing)")
    s = add("dhan-backfill", cmd_dhan, "fill options days the lake is missing, from Dhan", need_dates=True)
    s.add_argument("--max-offset", type=int, help="only ATM-n..ATM+n strikes (testing)")
    s = add("dhan-far-month", cmd_far_month, "NIFTY next-monthly options from Dhan (needs nse-bhavcopy)",
            underlying=False)
    s.add_argument("--weekend", action="store_true", help="special weekend sessions")
    s.add_argument("--current", action="store_true", help="current monthly where the options lake lacks it")
    s.add_argument("--max-offset", type=int, help="only ATM-n..ATM+n strikes (testing)")
    s = add("upstox-wide-strikes", cmd_upstox, "add far-OTM strikes from Upstox (staged, then --merge)",
            need_dates=True)
    s.add_argument("--band", type=int, default=900, help="points beyond the day's low/high (default 900)")
    s.add_argument("--plan", action="store_true", help="list what is missing; no API calls")
    s.add_argument("--fill-partial", action="store_true", help="also refetch strikes with a partial session")
    s.add_argument("--merge", action="store_true", help="fold staged rows into the options lake")
    s.add_argument("--contracts-limit", type=int, help="only the first N planned contracts (testing)")
    s = add("nse-bhavcopy", cmd_bhavcopy, "NSE F&O end-of-day bhavcopy", underlying=False)
    s.add_argument("--symbol", default="NIFTY")
    add("nse-participant-oi", cmd_participant_oi, "NSE participant-wise OI", underlying=False)
    add("fii-cash", cmd_fii, "FII cash-market net flows (recent sessions)", dates=False, underlying=False)
    add("fill-greeks", cmd_fill_greeks, "compute iv/delta/theta/vega where a file has none (never overwrites)",
        need_dates=True)
    s = add("expiries", cmd_expiries, "print the expiry calendar the lake implies")
    s.add_argument("--futures", action="store_true", help="NIFTY futures expiries (from the bhavcopy)")

    a = p.parse_args(argv)
    if a.cmd in ("nse-bhavcopy", "nse-participant-oi", "dhan-far-month"):
        a.start_date = a.start_date or datetime.date(2021, 6, 1)
        a.end_date = a.end_date or _yesterday()
    if a.cmd == "dhan-far-month" and a.current and not (a.start_date and a.end_date):
        p.error("--current needs --start-date and --end-date")
    a.fn(a)


if __name__ == "__main__":
    main()
