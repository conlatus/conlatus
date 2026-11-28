import logging
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional
import uuid

from core.config import settings

logger = logging.getLogger(__name__)

# Firestore mirroring is best-effort: a small, bounded executor keeps writes off
# the request path without spawning a thread per turn (the previous behaviour,
# which could exhaust resources under load). When the service is not configured
# we short-circuit entirely so local/no-Firebase deployments stay quiet.
_FIRESTORE_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="firestore-mirror")

try:
    from core.firebase import get_firestore_client, is_firestore_configured
except ImportError:
    try:
        from backend.core.firebase import get_firestore_client, is_firestore_configured
    except ImportError:
        def get_firestore_client():  # type: ignore[misc]
            return None

        def is_firestore_configured() -> bool:  # type: ignore[misc]
            return False


class FirestoreService:
    """
    Service for synchronizing candidate evaluation sessions, live conversation transcripts,
    visual proctoring telemetry, and synthesized evaluation scorecards with Google Cloud Firestore.
    """

    COLLECTION_INTERVIEWS = "interviews"
    COLLECTION_REPORTS = "reports"
    COLLECTION_CANDIDATES = "candidates"
    COLLECTION_ROLES = "roles"
    COLLECTION_SETTINGS = "settings"

    def __init__(self):
        self._db = None

    @property
    def db(self):
        if self._db is None:
            self._db = get_firestore_client()
        return self._db

    def is_available(self) -> bool:
        return self.db is not None

    # =========================================================================
    # 1. Interview Session Synchronization
    # =========================================================================

    def sync_interview_session(
        self,
        session_id: str,
        role_title: str,
        company_name: str,
        candidate_id: str = "candidate-1",
        candidate_name: Optional[str] = None,
        candidate_email: Optional[str] = None,
        status: str = "in_progress",
        initial_question: Optional[str] = None,
        config: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """
        Creates or updates an interview session document in Firestore.
        Non-blocking safe execution.
        """
        if not self.is_available():
            logger.debug("[Firestore] Service not available, skipping session sync.")
            return False

        try:
            doc_ref = self.db.collection(self.COLLECTION_INTERVIEWS).document(str(session_id))
            now_iso = datetime.now(timezone.utc).isoformat()

            session_doc = {
                "session_id": str(session_id),
                "role_title": role_title,
                "company_name": company_name,
                "candidate_id": candidate_id,
                "candidate_name": candidate_name or "Candidate",
                "candidate_email": candidate_email or "",
                "status": status,
                "current_question": initial_question or "",
                "total_turns": 0,
                "updated_at": now_iso,
            }

            # Only set created_at on creation if missing
            doc_snap = doc_ref.get()
            if not doc_snap.exists:
                session_doc["created_at"] = now_iso
                session_doc["conversation_history"] = []
                if initial_question:
                    session_doc["conversation_history"].append({
                        "role": "interviewer",
                        "content": initial_question,
                        "timestamp": now_iso,
                        "audio_url": None,
                    })
                if config:
                    session_doc["config"] = config

            doc_ref.set(session_doc, merge=True)
            logger.info(f"[Firestore] Synchronized interview session document for '{session_id}'")
            return True
        except Exception as e:
            logger.warning(f"[Firestore] Failed to sync interview session '{session_id}': {e}")
            return False

    def append_conversation_turn(
        self,
        session_id: str,
        turn_data: Dict[str, Any],
        next_question: Optional[str] = None,
        status: Optional[str] = None,
        verdict: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """
        Appends candidate/interviewer response turn to Firestore conversation_history.
        """
        if not self.is_available():
            return False

        try:
            from firebase_admin import firestore

            doc_ref = self.db.collection(self.COLLECTION_INTERVIEWS).document(str(session_id))
            now_iso = datetime.now(timezone.utc).isoformat()

            appended_turns = [turn_data]
            if next_question:
                appended_turns.append(
                    {
                        "role": "interviewer",
                        "content": next_question,
                        "timestamp": now_iso,
                        "audio_url": None,
                    }
                )

            updates: Dict[str, Any] = {
                "updated_at": now_iso,
                "conversation_history": firestore.ArrayUnion(appended_turns),
            }
            if next_question:
                updates["current_question"] = next_question
            if status:
                updates["status"] = status
            if verdict:
                updates["verdict"] = verdict

            doc_ref.update(updates)
            logger.debug(f"[Firestore] Appended conversation turn to interview '{session_id}'")
            return True
        except Exception as e:
            logger.warning(f"[Firestore] Failed to append turn to interview '{session_id}': {e}")
            return False

    # =========================================================================
    # 2. Proctoring & Telemetry Event Stream
    # =========================================================================

    def record_telemetry_batch(
        self,
        session_id: str,
        events: List[Dict[str, Any]],
        current_integrity_score: Optional[float] = None,
    ) -> int:
        """
        Records visual proctoring events into Firestore under interviews/{session_id}/telemetry
        and updates current integrity score on the parent interview document.
        """
        if not self.is_available() or not events:
            return 0

        try:
            batch = self.db.batch()
            telemetry_col = (
                self.db.collection(self.COLLECTION_INTERVIEWS)
                .document(str(session_id))
                .collection("telemetry")
            )

            now_iso = datetime.now(timezone.utc).isoformat()
            count = 0

            for ev in events:
                doc_id = f"{int(datetime.now().timestamp() * 1000)}_{uuid.uuid4().hex[:6]}"
                doc_ref = telemetry_col.document(doc_id)
                record = {
                    "event_type": ev.get("event_type"),
                    "severity": ev.get("severity"),
                    "duration_seconds": ev.get("duration_seconds", 0.0),
                    "timestamp": ev.get("timestamp") or now_iso,
                    "metadata": ev.get("metadata") or {},
                }
                batch.set(doc_ref, record)
                count += 1

            # Update parent doc integrity score if provided
            if current_integrity_score is not None:
                parent_ref = self.db.collection(self.COLLECTION_INTERVIEWS).document(str(session_id))
                batch.set(parent_ref, {"integrity_score": current_integrity_score, "updated_at": now_iso}, merge=True)

            batch.commit()
            logger.debug(f"[Firestore] Recorded {count} telemetry events for interview '{session_id}'")
            return count
        except Exception as e:
            logger.warning(f"[Firestore] Failed to record telemetry batch for '{session_id}': {e}")
            return 0

    # =========================================================================
    # 3. Candidate Evaluation Report Storage
    # =========================================================================

    def save_evaluation_report(
        self,
        interview_id: str,
        report_data: Dict[str, Any],
    ) -> bool:
        """
        Saves synthesized candidate evaluation report (scorecard, rubric breakdown,
        recommendation, executive summary, and integrity metrics) to Firestore.
        """
        if not self.is_available():
            return False

        try:
            str_id = str(interview_id)
            report_ref = self.db.collection(self.COLLECTION_REPORTS).document(str_id)
            now_iso = datetime.now(timezone.utc).isoformat()

            data_to_store = {
                "interview_id": str_id,
                "overall_score": report_data.get("overall_score", 0.0),
                "recommendation": report_data.get("recommendation", "N/A"),
                "summary": report_data.get("summary", ""),
                "rubric_breakdown": report_data.get("rubric_breakdown", {}),
                "synthesis_details": report_data.get("synthesis_details", {}),
                "human_decision": report_data.get("human_decision"),
                "human_notes": report_data.get("human_notes"),
                "created_at": now_iso,
                "updated_at": now_iso,
            }

            report_ref.set(data_to_store, merge=True)

            # Also mirror report verdict summary directly on the interview document
            interview_ref = self.db.collection(self.COLLECTION_INTERVIEWS).document(str_id)
            interview_ref.set({
                "status": "completed",
                "report_summary": {
                    "overall_score": report_data.get("overall_score"),
                    "recommendation": report_data.get("recommendation"),
                    "integrity_score": (
                        report_data.get("synthesis_details", {})
                        .get("integrity_telemetry", {})
                        .get("integrity_score")
                    ),
                    "completed_at": now_iso,
                },
                "updated_at": now_iso,
            }, merge=True)

            logger.info(f"[Firestore] Saved comprehensive evaluation report for '{str_id}'")
            return True
        except Exception as e:
            logger.warning(f"[Firestore] Failed to save evaluation report for '{interview_id}': {e}")
            return False

    # =========================================================================
    # 4. Retrieval & Dashboard Helpers
    # =========================================================================

    def get_interview(self, session_id: str) -> Optional[Dict[str, Any]]:
        """Retrieves interview document by session ID."""
        if not self.is_available():
            return None
        try:
            doc = self.db.collection(self.COLLECTION_INTERVIEWS).document(str(session_id)).get()
            return doc.to_dict() if doc.exists else None
        except Exception as e:
            logger.warning(f"[Firestore] Failed to fetch interview '{session_id}': {e}")
            return None

    def get_report(self, interview_id: str) -> Optional[Dict[str, Any]]:
        """Retrieves evaluation report document by interview ID."""
        if not self.is_available():
            return None
        try:
            doc = self.db.collection(self.COLLECTION_REPORTS).document(str(interview_id)).get()
            return doc.to_dict() if doc.exists else None
        except Exception as e:
            logger.warning(f"[Firestore] Failed to fetch report '{interview_id}': {e}")
            return None

    def list_recent_interviews(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Queries recent interview sessions ordered by updated_at."""
        if not self.is_available():
            return []
        try:
            from firebase_admin import firestore

            query = (
                self.db.collection(self.COLLECTION_INTERVIEWS)
                .order_by("updated_at", direction=firestore.Query.DESCENDING)
                .limit(limit)
            )
            docs = query.stream()
            return [d.to_dict() for d in docs]
        except Exception as e:
            logger.warning(f"[Firestore] Failed to query recent interviews: {e}")
            return []

    # =========================================================================
    # Background Execution Wrappers
    # =========================================================================
    def _is_active(self) -> bool:
        return bool(settings.FIREBASE_ENABLED) and self.is_available()

    def _submit(self, fn, *args, **kwargs) -> Optional[Future]:
        # Skip work entirely when Firestore is not configured: avoids thread
        # churn and pointless client initialization in local/no-Firebase runs.
        if not self._is_active():
            return None
        try:
            future = _FIRESTORE_EXECUTOR.submit(fn, *args, **kwargs)
        except RuntimeError:  # interpreter shutting down
            return None

        def _log_failure(fut: Future) -> None:
            exc = fut.exception()
            if exc is not None:  # pragma: no cover - observed via logs only
                logger.debug("[Firestore] Background sync failed: %s", exc)

        future.add_done_callback(_log_failure)
        return future

    def sync_session_bg(self, *args, **kwargs):
        """Queue a session sync on the bounded worker pool."""
        return self._submit(self.sync_interview_session, *args, **kwargs)

    def append_turn_bg(self, *args, **kwargs):
        """Queue a transcript append on the bounded worker pool."""
        return self._submit(self.append_conversation_turn, *args, **kwargs)

    def record_telemetry_bg(self, *args, **kwargs):
        """Queue a telemetry batch write on the bounded worker pool."""
        return self._submit(self.record_telemetry_batch, *args, **kwargs)

    def save_report_bg(self, *args, **kwargs):
        """Queue a report write on the bounded worker pool."""
        return self._submit(self.save_evaluation_report, *args, **kwargs)


firestore_service = FirestoreService()

