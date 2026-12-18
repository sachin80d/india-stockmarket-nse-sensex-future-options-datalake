"""Dhan: DHAN_CLIENT_ID + DHAN_ACCESS_TOKEN (needs the Data APIs subscription).

Expired-options rolling API (https://dhanhq.co/docs/v2/expired-options-data/), as found by
testing, not as documented:
  * expiryCode is 1-based: WEEK/1 = current weekly, WEEK/2 = next weekly, MONTH/1 = current
    monthly, MONTH/2 = next monthly (code 0 is rejected).
  * strikes are relative to spot: ATM-10..ATM+10 for the current expiry, ATM-3..ATM+3 for the
    others; outside that range the call returns 200 with empty arrays.
  * toDate may be at most one day after fromDate (wider windows fail with DH-905); a call with
    toDate = fromDate + 1 returns both sessions.
  * responses sometimes carry another index's rows (BANKNIFTY / FINNIFTY spot and strikes);
    drop rows whose spot is far from the day's median.
"""
import random
import time

import requests

from . import env

BASE_URL = "https://api.dhan.co"


class DhanError(RuntimeError):
    pass


class Dhan:
    def __init__(self):
        self.s = requests.Session()
        self.s.headers.update({"access-token": env("DHAN_ACCESS_TOKEN"), "client-id": env("DHAN_CLIENT_ID"),
                               "Content-Type": "application/json", "Accept": "application/json"})

    def post(self, endpoint, payload, retries=3):
        for attempt in range(retries):
            r = self.s.post(BASE_URL + endpoint, json=payload, timeout=30)
            if r.status_code == 200:
                return r.json()
            if r.status_code == 429 and attempt < retries - 1:
                time.sleep(1.5 * (attempt + 1) + random.uniform(0.1, 0.8))
                continue
            if r.status_code in (401, 403):
                raise DhanError(f"HTTP {r.status_code}: {r.text[:300]} -- check DHAN_ACCESS_TOKEN and the "
                                f"Data APIs subscription")
            print(f"   POST {endpoint} -> HTTP {r.status_code}: {r.text[:200]}")
            return {}
        return {}

    def rolling_option(self, exchange_segment, security_id, expiry_flag, expiry_code, offset, opt_type,
                       from_date, to_date):
        """One (expiry bucket, strike offset, CALL|PUT) series as Dhan's column dict, or None."""
        payload = {
            "exchangeSegment": exchange_segment, "interval": "1",
            "securityId": security_id, "instrument": "OPTIDX",
            "expiryFlag": expiry_flag, "expiryCode": expiry_code,
            "strike": "ATM" if offset == 0 else f"ATM{offset:+d}", "drvOptionType": opt_type,
            "requiredData": ["open", "high", "low", "close", "volume", "oi", "iv", "strike", "spot"],
            "fromDate": from_date.isoformat(), "toDate": to_date.isoformat(),
        }
        resp = self.post("/v2/charts/rollingoption", payload)
        return (resp.get("data") or {}).get("ce" if opt_type == "CALL" else "pe")
