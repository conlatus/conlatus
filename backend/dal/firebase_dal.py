import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from dal.base import BaseDAL
from models.interview import Interview
from models.report import Report
from models.telemetry import InterviewTelemetry
from core.config import settings

logger = logging.getLogger(__name__)


class FirebaseDAL(BaseDAL):
    """
    Modular Cloud Firestore Data Access Layer implementation.
    Allows Conlatus to persist candidate sessions, telemetry, and reports
    directly into Firestore collections when DATABASE_PROVIDER=firebase is configured.
    """

    COLLECTION_INTERVIEWS = "interviews"
    COLLECTION_REPORTS = "reports"
    COLLECTION_TELEMETRY = "telemetry"

    def __init__(self):
        self._client = None

    @property
    def client(self):
        if self._client is None:
            try:
                import firebase_admin
                from firebase_admin import credentials, firestore

                if not firebase_admin._apps:
                    if settings.FIREBASE_SERVICE_ACCOUNT_PATH:
                        cred = credentials.Certificate(settings.FIREBASE_SERVICE_ACCOUNT_PATH)
                        firebase_admin.initialize_app(cred)
                    else:
                        firebase_admin.initialize_app()
                self._client = firestore.client()
            except Exception as e:
                logger.warning(f"[FirebaseDAL] Firestore initialization deferred/unavailable: {e}")
                self._client = None
        return self._client

    async def create_interview(
        self,
        interview_id: uuid.UUID,
        role_id: uuid.UUID,
        user_id: Optional[uuid.UUID],
        candidate_name: str,
        candidate_email: str,
        access_code: str,
        access_code_expires_at: datetime,
        token: str,
    ) -> Interview:
        if self.client:
            doc_ref = self.client.collection(self.COLLECTION_INTERVIEWS).document(str(interview_id))
            doc_ref.set({
                "id": str(interview_id),
                "role_id": str(role_id),
                "user_id": str(user_id) if user_id else None,
                "candidate_name": candidate_name,
                "candidate_email": candidate_email,
                "access_code": access_code,
                "access_code_expires_at": access_code_expires_at.isoformat(),
                "access_code_used": False,
                "token": token,
                "status": "created",
                "created_at": datetime.now(timezone.utc).isoformat(),
            })

        return Interview(
            id=interview_id,
            role_id=role_id,
            user_id=user_id,
            candidate_name=candidate_name,
            candidate_email=candidate_email,
            token=token,
            access_code=access_code,
            access_code_expires_at=access_code_expires_at,
            access_code_used=False,
            status="created",
        )

    async def get_interview_by_code(self, code: str) -> Optional[Interview]:
        if not self.client:
            return None

        clean = code.strip()
        coll = self.client.collection(self.COLLECTION_INTERVIEWS)

        # Check by doc ID
        doc = coll.document(clean).get()
        if doc.exists:
            data = doc.to_dict()
            return Interview(
                id=uuid.UUID(data["id"]),
                role_id=uuid.UUID(data["role_id"]),
                candidate_name=data.get("candidate_name", ""),
                candidate_email=data.get("candidate_email", ""),
                token=data.get("token", ""),
                access_code=data.get("access_code"),
                access_code_used=data.get("access_code_used", False),
                status=data.get("status", "created"),
            )

        # Query by access code or token
        for field in ["access_code", "token"]:
            docs = coll.where(field, "==", clean).limit(1).get()
            for d in docs:
                data = d.to_dict()
                return Interview(
                    id=uuid.UUID(data["id"]),
                    role_id=uuid.UUID(data["role_id"]),
                    candidate_name=data.get("candidate_name", ""),
                    candidate_email=data.get("candidate_email", ""),
                    token=data.get("token", ""),
                    access_code=data.get("access_code"),
                    access_code_used=data.get("access_code_used", False),
                    status=data.get("status", "created"),
                )

        return None

    async def mark_interview_started(
        self,
        interview_record: Interview,
        candidate_name: str,
        candidate_email: str,
        started_at: datetime,
    ) -> None:
        if self.client:
            doc_ref = self.client.collection(self.COLLECTION_INTERVIEWS).document(str(interview_record.id))
            doc_ref.set({
                "access_code_used": True,
                "access_code_used_at": started_at.isoformat(),
                "started_at": started_at.isoformat(),
                "candidate_name": candidate_name,
                "candidate_email": candidate_email,
                "status": "in_progress",
            }, merge=True)

        interview_record.access_code_used = True
        interview_record.started_at = started_at
        interview_record.candidate_name = candidate_name
        interview_record.candidate_email = candidate_email
        interview_record.status = "in_progress"

    async def record_telemetry_batch(
        self,
        interview_id: uuid.UUID,
        events: List[Dict[str, Any]],
    ) -> int:
        if self.client and events:
            batch = self.client.batch()
            for item in events:
                ref = self.client.collection(self.COLLECTION_TELEMETRY).document()
                batch.set(ref, {
                    "interview_id": str(interview_id),
                    "event_type": item.get("event_type"),
                    "severity": item.get("severity"),
                    "duration_seconds": item.get("duration_seconds", 0.0),
                    "timestamp": item.get("timestamp") or datetime.now(timezone.utc).isoformat(),
                    "metadata": item.get("metadata", {}),
                })
            batch.commit()
        return len(events)

    async def get_telemetry_events(
        self,
        interview_id: uuid.UUID,
    ) -> List[InterviewTelemetry]:
        results = []
        if self.client:
            docs = (
                self.client.collection(self.COLLECTION_TELEMETRY)
                .where("interview_id", "==", str(interview_id))
                .order_by("timestamp")
                .get()
            )
            for d in docs:
                data = d.to_dict()
                results.append(
                    InterviewTelemetry(
                        interview_id=interview_id,
                        event_type=data.get("event_type", "UNKNOWN"),
                        severity=data.get("severity", "low"),
                        duration_seconds=data.get("duration_seconds", 0.0),
                        timestamp=datetime.fromisoformat(data["timestamp"]),
                        metadata_json=data.get("metadata", {}),
                    )
                )
        return results

    async def save_report(
        self,
        interview_id: uuid.UUID,
        overall_score: float,
        recommendation: str,
        summary: str,
        rubric_breakdown: Dict[str, Any],
        synthesis_details: Dict[str, Any],
    ) -> Report:
        if self.client:
            doc_ref = self.client.collection(self.COLLECTION_REPORTS).document(str(interview_id))
            doc_ref.set({
                "interview_id": str(interview_id),
                "overall_score": overall_score,
                "recommendation": recommendation,
                "summary": summary,
                "rubric_breakdown": rubric_breakdown,
                "synthesis_details": synthesis_details,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }, merge=True)

        return Report(
            interview_id=interview_id,
            overall_score=overall_score,
            recommendation=recommendation,
            summary=summary,
            rubric_breakdown=rubric_breakdown,
            synthesis_details=synthesis_details,
        )

    async def get_report_by_interview_id(
        self,
        interview_id: uuid.UUID,
    ) -> Optional[Report]:
        if not self.client:
            return None
        doc = self.client.collection(self.COLLECTION_REPORTS).document(str(interview_id)).get()
        if not doc.exists:
            return None
        data = doc.to_dict()
        return Report(
            interview_id=interview_id,
            overall_score=data.get("overall_score", 0.0),
            recommendation=data.get("recommendation", "no_hire"),
            summary=data.get("summary", ""),
            rubric_breakdown=data.get("rubric_breakdown", {}),
            synthesis_details=data.get("synthesis_details", {}),
            human_decision=data.get("human_decision"),
            human_notes=data.get("human_notes"),
        )

    async def update_report_decision(
        self,
        report_id: uuid.UUID,
        human_decision: str,
        human_notes: Optional[str] = None,
    ) -> Report:
        if self.client:
            doc_ref = self.client.collection(self.COLLECTION_REPORTS).document(str(report_id))
            doc_ref.set({
                "human_decision": human_decision,
                "human_notes": human_notes,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }, merge=True)

        return Report(
            id=report_id,
            interview_id=report_id,
            overall_score=0.0,
            recommendation="",
            human_decision=human_decision,
            human_notes=human_notes,
        )

