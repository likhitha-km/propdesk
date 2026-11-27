"""Redis helpers with graceful degradation.

Redis holds only short-lived, re-derivable data (session/licence lookups,
rate-limit counters, dashboard results). PostgreSQL remains the source of
truth, so if Redis is unavailable the app keeps working without the cache.
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any

import redis.asyncio as aioredis

from app.config import get_settings

log = logging.getLogger("propdesk.cache")
_client: aioredis.Redis | None = None
_down_until = 0.0
_local_counters: dict[str, tuple[int, float]] = {}


def _redis() -> aioredis.Redis | None:
    global _client
    if time.monotonic() < _down_until:
        return None
    if _client is None:
        _client = aioredis.from_url(get_settings().redis_url, decode_responses=True, socket_timeout=0.5, socket_connect_timeout=0.5)
    return _client


def _mark_down(e: Exception) -> None:
    global _down_until
    log.warning("Redis unavailable, continuing without cache: %s", e)
    _down_until = time.monotonic() + 30


async def get_json(key: str) -> Any | None:
    r = _redis()
    if not r:
        return None
    try:
        raw = await r.get(key)
        return json.loads(raw) if raw else None
    except Exception as e:  # noqa: BLE001
        _mark_down(e)
        return None


async def set_json(key: str, value: Any, ttl: int) -> None:
    r = _redis()
    if not r:
        return
    try:
        await r.set(key, json.dumps(value, default=str), ex=ttl)
    except Exception as e:  # noqa: BLE001
        _mark_down(e)


async def delete(*keys: str) -> None:
    for k in keys:
        _local_counters.pop(k, None)
    r = _redis()
    if not r or not keys:
        return
    try:
        await r.delete(*keys)
    except Exception as e:  # noqa: BLE001
        _mark_down(e)


async def incr_window(key: str, window_s: int) -> int:
    """Fixed-window counter used for rate limiting. Falls back to process memory."""
    r = _redis()
    if r:
        try:
            pipe = r.pipeline()
            pipe.incr(key)
            pipe.expire(key, window_s, nx=True)
            n, _ = await pipe.execute()
            return int(n)
        except Exception as e:  # noqa: BLE001
            _mark_down(e)
    now = time.monotonic()
    n, exp = _local_counters.get(key, (0, now + window_s))
    if now > exp:
        n, exp = 0, now + window_s
    _local_counters[key] = (n + 1, exp)
    return n + 1


async def bump_version(customer_id: str) -> None:
    """Invalidates cached dashboard results for a customer after any ticket change."""
    r = _redis()
    if not r:
        return
    try:
        await r.incr(f"dashv:{customer_id}")
    except Exception as e:  # noqa: BLE001
        _mark_down(e)


async def get_version(customer_id: str) -> str:
    r = _redis()
    if not r:
        return "nocache"
    try:
        return str(await r.get(f"dashv:{customer_id}") or "0")
    except Exception as e:  # noqa: BLE001
        _mark_down(e)
        return "nocache"


async def close() -> None:
    global _client
    if _client is not None:
        try:
            await _client.aclose()
        except Exception:  # noqa: BLE001
            pass
    _client = None
