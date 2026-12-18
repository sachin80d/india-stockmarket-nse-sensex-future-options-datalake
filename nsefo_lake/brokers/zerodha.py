"""Zerodha Kite Connect: KITE_API_KEY + KITE_ACCESS_TOKEN (needs the historical-data add-on)."""
import datetime
import time

from . import env


def kite():
    from kiteconnect import KiteConnect
    k = KiteConnect(api_key=env("KITE_API_KEY"))
    k.set_access_token(env("KITE_ACCESS_TOKEN"))
    return k


SESSION_END = datetime.time(15, 30)


def minute_candles(k, instrument_token, from_dt, to_dt, oi=False):
    """1-minute session candles, 09:15-15:29 (IST-aware 'date'; Kite also returns a 15:30 bar for
    derivatives, which the lake does not keep). One retry, then [] so one bad contract never stops a day."""
    for attempt in range(2):
        try:
            return [c for c in k.historical_data(instrument_token, from_dt, to_dt, "minute", oi=oi)
                    if c["date"].time() < SESSION_END]
        except Exception as e:
            if attempt:
                print(f"   historical_data failed twice for token {instrument_token}: {e}. Skipping.")
                return []
            print(f"   historical_data failed for token {instrument_token}: {e}. Retrying once...")
            time.sleep(2)
