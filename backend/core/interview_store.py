"""
In-memory cache of interview *configurations* (role, rubric, question set).

Bounded and TTL-expired so long-running processes do not leak memory. The
database remains the source of truth; this cache removes a join-heavy query from
every candidate turn.
"""

from typing import Callable, Optional

from core.cache import TTLCache
from core.config import settings

try:
    from models.schemas import InterviewConfig
except ImportError:  # pragma: no cover - package-relative import for scripts
    from backend.models.schemas import InterviewConfig


class InterviewStore:
    """TTL + LRU bounded store for ``InterviewConfig`` objects."""

    def __init__(
        self,
        max_size: Optional[int] = None,
        ttl_seconds: Optional[int] = None,
    ) -> None:
        self._cache: TTLCache[str, InterviewConfig] = TTLCache(
            max_size=max_size or settings.MAX_TRACKED_SESSIONS,
            default_ttl=float(ttl_seconds or settings.INTERVIEW_CONFIG_TTL_SECONDS),
        )

    def create_interview(self, config: InterviewConfig) -> str:
        self._cache.set(str(config.id), config)
        return config.id

    def get_interview(self, interview_id: str) -> Optional[InterviewConfig]:
        return self._cache.get(str(interview_id))

    def get_or_load(
        self,
        interview_id: str,
        loader: Callable[[], Optional[InterviewConfig]],
    ) -> Optional[InterviewConfig]:
        """Read-through cache: avoids repeated DB lookups for the same link."""
        cached = self.get_interview(interview_id)
        if cached is not None:
            return cached
        loaded = loader()
        if loaded is not None:
            self.create_interview(loaded)
        return loaded

    def delete(self, interview_id: str) -> bool:
        return self._cache.delete(str(interview_id))

    def clear(self) -> None:
        self._cache.clear()

    def stats(self) -> dict:
        return self._cache.stats()


# Global in-process store instance
interview_store = InterviewStore()
