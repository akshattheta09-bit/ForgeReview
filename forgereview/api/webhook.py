"""FastAPI webhook ingress handlers for GitHub Pull Request events."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
from collections import OrderedDict

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Request, status
from fastapi.responses import JSONResponse

from forgereview.core.config import settings
from forgereview.git.github_client import GitHubAppClient
from forgereview.worker.github_review import StaleReview, review_github_pr

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Webhooks"])

ALLOWED_PR_ACTIONS = {"opened", "synchronize", "reopened"}
active_reviews: set[tuple] = set()
completed_reviews: OrderedDict[tuple, None] = OrderedDict()


async def run_webhook_review(key: tuple, repo: str, pr: int, sha: str, installation: int) -> None:
    try:
        publisher = GitHubAppClient()
        token = await publisher.get_installation_access_token(installation)
        await review_github_pr(repo, pr, token=token, expected_sha=sha, publisher=publisher)
        logger.info("Published review for %s #%s at %s", repo, pr, sha)
    except StaleReview:
        logger.info("Skipped outdated review for %s #%s at %s", repo, pr, sha)
    except Exception:
        logger.exception("Review failed for %s #%s at %s", repo, pr, sha)
        return
    finally:
        active_reviews.discard(key)
    completed_reviews[key] = None
    if len(completed_reviews) > 1024:
        completed_reviews.popitem(last=False)


def verify_github_signature(
    payload_bytes: bytes,
    signature_header: str | None,
    secret: str,
) -> bool:
    """Verify HMAC-SHA256 signature against raw request bytes using constant-time comparison."""
    if not signature_header or not signature_header.startswith("sha256="):
        return False

    computed_digest = hmac.new(
        secret.encode("utf-8"),
        payload_bytes,
        hashlib.sha256,
    ).hexdigest()

    expected_signature = f"sha256={computed_digest}"
    return hmac.compare_digest(expected_signature, signature_header)


@router.post("/webhook/github", status_code=status.HTTP_202_ACCEPTED)
async def handle_github_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    x_hub_signature_256: str | None = Header(default=None, alias="X-Hub-Signature-256"),
    x_github_event: str | None = Header(default=None, alias="X-GitHub-Event"),
) -> JSONResponse:
    """Handle incoming GitHub webhook deliveries.

    - Validates X-Hub-Signature-256 using HMAC-SHA256.
    - Filters for pull_request events with actions: opened, synchronize, reopened.
    - Immediately acknowledges with 202 Accepted and a JSON status receipt.
    """
    body_bytes = await request.body()

    secret = settings.github_webhook_secret
    if not secret:
        raise HTTPException(status_code=503, detail="GitHub webhook secret is not configured")
    if not verify_github_signature(body_bytes, x_hub_signature_256, secret):
        logger.warning("Rejected webhook due to invalid or missing HMAC signature.")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing X-Hub-Signature-256 signature",
        )

    # Decode JSON payload
    try:
        payload = json.loads(body_bytes.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as err:
        logger.error("Failed to parse JSON body from webhook request: %s", err)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Malformed JSON payload",
        ) from err
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Expected a JSON object")

    # Handle GitHub webhook handshake ping
    if x_github_event == "ping":
        logger.info("Received GitHub ping event. Webhook is healthy.")
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={"status": "ok", "message": "Pong"},
        )

    # Filter for pull_request event
    if x_github_event != "pull_request":
        logger.info("Ignoring non-pull_request event: %s", x_github_event)
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={"status": "ignored", "reason": f"Unhandled event type: {x_github_event}"},
        )

    action = payload.get("action")
    if action not in ALLOWED_PR_ACTIONS:
        logger.info("Ignoring pull_request with action: %s", action)
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={"status": "ignored", "reason": f"Unhandled PR action: {action}"},
        )

    # Extract target metadata for pipeline execution
    pr_data = payload.get("pull_request") or {}
    pr_number = pr_data.get("number") or payload.get("number")
    head_sha = pr_data.get("head", {}).get("sha")
    repo_data = payload.get("repository", {})
    repo_full_name = repo_data.get("full_name")
    installation_id = (payload.get("installation") or {}).get("id")
    if (
        not isinstance(pr_number, int)
        or pr_number < 1
        or not isinstance(head_sha, str)
        or not head_sha
        or not isinstance(repo_full_name, str)
        or not repo_full_name
        or not isinstance(installation_id, int)
        or installation_id < 1
    ):
        raise HTTPException(
            status_code=400, detail="Missing GitHub pull request or installation metadata"
        )
    if not settings.github_app_id or not settings.github_app_private_key_path:
        raise HTTPException(status_code=503, detail="GitHub App credentials are not configured")

    # Reopening the same commit still deserves a review if GitHub sends a new delivery.
    delivery = request.headers.get("X-GitHub-Delivery")
    key = (
        installation_id,
        repo_full_name,
        pr_number,
        head_sha,
        delivery if action == "reopened" else None,
    )
    if key in active_reviews or key in completed_reviews:
        return JSONResponse(status_code=200, content={"status": "duplicate"})
    active_reviews.add(key)
    background_tasks.add_task(
        run_webhook_review, key, repo_full_name, pr_number, head_sha, installation_id
    )

    logger.info(
        "Queued PR review for repo=%s PR=#%s action=%s sha=%s",
        repo_full_name,
        pr_number,
        action,
        head_sha,
    )

    return JSONResponse(
        status_code=status.HTTP_202_ACCEPTED,
        content={
            "status": "queued",
            "pr": pr_number,
            "sha": head_sha,
            "action": action,
            "repository": repo_full_name,
        },
    )
