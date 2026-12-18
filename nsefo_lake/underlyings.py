"""Per-underlying identifiers for each data source."""

UNDERLYINGS = {
    "NIFTY": {
        "strike_step": 50,
        "vix_symbol": "INDIAVIX",          # SENSEX has no published volatility index
        # Zerodha
        "kite_spot_token": 256265,         # "NIFTY 50" in kite.instruments("NSE")
        "kite_vix_token": 264969,
        "kite_options_exchange": "NFO",
        "kite_options_segment": "NFO-OPT",
        # Dhan
        "dhan_security_id": 13,
        "dhan_segment": "NSE_FNO",
        # Upstox
        "upstox_index_key": "NSE_INDEX|Nifty 50",
        "upstox_fo_segment": "NSE_FO",
        "upstox_instruments": "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz",
    },
    "SENSEX": {
        "strike_step": 100,
        "vix_symbol": None,
        "kite_spot_token": 265,
        "kite_vix_token": None,
        "kite_options_exchange": "BFO",
        "kite_options_segment": "BFO-OPT",
        "dhan_security_id": 51,
        "dhan_segment": "BSE_FNO",
        "upstox_index_key": "BSE_INDEX|SENSEX",
        "upstox_fo_segment": "BSE_FO",
        "upstox_instruments": "https://assets.upstox.com/market-quote/instruments/exchange/BSE.json.gz",
    },
}


def get(underlying):
    try:
        return UNDERLYINGS[underlying.upper()]
    except KeyError:
        raise ValueError(f"unknown underlying {underlying!r}; choose from {sorted(UNDERLYINGS)}") from None
