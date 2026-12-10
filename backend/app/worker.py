import logging
from collections.abc import Callable
from threading import Event, Thread

from .db import Database


logger = logging.getLogger(__name__)


class JobError(Exception):
    """An expected failure with a message suitable for the project page."""


def update_job(
    db: Database, job_id: str, *, stage: str, progress: int, detail: str | None = None,
) -> None:
    with db.connect() as conn:
        conn.execute(
            """UPDATE jobs SET stage = ?, progress = ?, detail = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ? AND status = 'running'""",
            (stage, progress, detail, job_id),
        )


class JobWorker:
    def __init__(self, db: Database, handler: Callable[[Database, dict], None]):
        self.db = db
        self.handler = handler
        self._wake = Event()
        self._stop = Event()
        self._thread = Thread(target=self._run, name="cliper-worker")

    def start(self) -> None:
        recovery_message = "The app stopped during this job. Retry to resume the project."
        with self.db.connect() as conn:
            conn.execute(
                """UPDATE projects SET status = 'failed', error = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id IN (SELECT project_id FROM jobs WHERE status = 'running')""",
                (recovery_message,),
            )
            conn.execute(
                """UPDATE jobs SET status = 'failed', error = ?, updated_at = CURRENT_TIMESTAMP
                WHERE status = 'running'""",
                (recovery_message,),
            )
        self._thread.start()

    def wake(self) -> None:
        self._wake.set()

    def stop(self) -> None:
        self._stop.set()
        self.wake()
        self._thread.join()

    def _claim(self) -> dict | None:
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            job = conn.execute(
                """SELECT * FROM jobs WHERE status = 'queued'
                ORDER BY rowid LIMIT 1"""
            ).fetchone()
            if job is None:
                return None
            conn.execute(
                """UPDATE jobs SET status = 'running', updated_at = CURRENT_TIMESTAMP WHERE id = ?""",
                (job["id"],),
            )
            conn.execute(
                """UPDATE projects SET status = 'running', error = NULL, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?""",
                (job["project_id"],),
            )
            return dict(job) | {"status": "running"}

    def _finish(self, job: dict, error: str | None = None) -> None:
        with self.db.connect() as conn:
            if error is None:
                conn.execute(
                    """UPDATE jobs SET status = 'completed', stage = 'ready', progress = 100,
                    detail = NULL, error = NULL, updated_at = CURRENT_TIMESTAMP WHERE id = ?""",
                    (job["id"],),
                )
            else:
                conn.execute(
                    """UPDATE jobs SET status = 'failed', error = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?""",
                    (error, job["id"]),
                )
            conn.execute(
                """UPDATE projects SET status = ?, error = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?""",
                ("ready" if error is None else "failed", error, job["project_id"]),
            )

    def _run(self) -> None:
        while not self._stop.is_set():
            self._wake.clear()
            job = self._claim()
            if job is None:
                self._wake.wait(timeout=1)
                continue

            try:
                self.handler(self.db, job)
            except JobError as exc:
                self._finish(job, str(exc))
            except Exception as exc:
                logger.error("Job %s failed (%s)", job["id"], type(exc).__name__)
                self._finish(job, "An unexpected error stopped this job. Retry to resume the project.")
            else:
                self._finish(job)
