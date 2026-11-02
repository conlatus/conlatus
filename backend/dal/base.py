import abc
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional
from models.interview import Interview
from models.report import Report
from models.telemetry import InterviewTelemetry


class BaseDAL(abc.ABC):
    """
    Abstract Data Access Layer (DAL) contract for Conlatus.
    Isolates database operations from routing and business logic, allowing
    seamless switching between active SQLite and future Firebase providers.
    """

    @abc.abstractmethod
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
        """Persist a newly configured interview record."""
        pass

    @abc.abstractmethod
    async def get_interview_by_code(self, code: str) -> Optional[Interview]:
        """Resolves interview record by UUID, access_code, or session token."""
        pass

    @abc.abstractmethod
    async def mark_interview_started(
        self,
        interview_record: Interview,
        candidate_name: str,
        candidate_email: str,
        started_at: datetime,
    ) -> None:
        """Marks interview as started, invalidates access code, and sets candidate profile."""
        pass

    @abc.abstractmethod
    async def record_telemetry_batch(
        self,
        interview_id: uuid.UUID,
        events: List[Dict[str, Any]],
    ) -> int:
        """Batch-persists visual proctoring telemetry events (gaze, faces, head pose)."""
        pass

    @abc.abstractmethod
    async def get_telemetry_events(
        self,
        interview_id: uuid.UUID,
    ) -> List[InterviewTelemetry]:
        """Retrieves all telemetry events recorded for an interview session."""
        pass

    @abc.abstractmethod
    async def save_report(
        self,
        interview_id: uuid.UUID,
        overall_score: float,
        recommendation: str,
        summary: str,
        rubric_breakdown: Dict[str, Any],
        synthesis_details: Dict[str, Any],
    ) -> Report:
        """Creates or updates the synthesized evaluation report."""
        pass

    @abc.abstractmethod
    async def get_report_by_interview_id(
        self,
        interview_id: uuid.UUID,
    ) -> Optional[Report]:
        """Fetches the synthesized assessment report for an interview."""
        pass

    @abc.abstractmethod
    async def update_report_decision(
        self,
        report_id: uuid.UUID,
        human_decision: str,
        human_notes: Optional[str] = None,
    ) -> Report:
        """Records recruiter / HR decision and comments on a report."""
        pass

