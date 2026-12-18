"""Thin API clients. Each reads its credentials from environment variables (see .env.example)
and never logs in on its own: generate the day's access token with the broker's own login
flow and export it."""
import os


def env(name):
    v = (os.getenv(name) or "").strip()
    if not v:
        raise RuntimeError(f"{name} is not set (see .env.example)")
    return v
