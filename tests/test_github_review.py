"""Exercise GitHub acquisition, scanning, and publication with a mocked API."""

from unittest.mock import AsyncMock, patch

import httpx
import pytest

from forgereview.git.github_client import GitHubAppClient
from forgereview.worker.github_review import StaleReview, review_github_pr

SHA = "a" * 40
BLOB = "b" * 40
SOURCE = "print('hello')\n"
DIFF = (
    "diff --git a/src/demo.py b/src/demo.py\n--- /dev/null\n+++ b/src/demo.py\n@@ -0,0 +1 @@\n+"
    + SOURCE
)


@pytest.mark.parametrize("changed_during_review", [False, True])
async def test_github_review_publishes_only_current_revision(changed_during_review):
    reads = 0

    def github(request):
        nonlocal reads
        assert request.headers["Authorization"] == "Bearer installation-token"
        path = request.url.path
        if path.endswith("/files"):
            assert request.url.params["per_page"] == "100"
            return httpx.Response(
                200,
                json=[
                    {"filename": "src/demo.py", "sha": BLOB, "status": "added", "additions": 1},
                ],
            )
        if path.endswith(f"/git/blobs/{BLOB}"):
            return httpx.Response(200, text=SOURCE)
        assert path.endswith("/pulls/12")
        if "diff" in request.headers["Accept"]:
            return httpx.Response(200, text=DIFF)
        reads += 1
        head = "c" * 40 if reads == 3 and changed_during_review else SHA
        return httpx.Response(
            200, json={"head": {"sha": head}, "base": {"sha": "d" * 40}, "changed_files": 1}
        )

    publisher = GitHubAppClient(base_url="https://api.github.com")
    publisher.post_pull_request_review = AsyncMock(return_value={"id": 1})
    async_client = httpx.AsyncClient

    def mocked_client(**kwargs):
        return async_client(transport=httpx.MockTransport(github), **kwargs)

    with patch("forgereview.worker.github_review.httpx.AsyncClient", side_effect=mocked_client):
        if changed_during_review:
            with pytest.raises(StaleReview):
                await review_github_pr(
                    "owner/example",
                    12,
                    token="installation-token",
                    expected_sha=SHA,
                    publisher=publisher,
                )
            publisher.post_pull_request_review.assert_not_awaited()
        else:
            result = await review_github_pr(
                "owner/example",
                12,
                token="installation-token",
                expected_sha=SHA,
                publisher=publisher,
            )
            assert result.scanned_files == ["src/demo.py"]
            assert "PRINT_STATEMENT" in result.findings[0].rule_id
            assert result.review_payload["commit_id"] == SHA
            assert result.github_response == {"id": 1}
            publisher.post_pull_request_review.assert_awaited_once()


async def test_anonymous_api_rate_limit_uses_public_diff():
    def github(request):
        assert "Authorization" not in request.headers
        if request.url.host == "api.github.com":
            return httpx.Response(403, headers={"X-RateLimit-Remaining": "0"})
        if request.url.host == "github.com":
            assert request.url.path == "/owner/example/pull/12.diff"
            return httpx.Response(
                302, headers={"Location": "https://patch-diff.githubusercontent.com/public.diff"}
            )
        if request.url.host == "patch-diff.githubusercontent.com":
            return httpx.Response(200, text=DIFF)
        assert request.url.host == "raw.githubusercontent.com"
        assert request.url.path == f"/owner/example/{SHA}/src/demo.py"
        return httpx.Response(200, text=SOURCE)

    async_client = httpx.AsyncClient

    def mocked_client(**kwargs):
        return async_client(transport=httpx.MockTransport(github), **kwargs)

    with (
        patch("forgereview.worker.github_review.httpx.AsyncClient", side_effect=mocked_client),
        patch("forgereview.worker.github_review._public_head", return_value=SHA) as resolve,
    ):
        result = await review_github_pr("owner/example", 12)

    assert resolve.call_count == 2
    assert result.scanned_files == ["src/demo.py"]
    assert result.review_payload["commit_id"] == SHA
    assert "PRINT_STATEMENT" in result.findings[0].rule_id
