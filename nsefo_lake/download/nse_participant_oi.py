"""NSE participant-wise open interest (Client / DII / FII / Pro), one CSV per trading day, published
each evening: https://nsearchives.nseindia.com/content/nsccl/fao_participant_oi_DDMMYYYY.csv

Raw files go to <aux>/participant_oi/ and are combined into <aux>/participant_oi.csv (one row per
date and participant, contract counts). Days already on disk are skipped.
"""
import datetime
import glob
import io
import os
import time

import pandas as pd
import requests

from .. import config

URL = "https://nsearchives.nseindia.com/content/nsccl/fao_participant_oi_{:%d%m%Y}.csv"


def raw_dir():
    return os.path.join(config.aux_dir(), "participant_oi")


def combined_file():
    return os.path.join(config.aux_dir(), "participant_oi.csv")


def _parse(text, d):
    df = pd.read_csv(io.StringIO(text), skiprows=1)
    df.columns = [c.strip().lower().replace(" ", "_") for c in df.columns]
    df = df[df.client_type.astype(str).str.strip().isin(["Client", "DII", "FII", "Pro"])].copy()
    df["client_type"] = df.client_type.str.strip()
    df.insert(0, "date", d)
    return df


def download(start, end):
    os.makedirs(raw_dir(), exist_ok=True)
    s = requests.Session()
    s.headers["User-Agent"] = "Mozilla/5.0"
    d, got, missing = start, 0, 0
    while d <= end:
        path = os.path.join(raw_dir(), f"{d}.csv")
        if d.weekday() < 5 and not os.path.exists(path) and not os.path.exists(path + ".none"):
            r = s.get(URL.format(d), timeout=20)
            if r.status_code == 200 and "Client" in r.text:
                with open(path, "w") as f:
                    f.write(r.text)
                got += 1
            elif r.status_code == 404:
                open(path + ".none", "w").close()
                missing += 1
            else:
                print(f"  {d}: HTTP {r.status_code}, will retry next run")
            time.sleep(0.35)
        d += datetime.timedelta(days=1)
    print(f"  participant OI: {got} new day(s), {missing} without a file (holidays)")


def combine():
    frames = [_parse(open(p).read(), datetime.date.fromisoformat(os.path.basename(p)[:10]))
              for p in sorted(glob.glob(os.path.join(raw_dir(), "*.csv")))]
    if not frames:
        return
    df = pd.concat(frames, ignore_index=True)
    df.to_csv(combined_file(), index=False)
    print(f"  {df.date.nunique()} days, {df.date.min()} -> {df.date.max()} -> {combined_file()}")


def load():
    df = pd.read_csv(combined_file(), parse_dates=["date"])
    df["date"] = df.date.dt.date
    return df
