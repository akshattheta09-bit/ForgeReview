"""Unit tests for FastAPI GitHub webhook handler and signature verification."""

import hashlib
import hmac
import json
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from forgereview.api.app import app

client = TestClient(app)

TEST_SECRET = "super_secret_webhook_key_123"


def create_signature(payload_bytes: bytes, secret: str = TEST_SECRET) -> str:
    """Helper to generate valid X-Hub-Signature-256 header."""
    digest = hmac.new(secret.encode("utf-8"), payload_bytes, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


@pytest.fixture
def app_credentials(monkeypatch, tmp_path):
    from forgereview.core.config import settings

    monkeypatch.setattr(settings, "github_app_id", "123")
    monkeypatch.setattr(settings, "github_app_private_key_path", tmp_path / "app.pem")


class TestWebhookEndpoint:
    """Tests for POST /webhook/github endpoint."""

    @patch("forgereview.api.webhook.settings.github_webhook_secret", TEST_SECRET)
    def test_valid_signature_pull_request_opened(self, app_credentials) -> None:
        payload = {
            "action": "opened",
            "installation": {"id": 123},
            "number": 42,
            "pull_request": {
                "number": 42,
                "head": {"sha": "c0ffee1234567890"},
            },
            "repository": {
                "full_name": "owner/repo",
            },
        }
        body = json.dumps(payload).encode("utf-8")
        headers = {
            "X-Hub-Signature-256": create_signature(body, TEST_SECRET),
            "X-GitHub-Event": "pull_request",
            "Content-Type": "application/json",
        }

        with (
            patch("forgereview.api.webhook.GitHubAppClient") as publisher_cls,
            patch("forgereview.api.webhook.review_github_pr", new_callable=AsyncMock) as review,
        ):
            publisher = publisher_cls.return_value
            publisher.get_installation_access_token = AsyncMock(return_value="test-token")
            response = client.post("/webhook/github", content=body, headers=headers)
            assert client.post("/webhook/github", content=body, headers=headers).json() == {
                "status": "duplicate"
            }
            review.assert_awaited_once_with(
                "owner/repo",
                42,
                token="test-token",
                expected_sha="c0ffee1234567890",
                publisher=publisher,
            )
        assert response.status_code == 202
        data = response.json()
        assert data["status"] == "queued"
        assert data["pr"] == 42
        assert data["sha"] == "c0ffee1234567890"
        assert data["action"] == "opened"
        assert data["repository"] == "owner/repo"

    @patch("forgereview.api.webhook.settings.github_webhook_secret", TEST_SECRET)
    def test_valid_signature_synchronize_and_reopened(self, app_credentials) -> None:
        for action in ["synchronize", "reopened"]:
            payload = {
                "action": action,
                "installation": {"id": 123},
                "pull_request": {"number": 15, "head": {"sha": "sha_val"}},
                "repository": {"full_name": "owner/repo"},
            }
            body = json.dumps(payload).encode("utf-8")
            headers = {
                "X-Hub-Signature-256": create_signature(body, TEST_SECRET),
                "X-GitHub-Event": "pull_request",
                "X-GitHub-Delivery": f"delivery-{action}",
                "Content-Type": "application/json",
            }
            with patch(
                "forgereview.api.webhook.run_webhook_review", new_callable=AsyncMock
            ) as task:
                response = client.post("/webhook/github", content=body, headers=headers)
                task.assert_awaited_once()
            assert response.status_code == 202
            assert response.json()["status"] == "queued"
            assert response.json()["action"] == action

    @patch("forgereview.api.webhook.settings.github_webhook_secret", TEST_SECRET)
    def test_invalid_signature_rejected(self) -> None:
        payload = {"action": "opened"}
        body = json.dumps(payload).encode("utf-8")
        headers = {
            "X-Hub-Signature-256": "sha256=invalid_hex_digest_999999",
            "X-GitHub-Event": "pull_request",
            "Content-Type": "application/json",
        }

        response = client.post("/webhook/github", content=body, headers=headers)
        assert response.status_code == 401
        assert "Invalid or missing" in response.json()["detail"]

    @patch("forgereview.api.webhook.settings.github_webhook_secret", TEST_SECRET)
    def test_missing_signature_rejected(self) -> None:
        payload = {"action": "opened"}
        body = json.dumps(payload).encode("utf-8")
        headers = {
            "X-GitHub-Event": "pull_request",
            "Content-Type": "application/json",
        }

        response = client.post("/webhook/github", content=body, headers=headers)
        assert response.status_code == 401

    @patch("forgereview.api.webhook.settings.github_webhook_secret", TEST_SECRET)
    def test_ping_event_responds_ok(self) -> None:
        payload = {"zen": "Keep it logically awesome."}
        body = json.dumps(payload).encode("utf-8")
        headers = {
            "X-Hub-Signature-256": create_signature(body, TEST_SECRET),
            "X-GitHub-Event": "ping",
            "Content-Type": "application/json",
        }

        response = client.post("/webhook/github", content=body, headers=headers)
        assert response.status_code == 200
        assert response.json() == {"status": "ok", "message": "Pong"}

    @patch("forgereview.api.webhook.settings.github_webhook_secret", TEST_SECRET)
    def test_ignored_pr_action(self) -> None:
        payload = {
            "action": "closed",
            "pull_request": {"number": 1},
        }
        body = json.dumps(payload).encode("utf-8")
        headers = {
            "X-Hub-Signature-256": create_signature(body, TEST_SECRET),
            "X-GitHub-Event": "pull_request",
            "Content-Type": "application/json",
        }

        response = client.post("/webhook/github", content=body, headers=headers)
        assert response.status_code == 200
        assert response.json()["status"] == "ignored"

    @patch("forgereview.api.webhook.settings.github_webhook_secret", TEST_SECRET)
    def test_ignored_non_pr_event(self) -> None:
        payload = {"ref": "refs/heads/main"}
        body = json.dumps(payload).encode("utf-8")
        headers = {
            "X-Hub-Signature-256": create_signature(body, TEST_SECRET),
            "X-GitHub-Event": "push",
            "Content-Type": "application/json",
        }

        response = client.post("/webhook/github", content=body, headers=headers)
        assert response.status_code == 200
        assert response.json()["status"] == "ignored"

    @patch("forgereview.api.webhook.settings.github_webhook_secret", TEST_SECRET)
    def test_malformed_json_payload(self) -> None:
        body = b"not valid json {"
        headers = {
            "X-Hub-Signature-256": create_signature(body, TEST_SECRET),
            "X-GitHub-Event": "pull_request",
            "Content-Type": "application/json",
        }

        response = client.post("/webhook/github", content=body, headers=headers)
        assert response.status_code == 400
        assert "Malformed JSON" in response.json()["detail"]

    @patch("forgereview.api.webhook.settings.github_webhook_secret", None)
    def test_webhook_without_secret_configured(self) -> None:
        payload = {
            "action": "opened",
            "pull_request": {"number": 7, "head": {"sha": "sha7"}},
        }
        body = json.dumps(payload).encode("utf-8")
        headers = {
            "X-GitHub-Event": "pull_request",
            "Content-Type": "application/json",
        }

        response = client.post("/webhook/github", content=body, headers=headers)
        assert response.status_code == 503

    def test_health_check_endpoint(self) -> None:
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json() == {"status": "healthy"}
