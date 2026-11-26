"""End-to-end integration test running the complete ForgeReview pipeline on a sample project."""

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from forgereview.ai.enricher import AIEnricher
from forgereview.core.models import Severity
from forgereview.git.github_client import GitHubAppClient
from forgereview.worker.pipeline import run_review_pipeline


@pytest.fixture
def dummy_project(tmp_path: Path) -> tuple[Path, str]:
    """Create a temporary dummy project containing intentional security and code flaws."""
    src_dir = tmp_path / "src"
    src_dir.mkdir(parents=True, exist_ok=True)
    service_file = src_dir / "service.py"

    code_content = (
        "def handle_user_request(db_cursor, user_id: int):\n"
        "    print(f'Processing request for user {user_id}')\n"
        "    try:\n"
        "        query = f'SELECT * FROM users WHERE id = {user_id}'\n"
        "        db_cursor.execute(query)\n"
        "        return db_cursor.fetchall()\n"
        "    except:\n"
        "        return None\n"
    )
    service_file.write_text(code_content, encoding="utf-8")

    # Unified diff creating src/service.py with lines 1-8 added
    patch_text = (
        "diff --git a/src/service.py b/src/service.py\n"
        "new file mode 100644\n"
        "index 0000000..1111111\n"
        "--- /dev/null\n"
        "+++ b/src/service.py\n"
        "@@ -0,0 +1,8 @@\n"
        "+def handle_user_request(db_cursor, user_id: int):\n"
        "+    print(f'Processing request for user {user_id}')\n"
        "+    try:\n"
        "+        query = f'SELECT * FROM users WHERE id = {user_id}'\n"
        "+        db_cursor.execute(query)\n"
        "+        return db_cursor.fetchall()\n"
        "+    except:\n"
        "+        return None\n"
    )

    return tmp_path, patch_text


@pytest.mark.asyncio
async def test_end_to_end_pipeline(dummy_project: tuple[Path, str]) -> None:
    repo_path, patch_text = dummy_project

    # 1. Mock Gemini AI client
    mock_gemini_client = MagicMock()
    mock_gemini_response = MagicMock()
    mock_gemini_response.text = json.dumps({
        "short_explanation": "Direct interpolation of user input into SQL commands creates a critical SQL injection vulnerability.",
        "suggested_fix": "db_cursor.execute('SELECT * FROM users WHERE id = %s', (user_id,))",
    })
    mock_gemini_client.models.generate_content.return_value = mock_gemini_response

    mock_ai_enricher = AIEnricher(client=mock_gemini_client)

    # 2. Mock GitHub App client
    mock_github_client = MagicMock(spec=GitHubAppClient)
    mock_github_client.get_installation_access_token = AsyncMock(return_value="ghs_mock_token")
    mock_github_client.post_pull_request_review = AsyncMock(return_value={
        "id": 999888,
        "state": "COMMENTED",
        "html_url": "https://github.com/acme/project/pull/1#pullrequestreview-999888",
    })

    # 3. Execute the full review pipeline
    result = await run_review_pipeline(
        repo_path=repo_path,
        patch_text=patch_text,
        repo_full_name="acme/project",
        pr_number=1,
        commit_sha="fedcba9876543210",
        installation_id=12345,
        github_client=mock_github_client,
        ai_enricher=mock_ai_enricher,
        submit_to_github=True,
    )

    # 4. Verify Findings Detection and Mapping
    # Collect line numbers and rules
    detected_lines = {f.line_number for f in result.findings}
    rule_ids_combined = " ".join(f.rule_id for f in result.findings)

    # Flaw 1: print statement at line 2
    assert 2 in detected_lines
    assert "PRINT_STATEMENT" in rule_ids_combined
    print_finding = next(f for f in result.findings if f.line_number == 2)
    assert print_finding.severity == Severity.LOW

    # Flaw 2: SQL injection f-string at line 4
    assert 4 in detected_lines
    assert "DANGEROUS_SQL_FSTRING" in rule_ids_combined
    sql_finding = next(f for f in result.findings if f.line_number == 4)
    assert sql_finding.severity == Severity.HIGH
    # Verified AI enrichment on HIGH finding
    assert "critical SQL injection" in sql_finding.raw_message
    assert sql_finding.suggested_fix is not None
    assert "db_cursor.execute" in sql_finding.suggested_fix

    # Flaw 3: Bare except clause at line 7
    assert 7 in detected_lines
    assert "BARE_EXCEPT" in rule_ids_combined
    bare_except_finding = next(f for f in result.findings if f.line_number == 7)
    assert bare_except_finding.severity == Severity.MEDIUM

    # 5. Verify Deduplication
    # Assert there is at most one finding per line
    lines_list = [f.line_number for f in result.findings]
    assert len(lines_list) == len(set(lines_list)), "Multiple findings on the same line were not deduplicated"

    # 6. Verify Ranking (Severity: HIGH line 4 comes before MEDIUM line 7, before LOW line 2)
    severities = [f.severity for f in result.findings]
    assert severities[0] in {Severity.CRITICAL, Severity.HIGH}

    # 7. Verify Review Summary and Markdown
    assert result.summary.total_findings == len(result.findings)
    assert "ForgeReview Security & Code Quality Report" in result.summary_markdown
    assert "HIGH" in result.summary_markdown

    # 8. Verify Review Payload for GitHub
    payload = result.review_payload
    assert payload["commit_id"] == "fedcba9876543210"
    assert payload["event"] == "COMMENT"
    assert "## ForgeReview Security & Code Quality Report" in payload["body"]
    assert len(payload["comments"]) == len(result.findings)

    # Validate each inline comment structure
    for comment in payload["comments"]:
        assert comment["path"] == "src/service.py"
        assert comment["side"] == "RIGHT"
        assert isinstance(comment["line"], int)
        assert len(comment["body"]) > 0

    # 9. Verify GitHub Submission Call
    assert mock_github_client.post_pull_request_review.call_count == 1
    call_kwargs = mock_github_client.post_pull_request_review.call_args.kwargs
    assert call_kwargs["repo_full_name"] == "acme/project"
    assert call_kwargs["pr_number"] == 1
    assert call_kwargs["commit_sha"] == "fedcba9876543210"
    assert call_kwargs["token"] == "ghs_mock_token"
    assert result.github_response["id"] == 999888


async def test_file_counts_include_findings_beyond_display_limit(dummy_project):
    repo_path, patch_text = dummy_project
    result = await run_review_pipeline(repo_path, patch_text, max_comments=1)
    assert len(result.findings) == 1
    assert sum(result.file_findings["src/service.py"].values()) == result.summary.total_findings
    assert result.summary.total_findings > len(result.findings)
