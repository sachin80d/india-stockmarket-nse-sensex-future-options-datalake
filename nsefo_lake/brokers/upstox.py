"""Upstox: UPSTOX_ACCESS_TOKEN. The Expired Instruments APIs need a login token on the Upstox
Plus plan; an Analytics Token covers live historical candles and contract lists only."""
import time

import requests

from . import env

BASE = "https://api.upstox.com"
CALL_SPACING_SEC = 0.95   # <= ~1,900 calls / 30 min (standard limit 2,000 / 30 min)


class UpstoxError(RuntimeError):
    pass


class Upstox:
    def __init__(self):
        self.token = env("UPSTOX_ACCESS_TOKEN")
        self.s = requests.Session()
        self._last = 0.0
        self.calls = 0

    def get(self, path, params=None):
        last = "no attempt"
        for attempt in range(6):
            wait = CALL_SPACING_SEC - (time.time() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.time()
            self.calls += 1
            try:
                r = self.s.get(BASE + path, params=params, timeout=60,
                               headers={"Authorization": f"Bearer {self.token}", "Accept": "application/json"})
            except requests.RequestException as e:
                last = f"network error: {e}"
                time.sleep(5 * (attempt + 1))
                continue
            if r.status_code == 429:
                last = "HTTP 429 rate limit"
                time.sleep(30 * (attempt + 1))
                continue
            try:
                body = r.json()
            except ValueError:
                body = {}
            if r.status_code == 200:
                return body.get("data")
            errs = body.get("errors") or []
            msg = "; ".join(f"{e.get('errorCode')}: {e.get('message')}" for e in errs if isinstance(e, dict))
            raise UpstoxError(f"HTTP {r.status_code}: {msg or r.text[:300]}")
        raise UpstoxError(last)
