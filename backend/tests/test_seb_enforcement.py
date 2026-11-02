import hashlib
import pytest
from fastapi.testclient import TestClient
from core.config import settings


def test_seb_bypassed_mode_allows_standard_browser(client: TestClient):
    """
    Verifies that when BYPASS_SEB_CHECK=True, standard browser requests
    to /interview routes are permitted without getting blocked by a 403.
    """
    settings.BYPASS_SEB_CHECK = True
    settings.DEV_SKIP_SEB = True

    # Details is public regardless
    res_details = client.get("/interview/details/demo")
    assert res_details.status_code == 200

    # Protected endpoint should not return 403 SEB error (returns 401 unauthenticated without token)
    res_protected = client.post("/interview/start", json={"interview_id": "demo-session"})
    assert res_protected.status_code != 403


def test_seb_enforced_mode_blocks_without_header(client: TestClient):
    """
    Verifies that when BYPASS_SEB_CHECK=False, protected interview routes
    strictly reject requests lacking the Safe Exam Browser header.
    """
    settings.BYPASS_SEB_CHECK = False
    settings.DEV_SKIP_SEB = False
    settings.SEB_CONFIG_KEY = "test_seb_key_12345"

    try:
        # Request without x-safeexambrowser-configkeyhash
        res = client.post("/interview/start", json={"interview_id": "test-id"})
        assert res.status_code == 403
        assert "Safe Exam Browser required" in res.json().get("detail", "")
    finally:
        # Re-enable bypass so other tests aren't affected
        settings.BYPASS_SEB_CHECK = True
        settings.DEV_SKIP_SEB = True


def test_seb_enforced_mode_accepts_valid_config_hash(client: TestClient):
    """
    Verifies that when valid SHA256(URL + SEB_CONFIG_KEY) is sent,
    the request passes SEBMiddleware validation.
    """
    settings.BYPASS_SEB_CHECK = False
    settings.DEV_SKIP_SEB = False
    test_key = "test_seb_secret_key"
    settings.SEB_CONFIG_KEY = test_key

    try:
        url = "http://testserver/interview/join"
        expected_hash = hashlib.sha256((url + test_key).encode()).hexdigest()

        # Send with valid SEB hash header
        res = client.post(
            "/interview/join",
            json={
                "interview_code": "demo",
                "candidate_name": "Test Candidate",
                "candidate_email": "candidate@example.com",
            },
            headers={"x-safeexambrowser-configkeyhash": expected_hash},
        )
        # Should not be blocked by 403
        assert res.status_code != 403
    finally:
        settings.BYPASS_SEB_CHECK = True
        settings.DEV_SKIP_SEB = True


def test_seb_config_file_endpoint(client: TestClient):
    """Verifies that /seb/config.seb correctly serves the SEB configuration."""
    res = client.get("/seb/config.seb")
    assert res.status_code == 200
    assert res.headers.get("content-type") == "application/octet-stream"
    assert "conlatus.seb" in res.headers.get("content-disposition", "")
    assert len(res.content) > 0

