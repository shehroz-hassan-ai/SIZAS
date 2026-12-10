import logging
from collections.abc import Generator
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings

logger = logging.getLogger(__name__)


class DatabaseConfigurationError(RuntimeError):
    pass


def postgres_url(database_url: str | URL | None) -> URL:
    if not database_url:
        raise DatabaseConfigurationError("DATABASE_URL must be configured.")
    try:
        url = (
            database_url
            if isinstance(database_url, URL)
            else make_url(database_url)
        )
    except ArgumentError:
        raise DatabaseConfigurationError("DATABASE_URL is invalid.") from None

    if url.drivername in {"postgres", "postgresql"}:
        url = url.set(drivername="postgresql+psycopg")
    if url.drivername != "postgresql+psycopg":
        raise DatabaseConfigurationError(
            "DATABASE_URL must use PostgreSQL with the Psycopg 3 driver."
        )
    return url


def get_database_url() -> str:
    return postgres_url(get_settings().database_url).render_as_string(hide_password=False)


def create_database_engine(
    database_url: str | None,
    *,
    pool_size: int = 5,
    max_overflow: int = 10,
    pool_timeout: int = 30,
    pool_recycle: int = 1800,
) -> Engine:
    url = postgres_url(database_url)
    return create_engine(
        url,
        pool_pre_ping=True,
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_timeout=pool_timeout,
        pool_recycle=pool_recycle,
    )


@lru_cache(maxsize=1)
def get_session_factory() -> sessionmaker[Session]:
    settings = get_settings()
    try:
        engine = create_database_engine(
            settings.database_url,
            pool_size=settings.database_pool_size,
            max_overflow=settings.database_max_overflow,
            pool_timeout=settings.database_pool_timeout_seconds,
            pool_recycle=settings.database_pool_recycle_seconds,
        )
    except DatabaseConfigurationError:
        raise
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def dispose_database_engine() -> None:
    if get_session_factory.cache_info().currsize == 0:
        return
    factory = get_session_factory()
    engine = factory.kw["bind"]
    if isinstance(engine, Engine):
        engine.dispose()
    get_session_factory.cache_clear()


def get_db() -> Generator[Session, None, None]:
    try:
        db = get_session_factory()()
    except DatabaseConfigurationError:
        logger.error("Database configuration is missing or invalid.")
        raise
    except SQLAlchemyError:
        logger.error("Database session could not be created.")
        raise DatabaseConfigurationError("Database is unavailable.") from None
    try:
        yield db
    finally:
        db.close()
