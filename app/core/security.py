"""
Gateway key security helpers.

Strategy
--------
Raw keys (e.g. "ga-gw-7f3c91") are hashed with bcrypt before being stored.
Auth lookup uses a two-step approach to avoid bcrypt-verifying every farm row:

  1. Filter farms WHERE gateway_key_prefix = key[:8]  (cheap, indexed)
  2. For each candidate, bcrypt.checkpw(key, hash)    (expensive, O(1) rows in practice)

This keeps authentication O(bcrypt) while never storing the raw key in a
column used for queries.

The raw key IS stored in the `gateway_key` column so the seed script can
display it once and so it can be referenced in tests without re-hashing.
Auth code must NOT use that column.
"""

import bcrypt


def hash_key(raw_key: str) -> str:
    """Return a bcrypt hash of raw_key (cost factor 12)."""
    return bcrypt.hashpw(raw_key.encode(), bcrypt.gensalt(rounds=12)).decode()


def verify_key(raw_key: str, hashed: str) -> bool:
    """Return True if raw_key matches the stored bcrypt hash."""
    try:
        return bcrypt.checkpw(raw_key.encode(), hashed.encode())
    except Exception:
        return False


def key_prefix(raw_key: str) -> str:
    """Return the first 8 characters used for indexed pre-filtering."""
    return raw_key[:8]
