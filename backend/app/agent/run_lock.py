import hashlib
import logging
import threading
from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)
_local_locks: dict[str, threading.Lock] = {}
_local_locks_guard = threading.Lock()


class TaskExecutionLockError(RuntimeError):
    pass


class TaskAlreadyRunningError(TaskExecutionLockError):
    pass


@contextmanager
def task_execution_lock(db: Session, task_id: str) -> Iterator[None]:
    bind = db.get_bind()
    if bind.dialect.name != "postgresql":
        with _local_locks_guard:
            lock = _local_locks.setdefault(task_id, threading.Lock())
        if not lock.acquire(blocking=False):
            raise TaskAlreadyRunningError("This task is already running.")
        try:
            yield
        finally:
            lock.release()
        return

    engine = getattr(bind, "engine", bind)
    url = engine.url.set(drivername="postgresql").render_as_string(
        hide_password=False
    )
    lock_key = int.from_bytes(
        hashlib.sha256(task_id.encode("utf-8")).digest()[:8],
        byteorder="big",
        signed=True,
    )
    connection: psycopg.Connection[dict[str, object]] | None = None
    try:
        connection = psycopg.connect(
            url,
            autocommit=True,
            prepare_threshold=0,
            row_factory=dict_row,
        )
        result = connection.execute(
            "SELECT pg_try_advisory_lock(%s) AS locked",
            (lock_key,),
        ).fetchone()
    except psycopg.Error as exc:
        logger.error(
            "Could not acquire the PostgreSQL task execution lock.",
            extra={"task_id": task_id, "error_type": type(exc).__name__},
        )
        raise TaskExecutionLockError(
            "Task execution is temporarily unavailable."
        ) from None
    if result is None or result["locked"] is not True:
        connection.close()
        raise TaskExecutionLockError("This task is already running.")
    try:
        yield
    finally:
        if connection is not None:
            try:
                connection.execute(
                    "SELECT pg_advisory_unlock(%s)",
                    (lock_key,),
                )
            except psycopg.Error:
                logger.exception(
                    "Could not release the PostgreSQL task execution lock.",
                    extra={"task_id": task_id},
                )
            connection.close()
