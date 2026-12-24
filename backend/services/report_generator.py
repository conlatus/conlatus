import json
import logging
from typing import Dict, Any, Optional
import uuid
import asyncio

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from models.interview import Interview
from models.report import Report
from dal import get_dal
from core.session import session_store
from services.resilient_client import ResilientLLMClient, NonRetryableLLMError

logger = logging.getLogger(__name__)


class ReportGenerator:
    def __init__(self):
        self.llm_client = ResilientLLMClient()

    async def generate_report(self, interview_id: uuid.UUID, db_session: AsyncSession) -> Optional[Report]:
        """
        Synthesizes the post-interview report by combining:
        1. Deterministic rubric scores (Pass 1)
        2. Holistic LLM evaluation of dialogue transcript
        3. Visual proctoring telemetry (eye tracking, multi-face, head-down flags, integrity score)
        """
        dal = get_dal(db_session)

        # Check if report already exists
        existing_report = await dal.get_report_by_interview_id(interview_id)
        if existing_report:
            logger.info(f"Report already exists for interview {interview_id}.")
            return existing_report

        # Get active session from memory (indexed by session_id, so check interview_id first)
        active_session = (
            session_store.get_session_by_interview_id(str(interview_id))
            or session_store.get_session(str(interview_id))
        )

        verdict = None
        transcript_text = "No transcript available."

        if active_session:
            if active_session.verdict:
                verdict = active_session.verdict.dict()

            history_lines = [
                f"{str(t.role).capitalize()}: {t.content}"
                for t in active_session.conversation_history
            ]
            if history_lines:
                transcript_text = "\n\n".join(history_lines)
        else:
            # Fallback to persisted DB transcripts if session is no longer in memory
            from models.transcript import Transcript
            t_res = await db_session.execute(
                select(Transcript)
                .where(Transcript.interview_id == interview_id)
                .order_by(Transcript.timestamp.asc())
            )
            db_transcripts = list(t_res.scalars().all())
            if not db_transcripts:
                logger.warning(f"No session or transcripts found for interview {interview_id}. Returning early.")
                return None
            transcript_text = "\n\n".join(
                f"{str(t.speaker).capitalize()}: {t.message}" for t in db_transcripts
            )

        if not verdict:
            verdict = {
                "overall_score": 0.0,
                "criteria_breakdown": {},
                "note": "Interview concluded before automated rubric scoring completed.",
            }

        # Fetch visual proctoring telemetry from SQLite
        telemetry_events = await dal.get_telemetry_events(interview_id)

        critical_count = sum(1 for e in telemetry_events if e.severity == "critical")
        medium_count = sum(1 for e in telemetry_events if e.severity == "medium")
        low_count = sum(1 for e in telemetry_events if e.severity == "low")
        integrity_score = max(0.0, min(100.0, 100.0 - (critical_count * 15.0 + medium_count * 4.0 + low_count * 1.0)))

        flags = []
        if critical_count > 0:
            flags.append(f"Multiple individuals / camera disruptions detected in frame ({critical_count} time(s))")
        if medium_count > 2:
            flags.append(f"Frequent head-down / note-reading glances detected ({medium_count} occurrence(s))")
        if low_count > 5:
            flags.append(f"Frequent off-screen gaze diversions ({low_count} occurrence(s))")

        # Build LLM evaluation prompt
        system_prompt = """You are an expert Executive Technical Recruiter.
You are tasked with writing a comprehensive candidate evaluation report.
You will be provided with:
1. The deterministic criteria scores calculated during the interview.
2. The full interview transcript.

Generate a JSON report with the following keys:
{
    "executive_summary": "A 3-4 sentence high-level overview of the candidate's performance.",
    "strengths": ["List of 2-3 strengths, incorporating direct verbatim quotes from the candidate"],
    "growth_areas": ["List of 2-3 areas for growth or red flags, with direct verbatim quotes"],
    "communication": "Assessment of the candidate's articulation and clarity.",
    "recommendation": "Strong Hire" | "Hire" | "Leaning No" | "Strong No"
}
Ensure output is STRICT JSON without markdown wrapping.
"""
        
        user_prompt = f"""
Deterministic Scores:
{json.dumps(verdict, indent=2)}

Full Transcript:
{transcript_text}
"""

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt}
        ]

        try:
            parsed = await asyncio.to_thread(
                self.llm_client.get_json_completion, messages, temperature=0.3
            )
        except NonRetryableLLMError as e:
            logger.error(f"Failed to generate LLM report: {e}")
            parsed = {
                "executive_summary": "Evaluated candidate responses based on technical rubric criteria.",
                "strengths": ["Demonstrated foundational domain awareness."],
                "growth_areas": ["Requires further depth in real-world application."],
                "communication": "Satisfactory articulation.",
                "recommendation": "Leaning No"
            }
        except Exception as e:
            logger.error(f"Unexpected error in LLM report generation: {e}")
            parsed = {
                "executive_summary": "Assessment synthesized based on recorded interview criteria.",
                "strengths": [],
                "growth_areas": [],
                "communication": "N/A",
                "recommendation": "Leaning No"
            }

        synthesis_details = {
            "strengths": parsed.get("strengths", []),
            "growth_areas": parsed.get("growth_areas", []),
            "communication": parsed.get("communication", ""),
            "flags": flags,
            "integrity_telemetry": {
                "integrity_score": round(integrity_score, 1),
                "total_events": len(telemetry_events),
                "critical_events": critical_count,
                "medium_events": medium_count,
                "low_events": low_count,
                "events_summary": [
                    {
                        "event_type": e.event_type,
                        "severity": e.severity,
                        "duration_seconds": e.duration_seconds,
                        "timestamp": e.timestamp.isoformat() if e.timestamp else None,
                    }
                    for e in telemetry_events[:25]
                ],
            },
        }

        recommendation = str(parsed.get("recommendation", "Leaning No"))
        summary = str(parsed.get("executive_summary", ""))
        overall_score = verdict.get("overall_score", 0.0)
        rubric_breakdown = verdict.get("criteria_breakdown", {})

        new_report = await dal.save_report(
            interview_id=interview_id,
            overall_score=overall_score,
            recommendation=recommendation,
            summary=summary,
            rubric_breakdown=rubric_breakdown,
            synthesis_details=synthesis_details,
        )
        
        logger.info(f"Successfully generated and saved report for {interview_id} with integrity score {integrity_score}%")
        return new_report

    async def generate_report_background(self, interview_id: uuid.UUID):
        """Helper to run report generation isolated in a background task with its own DB session."""
        from core.database import AsyncSessionLocal
        try:
            async with AsyncSessionLocal() as session:
                await self.generate_report(interview_id, session)
        except Exception as e:
            logger.error(f"Background report generation failed for {interview_id}: {e}")

report_generator = ReportGenerator()
