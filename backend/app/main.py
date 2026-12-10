import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.agent.recovery import recover_interrupted_agent_tasks
from app.api.router import api_router
from app.core.config import get_settings
from app.db.session import (
    DatabaseConfigurationError,
    dispose_database_engine,
    get_db,
)

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_application: FastAPI):
    try:
        if get_settings().database_url:
            recover_interrupted_agent_tasks()
        yield
    finally:
        dispose_database_engine()


async def database_error_response(
    _request: Request,
    _exception: Exception,
) -> JSONResponse:
    logger.error("Database operation failed.")
    return JSONResponse(
        status_code=503,
        content={"status": "unavailable", "detail": "Database is unavailable."},
    )


def create_app() -> FastAPI:
    settings = get_settings()
    application = FastAPI(title=settings.app_name, lifespan=lifespan)
    application.add_exception_handler(SQLAlchemyError, database_error_response)
    application.add_exception_handler(DatabaseConfigurationError, database_error_response)

    @application.get("/health", tags=["health"])
    def render_health_check(db: Session = Depends(get_db)) -> dict[str, str]:
        db.execute(text("SELECT 1"))
        return {"status": "ok"}

    application.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.frontend_origin],
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-CSRF-Token"],
    )
    application.include_router(api_router, prefix=settings.api_prefix)
    return application


app = create_app()
