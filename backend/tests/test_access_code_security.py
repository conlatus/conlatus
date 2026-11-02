import uuid
from datetime import datetime, timezone, timedelta
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from dal import get_dal
from models.company import Company
from models.role import Role
from core.security import create_access_token


@pytest.mark.asyncio
async def test_access_code_lifecycle_and_single_use(client: TestClient, db_session: AsyncSession):
    dal = get_dal(db_session)
    company = Company(name="Security Corp")
    db_session.add(company)
    await db_session.flush()
    role = Role(title="Security Analyst", company_id=company.id)
    db_session.add(role)
    await db_session.flush()

    inv_id = uuid.uuid4()
    access_code = "SECSINGLE1"
    token = "tok_sec_test"
    expires_at = datetime.now(timezone.utc) + timedelta(hours=24)

    await dal.create_interview(
        interview_id=inv_id,
        role_id=role.id,
        user_id=None,
        candidate_name="Pending Candidate",
        candidate_email="applicant@security.com",
        access_code=access_code,
        access_code_expires_at=expires_at,
        token=token,
    )

    # 1. First join succeeds
    res1 = client.post(
        "/interview/join",
        json={
            "interview_code": access_code,
            "candidate_name": "Applicant One",
            "candidate_email": "applicant@security.com",
        },
    )
    assert res1.status_code == 200
    data = res1.json()
    assert data["interview_id"] == str(inv_id)
    assert data["access_token"] is not None

    # 2. Second join with the same access code is rejected (single-use enforcement)
    res2 = client.post(
        "/interview/join",
        json={
            "interview_code": access_code,
            "candidate_name": "Applicant One",
            "candidate_email": "applicant@security.com",
        },
    )
    assert res2.status_code == 400
    assert "already been used" in res2.json().get("detail", "")


@pytest.mark.asyncio
async def test_access_code_expiration_enforcement(client: TestClient, db_session: AsyncSession):
    dal = get_dal(db_session)
    company = Company(name="Expiry Corp")
    db_session.add(company)
    await db_session.flush()
    role = Role(title="QA Tester", company_id=company.id)
    db_session.add(role)
    await db_session.flush()

    inv_id = uuid.uuid4()
    access_code = "EXPIRED01"
    token = "tok_exp_test"
    # Set expiration in the past
    past_expiry = datetime.now(timezone.utc) - timedelta(minutes=10)

    await dal.create_interview(
        interview_id=inv_id,
        role_id=role.id,
        user_id=None,
        candidate_name="Expired Candidate",
        candidate_email="expired@test.com",
        access_code=access_code,
        access_code_expires_at=past_expiry,
        token=token,
    )

    # Attempt to join should be blocked with 400
    res = client.post(
        "/interview/join",
        json={
            "interview_code": access_code,
            "candidate_name": "Expired Candidate",
            "candidate_email": "expired@test.com",
        },
    )
    assert res.status_code == 400
    assert "expired" in res.json().get("detail", "").lower()


@pytest.mark.asyncio
async def test_access_code_email_binding(client: TestClient, db_session: AsyncSession):
    dal = get_dal(db_session)
    company = Company(name="Binding Corp")
    db_session.add(company)
    await db_session.flush()
    role = Role(title="Backend Dev", company_id=company.id)
    db_session.add(role)
    await db_session.flush()

    inv_id = uuid.uuid4()
    access_code = "BINDING01"
    token = "tok_bind_test"
    future_expiry = datetime.now(timezone.utc) + timedelta(hours=24)

    await dal.create_interview(
        interview_id=inv_id,
        role_id=role.id,
        user_id=None,
        candidate_name="Target Candidate",
        candidate_email="target@company.com",
        access_code=access_code,
        access_code_expires_at=future_expiry,
        token=token,
    )

    # Attempting to join with an impostor email
    res = client.post(
        "/interview/join",
        json={
            "interview_code": access_code,
            "candidate_name": "Impostor Candidate",
            "candidate_email": "impostor@company.com",
        },
    )
    assert res.status_code == 403
    assert "specifically for a different candidate email" in res.json().get("detail", "")

