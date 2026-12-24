import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload

from dal.base import BaseDAL
from models.interview import Interview
from models.role import Role
from models.report import Report
from models.telemetry import InterviewTelemetry
from models.transcript import Transcript

logger = logging.getLogger(__name__)


class SQLiteDAL(BaseDAL):
    """
    Standard SQLite Data Access Layer implementation using AsyncSession.
    Ensures ACID transaction isolation, foreign key constraints, and efficient query batching.
    """

    def __init__(self, db: AsyncSession):
        self.db = db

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
        interview = Interview(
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
        self.db.add(interview)
        await self.db.commit()
        await self.db.refresh(interview)
        return interview

    async def get_interview_by_code(self, code: str) -> Optional[Interview]:
        clean_code = code.strip()
        query = select(Interview).options(
            selectinload(Interview.role).selectinload(Role.company),
            selectinload(Interview.report),
        )

        try:
            target_uuid = uuid.UUID(clean_code)
            stmt = query.where(Interview.id == target_uuid)
        except ValueError:
            stmt = query.where(
                (Interview.access_code == clean_code.upper())
                | (Interview.access_code == clean_code)
                | (Interview.token == clean_code)
            )

        res = await self.db.execute(stmt)
        return res.scalar_one_or_none()

    async def mark_interview_started(
        self,
        interview_record: Interview,
        candidate_name: str,
        candidate_email: str,
        started_at: datetime,
    ) -> None:
        interview_record.access_code_used = True
        interview_record.access_code_used_at = started_at
        interview_record.started_at = started_at
        interview_record.candidate_name = candidate_name.strip()
        interview_record.candidate_email = candidate_email.strip()
        if interview_record.status == "created":
            interview_record.status = "in_progress"
        await self.db.commit()

    async def save_transcripts(
        self,
        interview_id: uuid.UUID,
        turns: List[Any],
    ) -> int:
        if not turns:
            return 0
        existing_res = await self.db.execute(
            select(Transcript.id).where(Transcript.interview_id == interview_id)
        )
        if existing_res.first():
            return 0

        records: List[Transcript] = []
        for turn in turns:
            role = getattr(turn, "role", None) or (turn.get("role") if isinstance(turn, dict) else "candidate")
            content = getattr(turn, "content", None) or (turn.get("content") if isinstance(turn, dict) else "")
            audio_url = getattr(turn, "audio_url", None) or (turn.get("audio_url") if isinstance(turn, dict) else None)
            raw_ts = getattr(turn, "timestamp", None) or (turn.get("timestamp") if isinstance(turn, dict) else None)
            ts = datetime.now(timezone.utc)
            if raw_ts:
                try:
                    ts = datetime.fromisoformat(str(raw_ts).replace("Z", "+00:00"))
                except Exception:
                    pass
            records.append(
                Transcript(
                    interview_id=interview_id,
                    speaker=str(role),
                    message=str(content),
                    timestamp=ts,
                    audio_url=audio_url,
                )
            )
        if records:
            self.db.add_all(records)
            await self.db.commit()
        return len(records)

    async def mark_interview_completed(self, interview_id: uuid.UUID) -> None:
        res = await self.db.execute(select(Interview).where(Interview.id == interview_id))
        interview_record = res.scalar_one_or_none()
        if interview_record:
            interview_record.status = "completed"
            if not interview_record.completed_at:
                interview_record.completed_at = datetime.now(timezone.utc)
            await self.db.commit()

    async def record_telemetry_batch(
        self,
        interview_id: uuid.UUID,
        events: List[Dict[str, Any]],
    ) -> int:
        events_to_add: List[InterviewTelemetry] = []
        for item in events:
            raw_ts = item.get("timestamp")
            if raw_ts:
                try:
                    ts = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
                except Exception:
                    ts = datetime.now(timezone.utc)
            else:
                ts = datetime.now(timezone.utc)

            event_obj = InterviewTelemetry(
                interview_id=interview_id,
                event_type=item.get("event_type", "UNKNOWN"),
                severity=item.get("severity", "low"),
                duration_seconds=float(item.get("duration_seconds", 0.0)),
                timestamp=ts,
                metadata_json=item.get("metadata", {}),
            )
            events_to_add.append(event_obj)

        if events_to_add:
            self.db.add_all(events_to_add)
            await self.db.commit()

        return len(events_to_add)

    async def get_telemetry_events(
        self,
        interview_id: uuid.UUID,
    ) -> List[InterviewTelemetry]:
        stmt = (
            select(InterviewTelemetry)
            .where(InterviewTelemetry.interview_id == interview_id)
            .order_by(InterviewTelemetry.timestamp.asc())
        )
        res = await self.db.execute(stmt)
        return list(res.scalars().all())

    async def save_report(
        self,
        interview_id: uuid.UUID,
        overall_score: float,
        recommendation: str,
        summary: str,
        rubric_breakdown: Dict[str, Any],
        synthesis_details: Dict[str, Any],
    ) -> Report:
        stmt = select(Report).where(Report.interview_id == interview_id)
        res = await self.db.execute(stmt)
        report = res.scalar_one_or_none()

        if report:
            report.overall_score = overall_score
            report.recommendation = recommendation
            report.summary = summary
            report.rubric_breakdown = rubric_breakdown
            report.synthesis_details = synthesis_details
        else:
            report = Report(
                interview_id=interview_id,
                overall_score=overall_score,
                recommendation=recommendation,
                summary=summary,
                rubric_breakdown=rubric_breakdown,
                synthesis_details=synthesis_details,
            )
            self.db.add(report)

        await self.db.commit()
        await self.db.refresh(report)
        return report

    async def get_report_by_interview_id(
        self,
        interview_id: uuid.UUID,
    ) -> Optional[Report]:
        stmt = (
            select(Report)
            .options(selectinload(Report.interview))
            .where(Report.interview_id == interview_id)
        )
        res = await self.db.execute(stmt)
        return res.scalar_one_or_none()

    async def update_report_decision(
        self,
        report_id: uuid.UUID,
        human_decision: str,
        human_notes: Optional[str] = None,
    ) -> Report:
        stmt = select(Report).where(Report.id == report_id)
        res = await self.db.execute(stmt)
        report = res.scalar_one_or_none()
        if not report:
            raise ValueError(f"Report {report_id} not found")

        report.human_decision = human_decision
        if human_notes is not None:
            report.human_notes = human_notes

        await self.db.commit()
        await self.db.refresh(report)
        return report

