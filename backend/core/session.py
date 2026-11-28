"""
Active interview session state.

Sessions live in-process (thread-safe, TTL + LRU bounded). This keeps the
turn-by-turn hot path off the database, which is what makes the dialogue loop
fast, but it also means the API must run as a single worker (``--workers 1``)
unless a shared backend is introduced. ``MAX_TRACKED_SESSIONS`` /
``SESSION_TTL_SECONDS`` bound memory growth for long-running processes.
"""

import datetime
import uuid
from typing import Dict, List, Optional

from pydantic import BaseModel, Field

from core.cache import TTLCache
from core.config import settings

try:
    from models.schemas import RubricEvidenceItem, Turn, VerdictResult, InterviewConfig
    import rubric_config
except ImportError:  # pragma: no cover - package-relative import for scripts
    from backend.models.schemas import RubricEvidenceItem, Turn, VerdictResult, InterviewConfig
    import backend.rubric_config as rubric_config


class SessionState(BaseModel):
    session_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    # Interview the session was started for (bound to the candidate JWT subject).
    interview_id: Optional[str] = None
    candidate_id: str = "candidate-1"
    role_title: str = rubric_config.ROLE_TITLE
    status: str = "in_progress"  # 'in_progress', 'completed', 'length_limited'

    current_question_index: int = 0
    current_question_followup_count: int = 0
    total_turns: int = 0
    max_total_turns: int = Field(
        default_factory=lambda: getattr(rubric_config, "SAFETY_CEILING", 30)
    )

    conversation_history: List[Turn] = Field(default_factory=list)
    rubric_evidence: Dict[str, RubricEvidenceItem] = Field(default_factory=dict)
    verdict: Optional[VerdictResult] = None
    last_raw_llm_response: Optional[str] = None
    interview_config: Optional[InterviewConfig] = None

    def add_turn(self, role: str, content: str, audio_url: Optional[str] = None) -> Turn:
        now_str = datetime.datetime.now(datetime.timezone.utc).isoformat()
        turn = Turn(role=role, content=content, timestamp=now_str, audio_url=audio_url)
        self.conversation_history.append(turn)
        self.total_turns += 1
        return turn


class SessionStore:
    """Thread-safe, TTL + LRU bounded store of active interview sessions."""

    def __init__(self, max_size: Optional[int] = None, ttl_seconds: Optional[int] = None) -> None:
        self._sessions: TTLCache[str, SessionState] = TTLCache(
            max_size=max_size or settings.MAX_TRACKED_SESSIONS,
            default_ttl=float(ttl_seconds or settings.SESSION_TTL_SECONDS),
        )

    def create_session(
        self,
        candidate_id: str = "candidate-1",
        config: Optional[InterviewConfig] = None,
        session_id: Optional[str] = None,
        interview_id: Optional[str] = None,
    ) -> SessionState:
        bound_interview = str(interview_id or (config.id if config else "") or "") or None
        if not config:
            rubric_config.validate_rubric_config()
            session = SessionState(candidate_id=candidate_id, interview_id=bound_interview)
        else:
            session = SessionState(
                candidate_id=candidate_id,
                role_title=config.role_title,
                interview_config=config,
                interview_id=bound_interview,
            )

        if session_id:
            session.session_id = str(session_id)

        self._sessions.set(session.session_id, session)
        return session

    def get_session(self, session_id: str) -> Optional[SessionState]:
        """Fetch a session and slide its idle TTL forward."""
        found = self._sessions.get_with_status(str(session_id))
        if found is None:
            return None
        session, is_fresh = found
        if not is_fresh:
            # Expired mid-interview: keep the state visible so the candidate is
            # not stranded, but give it a short grace window to finish.
            self._sessions.set(str(session_id), session, ttl=min(300, settings.SESSION_TTL_SECONDS))
            return session
        self._sessions.touch(str(session_id))
        return session

    def purge_expired(self) -> int:
        """Evict timed-out sessions; safe to call from a periodic maintenance task."""
        return self._sessions.purge_expired()

    def delete_session(self, session_id: str) -> bool:
        return self._sessions.delete(str(session_id))

    def clear(self) -> None:
        self._sessions.clear()

    def stats(self) -> dict:
        return self._sessions.stats()


# Global in-process store instance
session_store = SessionStore()
