"""In-memory TTL cache with single flight, for lookups that change rarely.

Security: an entry belongs to an "owner" = (Redmine base URL, SHA-256 hash of the API key). The data of one owner is
never returned to another owner. The raw key is never stored. The cache lives in memory only and is never logged
or written to disk.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from collections import OrderedDict
from typing import Any, Awaitable, Callable, Hashable

log = logging.getLogger("jira_redmine_proxy")

Owner = tuple[str, str]


def make_owner(base_url: str, api_key: str) -> Owner:
    return base_url, hashlib.sha256(api_key.encode("utf-8")).hexdigest()


class TtlCache:
    def __init__(self, enabled: bool = True, ttls: dict[str, float] | None = None, max_entries: int = 500,
                 clock: Callable[[], float] = time.monotonic):
        self.enabled = enabled
        self.ttls = ttls or {}
        self.max_entries = max(max_entries, 1)
        self._clock = clock
        self._data: OrderedDict[tuple, tuple[float, Any]] = OrderedDict()
        self._inflight: dict[tuple, asyncio.Future] = {}
        self._generation: dict[Owner, int] = {}
        self.hits = 0
        self.misses = 0

    def stats(self) -> dict[str, Any]:
        return {"enabled": self.enabled, "hits": self.hits, "misses": self.misses, "entries": len(self._data)}

    def invalidate(self, owner: Owner) -> None:
        """Drop all entries of one owner. Loads that started earlier do not store their result."""
        self._generation[owner] = self._generation.get(owner, 0) + 1
        for key in [k for k in self._data if k[0] == owner]:
            del self._data[key]

    async def get_or_load(self, group: str, owner: Owner, name: Hashable, loader: Callable[[], Awaitable[Any]]) -> Any:
        ttl = self.ttls.get(group, 0)
        if not self.enabled or ttl <= 0:
            return await loader()
        key = (owner, group, name)
        entry = self._data.get(key)
        if entry is not None:
            if entry[0] > self._clock():
                self.hits += 1
                log.debug("cache hit: %s", group)
                return entry[1]
            del self._data[key]
        pending = self._inflight.get(key)
        if pending is not None:  # single flight: wait for the call that is already running
            self.hits += 1
            log.debug("cache hit (shared load): %s", group)
            return await asyncio.shield(pending)
        self.misses += 1
        log.debug("cache miss: %s", group)
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self._inflight[key] = future
        generation = self._generation.get(owner, 0)
        try:
            value = await loader()
        except BaseException as exc:
            if isinstance(exc, Exception):
                future.set_exception(exc)
                future.exception()  # mark as retrieved when nobody waits
            else:
                future.cancel()
            raise
        else:
            future.set_result(value)
            if self._generation.get(owner, 0) == generation:
                self._store(key, value, ttl)
            return value
        finally:
            self._inflight.pop(key, None)

    def _store(self, key: tuple, value: Any, ttl: float) -> None:
        self._data[key] = (self._clock() + ttl, value)
        self._data.move_to_end(key)
        while len(self._data) > self.max_entries:
            self._data.popitem(last=False)
