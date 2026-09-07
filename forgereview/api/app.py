"""FastAPI application factory and root routing configuration."""

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from forgereview.api.webhook import router as webhook_router


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    application = FastAPI(
        title="ForgeReview API",
        version="0.1.0",
        description="Automated code review assistant for GitHub Pull Requests",
    )

    application.include_router(webhook_router)

    @application.get("/health", tags=["Health"])
    async def health_check() -> JSONResponse:
        return JSONResponse(content={"status": "healthy"})

    return application


app = create_app()
