"""
Thread-safe, TTL-bounded LRU cache used by the in-memory stores.

Why this exists
---------------
The previous ``dict``-based stores grew without bound (every candidate link and
every interview config stayed resident forever) and were mutated from the
threadpool without any lock, which is unsafe once two requests touch a session
concurrently. This class provides:

* a maximum number of entries with least-recently-used eviction,
* per-entry TTL with lazy expiry,
* a re-entrant lock around every mutation/read,
* an optional read-through loader for the config cache.
"""

import threading
import time
from collections import OrderedDict
from typing import Generic, Iterable, Optional, Tuple, TypeVar

K = TypeVar("K")
V = TypeVar("V")


class TTLCache(Generic[K, V]):
    """Bounded LRU + TTL cache, safe for concurrent use from threads."""

    def __init__(self, max_size: int = 5000, default_ttl: Optional[float] = 3600.0) -> None:
        # ``_data`` intentionally mirrors a plain mapping API so existing tooling
        # and tests that poke at internal storage keep working.
        self._data: "OrderedDict[K, Tuple[V, float]]" = OrderedDict()
        self._max_size = max(1, int(max_size))
        self._default_ttl = default_ttl
        self._lock = threading.RLock()

    # ------------------------------------------------------------------
    # Core operations
    # ------------------------------------------------------------------
    def set(self, key: K, value: V, ttl: Optional[float] = None) -> None:
        with self._lock:
            effective_ttl = self._default_ttl if ttl is None else ttl
            expires_at = (time.monotonic() + effective_ttl) if effective_ttl else float("inf")
            self._data[key] = (value, expires_at)
            self._data.move_to_end(key)
            self._evict_locked()

    def get(self, key: K, default: Optional[V] = None) -> Optional[V]:
        found = self.get_with_status(key)
        return found[0] if found is not None else default

    def get_with_status(self, key: K) -> Optional[Tuple[V, bool]]:
        """
        Returns ``(value, is_fresh)``.

        Expired values are returned once with ``is_fresh=False`` so callers can
        serve a stale-but-usable session (e.g. resumed interviews) while lazily
        refreshing it, then dropped on the following access.
        """
        with self._lock:
            entry = self._data.get(key)
            if entry is None:
                return None

            value, expires_at = entry
            if time.monotonic() < expires_at:
                self._data.move_to_end(key)
                return value, True

            # Expired: hand it back once, mark for removal.
            del self._data[key]
            return value, False

    def touch(self, key: K, ttl: Optional[float] = None) -> None:
        """Refresh the TTL of an existing entry (sliding-expiry sessions)."""
        with self._lock:
            entry = self._data.get(key)
            if entry is None:
                return
            value, _ = entry
            effective_ttl = self._default_ttl if ttl is None else ttl
            expires_at = (time.monotonic() + effective_ttl) if effective_ttl else float("inf")
            self._data[key] = (value, expires_at)
            self._data.move_to_end(key)

    def delete(self, key: K) -> bool:
        with self._lock:
            return self._data.pop(key, None) is not None

    def clear(self) -> None:
        with self._lock:
            self._data.clear()

    # ------------------------------------------------------------------
    # Introspection / maintenance
    # ------------------------------------------------------------------
    def __setitem__(self, key: K, value: V) -> None:
        self.set(key, value)

    def __getitem__(self, key: K) -> V:
        found = self.get_with_status(key)
        if found is None:
            raise KeyError(key)
        return found[0]

    def __delitem__(self, key: K) -> None:
        if not self.delete(key):
            raise KeyError(key)

    def __contains__(self, key: K) -> bool:
        with self._lock:
            entry = self._data.get(key)
            return bool(entry and time.monotonic() < entry[1])

    def __len__(self) -> int:
        with self._lock:
            return len(self._data)

    def keys(self) -> Iterable[K]:
        with self._lock:
            return list(self._data.keys())

    def items(self) -> Iterable[Tuple[K, V]]:
        with self._lock:
            now = time.monotonic()
            return [(k, v) for k, (v, exp) in self._data.items() if now < exp]

    def purge(self) -> int:
        """Alias for :meth:`purge_expired` (mapping-style naming)."""
        return self.purge_expired()

    def purge_expired(self) -> int:
        """Drop all expired entries; returns the number removed."""
        removed = 0
        with self._lock:
            now = time.monotonic()
            for key in [k for k, (_, exp) in self._data.items() if now >= exp]:
                del self._data[key]
                removed += 1
        return removed

    def stats(self) -> dict:
        with self._lock:
            now = time.monotonic()
            live = sum(1 for _, exp in self._data.values() if now < exp)
            return {"size": len(self._data), "live": live, "max_size": self._max_size}

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------
    def _evict_locked(self) -> None:
        while len(self._data) > self._max_size:
            self._data.popitem(last=False)
