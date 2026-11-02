import uuid
from datetime import datetime, timezone, timedelta
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from dal import get_dal
from dal.sqlite_dal import SQLiteDAL
from dal.base import BaseDAL
from models.company import Company
from models.role import Role
from core.security import generate_access_code


@pytest.mark.asyncio
async def test_dal_create_and_resolve_interview(db_session: AsyncSession):
    dal: BaseDAL = get_dal(db_session)
    assert isinstance(dal, SQLiteDAL)

    # 1. Setup company and role
    company = Company(name="DAL Test Company")
    db_session.add(company)
    await db_session.flush()

    role = Role(title="Frontend Engineer", company_id=company.id)
    db_session.add(role)
    await db_session.flush()

    # 2. Create interview via DAL
    inv_id = uuid.uuid4()
    access_code = generate_access_code(10)
    token = f"tok_{uuid.uuid4().hex[:16]}"
    expires_at = datetime.now(timezone.utc) + timedelta(hours=24)

    created_inv = await dal.create_interview(
        interview_id=inv_id,
        role_id=role.id,
        user_id=None,
        candidate_name="Alice Smith",
        candidate_email="alice@test.com",
        access_code=access_code,
        access_code_expires_at=expires_at,
        token=token,
    )
    assert created_inv.id == inv_id
    assert created_inv.access_code == access_code
    assert created_inv.access_code_used is False

    # 3. Resolve by access code
    resolved_by_code = await dal.get_interview_by_code(access_code)
    assert resolved_by_code is not None
    assert resolved_by_code.id == inv_id

    # 4. Resolve by token
    resolved_by_token = await dal.get_interview_by_code(token)
    assert resolved_by_token is not None
    assert resolved_by_token.id == inv_id

    # 5. Resolve by UUID string
    resolved_by_uuid = await dal.get_interview_by_code(str(inv_id))
    assert resolved_by_uuid is not None
    assert resolved_by_uuid.id == inv_id


@pytest.mark.asyncio
async def test_dal_mark_interview_started(db_session: AsyncSession):
    dal = get_dal(db_session)
    company = Company(name="Test Start Corp")
    db_session.add(company)
    await db_session.flush()
    role = Role(title="DevOps", company_id=company.id)
    db_session.add(role)
    await db_session.flush()

    inv_id = uuid.uuid4()
    inv = await dal.create_interview(
        interview_id=inv_id,
        role_id=role.id,
        user_id=None,
        candidate_name="Bob Jones",
        candidate_email="bob@test.com",
        access_code="TESTCODE01",
        access_code_expires_at=datetime.now(timezone.utc) + timedelta(hours=24),
        token="tok_start_test",
    )

    started_time = datetime.now(timezone.utc)
    await dal.mark_interview_started(
        interview_record=inv,
        candidate_name="Robert Jones",
        candidate_email="bob@test.com",
        started_at=started_time,
    )

    # Re-fetch and verify state
    refetched = await dal.get_interview_by_code("TESTCODE01")
    assert refetched.access_code_used is True
    assert refetched.status == "in_progress"
    assert refetched.candidate_name == "Robert Jones"


@pytest.mark.asyncio
async def test_dal_telemetry_persistence_and_retrieval(db_session: AsyncSession):
    dal = get_dal(db_session)
    company = Company(name="Vision Corp")
    db_session.add(company)
    await db_session.flush()
    role = Role(title="Vision Engineer", company_id=company.id)
    db_session.add(role)
    await db_session.flush()

    inv_id = uuid.uuid4()
    await dal.create_interview(
        interview_id=inv_id,
        role_id=role.id,
        user_id=None,
        candidate_name="Charlie Test",
        candidate_email="charlie@test.com",
        access_code="VISIONCODE",
        access_code_expires_at=datetime.now(timezone.utc) + timedelta(hours=24),
        token="tok_vision",
    )

    events = [
        {
            "event_type": "OFF_SCREEN_GAZE",
            "severity": "low",
            "duration_seconds": 2.5,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "metadata": {"iris_ratio": 0.12},
        },
        {
            "event_type": "HEAD_DOWN",
            "severity": "medium",
            "duration_seconds": 3.8,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "metadata": {"pitch": -22.4},
        },
        {
            "event_type": "MULTIPLE_FACES_DETECTED",
            "severity": "critical",
            "duration_seconds": 1.2,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "metadata": {"faces": 2},
        },
    ]

    saved_count = await dal.record_telemetry_batch(inv_id, events)
    assert saved_count == 3

    fetched_events = await dal.get_telemetry_events(inv_id)
    assert len(fetched_events) == 3
    event_types = [e.event_type for e in fetched_events]
    assert "OFF_SCREEN_GAZE" in event_types
    assert "HEAD_DOWN" in event_types
    assert "MULTIPLE_FACES_DETECTED" in event_types


@pytest.mark.asyncio
async def test_dal_report_save_and_decision_update(db_session: AsyncSession):
    dal = get_dal(db_session)
    company = Company(name="Decision Corp")
    db_session.add(company)
    await db_session.flush()
    role = Role(title="Lead Engineer", company_id=company.id)
    db_session.add(role)
    await db_session.flush()

    inv_id = uuid.uuid4()
    await dal.create_interview(
        interview_id=inv_id,
        role_id=role.id,
        user_id=None,
        candidate_name="Diana Prince",
        candidate_email="diana@test.com",
        access_code="DECISION01",
        access_code_expires_at=datetime.now(timezone.utc) + timedelta(hours=24),
        token="tok_decision",
    )

    report = await dal.save_report(
        interview_id=inv_id,
        overall_score=4.2,
        recommendation="Strong Hire",
        summary="Outstanding technical candidate.",
        rubric_breakdown={"technical": {"score": 4.5}},
        synthesis_details={"strengths": ["Architectural depth"]},
    )
    assert report.overall_score == 4.2
    assert report.recommendation == "Strong Hire"

    # Update human decision
    updated_report = await dal.update_report_decision(
        report_id=report.id,
        human_decision="hired",
        human_notes="Great cultural and technical alignment.",
    )
    assert updated_report.human_decision == "hired"
    assert updated_report.human_notes == "Great cultural and technical alignment."

