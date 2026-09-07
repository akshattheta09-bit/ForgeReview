"""Unit tests for GitHub App client, RS256 JWT generation, and batch review submission."""

from unittest.mock import AsyncMock, MagicMock

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from forgereview.core.models import Finding, Severity
from forgereview.git.github_client import (
    GitHubAppClient,
    format_review_comment,
    format_summary_markdown,
)


@pytest.fixture(scope="module")
def rsa_key_pair() -> tuple[str, str]:
    """Generate temporary RSA private and public PEM keys for test JWT operations."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    public_pem = key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("utf-8")
    return private_pem, public_pem


class TestGitHubAppAuthentication:
    """Tests for GitHub App RS256 JWT generation and token exchange."""

    def test_generate_app_jwt_valid(self, rsa_key_pair: tuple[str, str]) -> None:
        private_pem, public_pem = rsa_key_pair
        client = GitHubAppClient(app_id="123456", private_key=private_pem)

        token = client.generate_app_jwt(expiration_seconds=300)
        decoded = jwt.decode(token, public_pem, algorithms=["RS256"])

        assert decoded["iss"] == "123456"
        assert decoded["exp"] - decoded["iat"] == 360  # 300 + 60 drift allowance

    def test_generate_app_jwt_missing_credentials_raises(self) -> None:
        client = GitHubAppClient(app_id=None, private_key=None)
        with pytest.raises(ValueError, match="GITHUB_APP_ID and private key are required"):
            client.generate_app_jwt()

    @pytest.mark.asyncio
    async def test_get_installation_access_token(self, rsa_key_pair: tuple[str, str]) -> None:
        private_pem, _ = rsa_key_pair
        client = GitHubAppClient(app_id="123456", private_key=private_pem)

        mock_http = AsyncMock(spec=httpx.AsyncClient)
        mock_response = MagicMock()
        mock_response.status_code = 201
        mock_response.json.return_value = {
            "token": "ghs_mocked_installation_access_token",
            "expires_at": "2026-09-07T16:00:00Z",
        }
        mock_http.post.return_value = mock_response

        # First call: exchanges JWT for token
        token1 = await client.get_installation_access_token(installation_id=98765, client=mock_http)
        assert token1 == "ghs_mocked_installation_access_token"
        assert mock_http.post.call_count == 1

        # Second call: uses cached token
        token2 = await client.get_installation_access_token(installation_id=98765, client=mock_http)
        assert token2 == token1
        assert mock_http.post.call_count == 1  # Not called again


class TestReviewFormatting:
    """Tests for GitHub review comment formatting and summary generation."""

    def test_format_review_comment_single_line(self) -> None:
        finding = Finding(
            tool="ruff",
            rule_id="F401",
            file_path="src/utils.py",
            line_number=5,
            severity=Severity.LOW,
            raw_message="'sys' imported but unused",
            suggested_fix="import os",
        )

        comment = format_review_comment(finding)
        assert comment["path"] == "src/utils.py"
        assert comment["line"] == 5
        assert comment["side"] == "RIGHT"
        assert "start_line" not in comment
        assert "F401 (ruff)" in comment["body"]
        assert "```suggestion\nimport os\n```" in comment["body"]

    def test_format_review_comment_multi_line(self) -> None:
        finding = Finding(
            tool="bandit",
            rule_id="B101",
            file_path="src/auth.py",
            line_number=40,
            end_line_number=45,
            severity=Severity.HIGH,
            raw_message="Use of assert in authentication logic",
        )

        comment = format_review_comment(finding)
        assert comment["path"] == "src/auth.py"
        assert comment["line"] == 45
        assert comment["start_line"] == 40
        assert comment["start_side"] == "RIGHT"
        assert comment["side"] == "RIGHT"

    def test_format_summary_markdown(self) -> None:
        findings = [
            Finding(tool="t", rule_id="B105", file_path="x.py", line_number=1, severity=Severity.CRITICAL, raw_message="m"),
            Finding(tool="t", rule_id="F401", file_path="y.py", line_number=2, severity=Severity.LOW, raw_message="m"),
        ]

        markdown = format_summary_markdown(findings)
        assert "ForgeReview Security & Code Quality Report" in markdown
        assert "BLOCKED" in markdown
        assert "Total Findings:** `2`" in markdown
        assert "CRITICAL | 1" in markdown
        assert "LOW | 1" in markdown


class TestPostPullRequestReview:
    """Tests for batch review submission over HTTP."""

    @pytest.mark.asyncio
    async def test_post_pull_request_review_success(self) -> None:
        client = GitHubAppClient(installation_token="ghs_test_token_123")

        mock_http = AsyncMock(spec=httpx.AsyncClient)
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "id": 112233,
            "state": "COMMENTED",
            "body": "Report body",
        }
        mock_http.post.return_value = mock_response

        findings = [
            Finding(
                tool="bandit",
                rule_id="B101",
                file_path="src/auth.py",
                line_number=10,
                severity=Severity.HIGH,
                raw_message="Dangerous assert",
            )
        ]

        result = await client.post_pull_request_review(
            repo_full_name="org/repo",
            pr_number=99,
            commit_sha="c0ffee123456",
            findings=findings,
            client=mock_http,
        )

        assert result["id"] == 112233
        assert mock_http.post.call_count == 1

        call_args, call_kwargs = mock_http.post.call_args
        assert call_args[0] == "https://api.github.com/repos/org/repo/pulls/99/reviews"
        payload = call_kwargs["json"]
        assert payload["commit_id"] == "c0ffee123456"
        assert payload["event"] == "COMMENT"
        assert len(payload["comments"]) == 1
        assert payload["comments"][0]["path"] == "src/auth.py"

    @pytest.mark.asyncio
    async def test_post_pull_request_review_missing_token_raises(self) -> None:
        client = GitHubAppClient(installation_token=None)
        with pytest.raises(ValueError, match="An installation access token"):
            await client.post_pull_request_review(
                repo_full_name="org/repo",
                pr_number=1,
                commit_sha="sha",
                findings=[],
            )
