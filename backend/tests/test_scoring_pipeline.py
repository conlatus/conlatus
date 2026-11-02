import uuid
from datetime import datetime, timezone, timedelta
from unittest.mock import MagicMock
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from dal import get_dal
from models.company import Company
from models.role import Role
from core.session import session_store
from services.report_generator import report_generator
from core.security import create_interview_token


@pytest.mark.asyncio
async def test_telemetry_ingestion_endpoint(client: TestClient, db_session: AsyncSession):
    dal = get_dal(db_session)
    company = Company(name="Telemetry Corp")
    db_session.add(company)
    await db_session.flush()
    role = Role(title="ML Engineer", company_id=company.id)
    db_session.add(role)
    await db_session.flush()

    inv_id = uuid.uuid4()
    await dal.create_interview(
        interview_id=inv_id,
        role_id=role.id,
        user_id=None,
        candidate_name="Telemetry Candidate",
        candidate_email="telemetry@test.com",
        access_code="TELCODE01",
        access_code_expires_at=datetime.now(timezone.utc) + timedelta(hours=24),
        token="tok_tel_test",
    )

    token = create_interview_token(interview_id=str(inv_id), candidate_email="telemetry@test.com")

    payload = {
        "events": [
            {
                "event_type": "OFF_SCREEN_GAZE",
                "severity": "low",
                "duration_seconds": 2.1,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            },
            {
                "event_type": "MULTIPLE_FACES_DETECTED",
                "severity": "critical",
                "duration_seconds": 1.5,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            },
        ]
    }

    res = client.post(
        f"/interview/{str(inv_id)}/telemetry",
        json=payload,
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res.status_code == 200
    assert res.json()["status"] == "ok"
    assert res.json()["events_recorded"] == 2

    # Verify saved in SQLite via DAL
    events = await dal.get_telemetry_events(inv_id)
    assert len(events) == 2


@pytest.mark.asyncio
async def test_report_generation_with_proctoring_metrics(db_session: AsyncSession):
    dal = get_dal(db_session)
    company = Company(name="Scoring Corp")
    db_session.add(company)
    await db_session.flush()
    role = Role(title="Systems Engineer", company_id=company.id)
    db_session.add(role)
    await db_session.flush()

    inv_id = uuid.uuid4()
    await dal.create_interview(
        interview_id=inv_id,
        role_id=role.id,
        user_id=None,
        candidate_name="Eve Candidate",
        candidate_email="eve@test.com",
        access_code="EVESCORE01",
        access_code_expires_at=datetime.now(timezone.utc) + timedelta(hours=24),
        token="tok_eve_test",
    )

    # Record telemetry events (1 critical = -15 pts, 3 medium = -12 pts, 2 low = -2 pts -> 71% integrity)
    telemetry_items = [
        {"event_type": "MULTIPLE_FACES_DETECTED", "severity": "critical", "duration_seconds": 2.0},
        {"event_type": "HEAD_DOWN", "severity": "medium", "duration_seconds": 3.0},
        {"event_type": "HEAD_DOWN", "severity": "medium", "duration_seconds": 2.5},
        {"event_type": "HEAD_DOWN", "severity": "medium", "duration_seconds": 4.1},
        {"event_type": "OFF_SCREEN_GAZE", "severity": "low", "duration_seconds": 1.2},
        {"event_type": "OFF_SCREEN_GAZE", "severity": "low", "duration_seconds": 1.8},
    ]
    await dal.record_telemetry_batch(inv_id, telemetry_items)

    # Setup active session in memory store with mock verdict
    session = session_store.create_session(candidate_id="eve@test.com")
    session.session_id = str(inv_id)
    session_store._sessions[str(inv_id)] = session
    session.add_turn("interviewer", "Describe your experience with async architectures.")
    session.add_turn("candidate", "I have designed distributed event-driven systems using asyncio.")

    mock_verdict = MagicMock()
    mock_verdict.dict.return_value = {
        "overall_score": 4.0,
        "verdict": "PASS",
        "threshold": 3.0,
        "criteria_breakdown": {
            "systems_design": {"score": 4.2, "weight": 1.0, "weighted_score": 4.2}
        },
    }
    session.verdict = mock_verdict

    # Mock LLM response to avoid live external API call during unit tests
    report_generator.llm_client.get_json_completion = MagicMock(return_value={
        "executive_summary": "Strong technical communicator with sound architectural fundamentals.",
        "strengths": ["Demonstrates clear comprehension of distributed concurrency models."],
        "growth_areas": ["Could provide deeper benchmarks on latency tuning."],
        "communication": "Articulate, structured, and confident.",
        "recommendation": "Strong Hire",
    })

    report = await report_generator.generate_report(interview_id=inv_id, db_session=db_session)

    assert report is not None
    assert report.overall_score == 4.0
    assert report.recommendation == "Strong Hire"

    # Verify proctoring integrity metrics inside synthesis_details
    details = report.synthesis_details
    assert "integrity_telemetry" in details
    telemetry = details["integrity_telemetry"]
    assert telemetry["total_events"] == 6
    assert telemetry["critical_events"] == 1
    assert telemetry["medium_events"] == 3
    assert telemetry["low_events"] == 2
    # 100 - (15 + 12 + 2) = 71.0
    assert telemetry["integrity_score"] == 71.0

    # Verify generated flags
    assert len(details["flags"]) >= 2
    flag_text = " ".join(details["flags"])
    assert "Multiple individuals" in flag_text
    assert "Frequent head-down" in flag_text

