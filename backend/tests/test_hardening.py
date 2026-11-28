"""
Regression tests for production hardening.

Covers: HttpOnly/secure cookies, token-type separation, no self-service admin
escalation, session ownership, bounded caches, request correlation headers, and
the operational health endpoints.
"""

import time
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from core.cache import TTLCache
from core.security import create_access_token, create_interview_token, decode_token
from core.session import session_store


# ---------------------------------------------------------------------------
# Operational endpoints & request correlation
# ---------------------------------------------------------------------------
def test_health_endpoints(client: TestClient):
    live = client.get("/livez")
    assert live.status_code == 200
    assert live.json()["status"] == "alive"

    ready = client.get("/readyz")
    assert ready.status_code == 200
    assert ready.json()["database"] is True

    health = client.get("/health")
    assert health.status_code == 200
    body = health.json()
    assert body["status"] == "ok"
    assert body["checks"]["database"] == "ok"
    assert "sessions" in body


def test_request_id_header_is_echoed_and_generated(client: TestClient):
    generated = client.get("/", headers={})
    assert generated.headers.get("x-request-id")

    echoed = client.get("/", headers={"X-Request-ID": "client-supplied-123"})
    assert echoed.headers["x-request-id"] == "client-supplied-123"


def test_security_headers_present(client: TestClient):
    resp = client.get("/")
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["x-frame-options"] == "DENY"
    assert "content-security-policy" in resp.headers


# ---------------------------------------------------------------------------
# Auth cookies & token purpose
# ---------------------------------------------------------------------------
def test_login_sets_httponly_cookie(client: TestClient, seed_test_data):
    resp = client.post(
        "/api/v1/auth/login",
        json={"email": "admin@test.com", "password": "adminpass123"},
    )
    assert resp.status_code == 200
    set_cookie = resp.headers.get("set-cookie", "")
    assert "auth_token=" in set_cookie
    assert "HttpOnly" in set_cookie
    assert "SameSite=lax" in set_cookie or "SameSite=Lax" in set_cookie


def test_refresh_token_cannot_be_used_as_bearer(client: TestClient, seed_test_data):
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "admin@test.com", "password": "adminpass123"},
    )
    refresh_token = login.json()["refresh_token"]

    resp = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {refresh_token}"})
    assert resp.status_code == 401


def test_interview_token_cannot_access_admin_routes(client: TestClient):
    token = create_interview_token(interview_id=str(uuid.uuid4()), candidate_email="c@test.com")
    resp = client.get("/admin/overview", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 401


def test_self_registration_cannot_grant_admin(client: TestClient, db_session: AsyncSession):
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": "sneaky@test.com",
            "password": "SecurePassword123!",
            "full_name": "Sneaky User",
            "role": "admin",
        },
    )
    assert resp.status_code == 201
    assert resp.json()["user"]["role"] == "recruiter"


def test_refresh_flow_rotates_and_enforces_type(client: TestClient, seed_test_data):
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "admin@test.com", "password": "adminpass123"},
    )
    refresh_token = login.json()["refresh_token"]

    refreshed = client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_token})
    assert refreshed.status_code == 200
    new_access = refreshed.json()["access_token"]
    assert decode_token(new_access, expected_type="access")["sub"]

    # Access tokens must not be accepted for refresh.
    bad = client.post("/api/v1/auth/refresh", json={"refresh_token": new_access})
    assert bad.status_code == 401


def test_decode_token_enforces_expected_type():
    from fastapi import HTTPException

    access = create_access_token({"sub": str(uuid.uuid4()), "email": "a@b.c"})
    with pytest.raises(HTTPException) as excinfo:
        decode_token(access, expected_type="refresh")
    assert excinfo.value.status_code == 401


# ---------------------------------------------------------------------------
# Session ownership
# ---------------------------------------------------------------------------
def _start_session(client: TestClient, headers: dict, interview_id: str | None = None) -> str:
    payload = {"candidate_id": "candidate-ownership"}
    if interview_id:
        payload["interview_id"] = interview_id
    resp = client.post("/interview/start", json=payload, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()["session_id"]


def test_session_bound_to_interview_token(client: TestClient):
    interview_id = str(uuid.uuid4())
    owner_headers = {
        "Authorization": f"Bearer {create_interview_token(interview_id, 'owner@test.com')}"
    }
    session_id = _start_session(client, owner_headers, interview_id=interview_id)

    # A token for a different interview cannot drive this session.
    other_headers = {
        "Authorization": f"Bearer {create_interview_token(str(uuid.uuid4()), 'other@test.com')}"
    }
    resp = client.get(f"/interview/{session_id}/status", headers=other_headers)
    assert resp.status_code == 403

    ok = client.get(f"/interview/{session_id}/status", headers=owner_headers)
    assert ok.status_code == 200


# ---------------------------------------------------------------------------
# Resource limits
# ---------------------------------------------------------------------------
def test_oversized_audio_upload_rejected(client: TestClient, candidate_headers, monkeypatch):
    from core.config import settings

    monkeypatch.setattr(settings, "MAX_AUDIO_UPLOAD_BYTES", 1024)
    session_id = _start_session(client, candidate_headers)

    big = b"x" * (5 * 1024)
    resp = client.post(
        f"/interview/{session_id}/audio-message",
        headers=candidate_headers,
        files={"file": ("audio.webm", big, "audio/webm")},
    )
    assert resp.status_code == 413


def test_telemetry_batch_cap(client: TestClient, candidate_headers, monkeypatch):
    from core.config import settings

    monkeypatch.setattr(settings, "MAX_TELEMETRY_EVENTS_PER_BATCH", 2)
    session_id = _start_session(client, candidate_headers)

    events = [
        {"event_type": "NO_FACE_IN_FRAME", "severity": "low", "duration_seconds": 1.0}
        for _ in range(5)
    ]
    resp = client.post(
        f"/interview/{session_id}/telemetry",
        headers=candidate_headers,
        json={"events": events},
    )
    assert resp.status_code == 413


def test_telemetry_accepted_within_cap(client: TestClient, candidate_headers, db_session):
    session_id = _start_session(client, candidate_headers)
    events = [
        {"event_type": "OFF_SCREEN_GAZE", "severity": "medium", "duration_seconds": 2.0}
    ]
    resp = client.post(
        f"/interview/{session_id}/telemetry",
        headers=candidate_headers,
        json={"events": events},
    )
    assert resp.status_code == 200
    assert resp.json()["events_recorded"] == 1


def test_admin_settings_read_write_for_staff(client: TestClient, recruiter_headers, admin_headers):
    """Recruiters and admins may read/write process-wide settings; anonymous cannot."""
    current = client.get("/admin/settings", headers=admin_headers).json()

    unauthorized = client.post("/admin/settings", json={**current, "rubric_threshold": 4.9})
    assert unauthorized.status_code == 401

    recruiter_update = client.post(
        "/admin/settings",
        headers=recruiter_headers,
        json={**current, "rubric_threshold": 3.5},
    )
    assert recruiter_update.status_code == 200

    allowed = client.post(
        "/admin/settings",
        headers=admin_headers,
        json={**current, "rubric_threshold": 3.25},
    )
    assert allowed.status_code == 200
    assert allowed.json()["rubric_threshold"] == 3.25


def test_candidate_list_pagination_params(client: TestClient, admin_headers):
    resp = client.get("/admin/candidates?limit=5&offset=0", headers=admin_headers)
    assert resp.status_code == 200
    assert isinstance(resp.json(), list)

    invalid = client.get("/admin/candidates?limit=10000", headers=admin_headers)
    assert invalid.status_code == 422


# ---------------------------------------------------------------------------
# Bounded caches
# ---------------------------------------------------------------------------
def test_ttl_cache_evicts_lru():
    cache: TTLCache[str, int] = TTLCache(max_size=3, default_ttl=60)
    for i in range(3):
        cache.set(f"k{i}", i)

    cache.get("k0")          # k0 becomes most-recently used
    cache.set("k3", 3)       # evicts k1 (least recently used)

    assert "k0" in cache
    assert "k1" not in cache
    assert len(cache) == 3


def test_ttl_cache_expires_and_purges():
    cache: TTLCache[str, int] = TTLCache(max_size=10, default_ttl=0.01)
    cache.set("short", 1)
    time.sleep(0.02)

    assert "short" not in cache
    cache.set("short", 2)
    time.sleep(0.02)
    assert cache.purge_expired() == 1


def test_session_store_roundtrip_and_bounds():
    store_sizes = session_store.stats()
    assert store_sizes["max_size"] >= 1

    session = session_store.create_session(candidate_id="cache-test", interview_id="int-123")
    assert session.interview_id == "int-123"
    assert session_store.get_session(session.session_id) is not None
    assert session_store.delete_session(session.session_id) is True
    assert session_store.get_session(session.session_id) is None


# ---------------------------------------------------------------------------
# Multi-tenant isolation
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_recruiter_cannot_see_other_company(
    client: TestClient, db_session: AsyncSession, seed_test_data, admin_headers, recruiter_headers
):
    """A recruiter only sees interviews belonging to their own company."""
    from models.company import Company
    from models.interview import Interview
    from models.role import Role

    other_company = Company(name="Other Corp")
    db_session.add(other_company)
    await db_session.flush()

    other_role = Role(title="Backend Engineer", company_id=other_company.id)
    db_session.add(other_role)
    await db_session.flush()

    foreign_interview = Interview(
        id=uuid.uuid4(),
        role_id=other_role.id,
        candidate_name="Foreign Candidate",
        candidate_email="foreign@other.com",
        token="tok_foreign_1",
        status="completed",
    )
    db_session.add(foreign_interview)
    await db_session.commit()

    # Seeded recruiter/admin belong to "Test Acme Labs" - the foreign interview
    # must not appear in their pipeline.
    listed = client.get("/admin/candidates", headers=recruiter_headers)
    assert listed.status_code == 200
    names = [c["candidate_name"] for c in listed.json()]
    assert "Foreign Candidate" not in names

    detail = client.get(f"/admin/candidates/{foreign_interview.id}", headers=recruiter_headers)
    assert detail.status_code == 404

    retrigger = client.post(f"/admin/candidates/{foreign_interview.id}/retrigger", headers=recruiter_headers)
    assert retrigger.status_code == 404


# ---------------------------------------------------------------------------
# Invite lifecycle
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_join_claims_placeholder_candidate_row(
    client: TestClient, db_session: AsyncSession, seed_test_data, admin_headers
):
    """A generated invite starts as 'Pending Candidate' and is claimed on join."""
    from models.interview import Interview
    from models.role import Role

    role = Role(
        title="Invite Role",
        description="Invite test role",
        company_id=seed_test_data["company"].id,
    )
    db_session.add(role)
    await db_session.flush()

    interview_id = uuid.uuid4()
    db_session.add(
        Interview(
            id=interview_id,
            role_id=role.id,
            candidate_name="Pending Candidate",
            candidate_email=f"candidate-{str(interview_id)[:8]}@applicant.com",
            token=f"tok_{uuid.uuid4().hex[:10]}",
            status="created",
        )
    )
    await db_session.commit()

    join = client.post(
        "/interview/join",
        json={
            "interview_code": str(interview_id),
            "candidate_name": "Real Candidate",
            "candidate_email": "real.candidate@dev.io",
        },
    )
    assert join.status_code == 200

    listed = client.get("/admin/candidates?search=real.candidate", headers=admin_headers)
    assert listed.status_code == 200
    rows = listed.json()
    assert len(rows) == 1
    assert rows[0]["candidate_name"] == "Real Candidate"
    assert rows[0]["candidate_email"] == "real.candidate@dev.io"


@pytest.mark.asyncio
async def test_join_does_not_overwrite_claimed_candidate(
    client: TestClient, db_session: AsyncSession, seed_test_data
):
    """A row already claimed by another candidate keeps its identity."""
    from models.interview import Interview
    from models.role import Role

    role = Role(title="Claimed Role", company_id=seed_test_data["company"].id)
    db_session.add(role)
    await db_session.flush()

    interview_id = uuid.uuid4()
    db_session.add(
        Interview(
            id=interview_id,
            role_id=role.id,
            candidate_name="Original Owner",
            candidate_email="owner@dev.io",
            token=f"tok_{uuid.uuid4().hex[:10]}",
            status="in_progress",
        )
    )
    await db_session.commit()

    join = client.post(
        "/interview/join",
        json={
            "interview_code": str(interview_id),
            "candidate_name": "Impostor",
            "candidate_email": "impostor@dev.io",
        },
    )
    assert join.status_code == 200

    from sqlalchemy import select

    row = (
        await db_session.execute(select(Interview).where(Interview.id == interview_id))
    ).scalar_one()
    assert row.candidate_name == "Original Owner"
    assert row.candidate_email == "owner@dev.io"
