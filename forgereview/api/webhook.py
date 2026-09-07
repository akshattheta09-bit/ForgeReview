"""FastAPI webhook ingress handlers for GitHub Pull Request events."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging

from fastapi import APIRouter, Header, HTTPException, Request, status
from fastapi.responses import JSONResponse

from forgereview.core.config import settings

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Webhooks"])

ALLOWED_PR_ACTIONS = {"opened", "synchronize", "reopened"}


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
    x_hub_signature_256: str | None = Header(default=None, alias="X-Hub-Signature-256"),
    x_github_event: str | None = Header(default=None, alias="X-GitHub-Event"),
) -> JSONResponse:
    """Handle incoming GitHub webhook deliveries.

    - Validates X-Hub-Signature-256 using HMAC-SHA256.
    - Filters for pull_request events with actions: opened, synchronize, reopened.
    - Immediately acknowledges with 202 Accepted and a JSON status receipt.
    """
    body_bytes = await request.body()

    # Verify signature if webhook secret is configured
    secret = settings.github_webhook_secret
    if secret and not verify_github_signature(body_bytes, x_hub_signature_256, secret):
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
    pr_data = payload.get("pull_request", {})
    pr_number = pr_data.get("number") or payload.get("number")
    head_sha = pr_data.get("head", {}).get("sha")
    repo_data = payload.get("repository", {})
    repo_full_name = repo_data.get("full_name")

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
