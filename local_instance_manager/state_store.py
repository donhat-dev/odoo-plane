"""SQLite-backed state store for instance locks and waiting queue."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
import sqlite3
from typing import Iterator


@dataclass(slots=True)
class LockState:
    """Materialized lock state for one managed instance."""

    lock: str
    holder: str | None
    operation: str | None
    queue: list[str]


class SqliteStateStore:
    """Cross-process lock store using SQLite transactions."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def get_lock_state(self, instance_id: str) -> LockState:
        """Read the current lock snapshot for one instance."""

        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT lock_status, holder, operation
                FROM instance_locks
                WHERE instance_id = ?
                """,
                (instance_id,),
            ).fetchone()
            queue_rows = connection.execute(
                """
                SELECT holder
                FROM lock_queue
                WHERE instance_id = ?
                ORDER BY id ASC
                """,
                (instance_id,),
            ).fetchall()
        if row is None:
            return LockState(lock="free", holder=None, operation=None, queue=[])
        return LockState(
            lock=str(row["lock_status"]),
            holder=row["holder"],
            operation=row["operation"],
            queue=[str(item["holder"]) for item in queue_rows],
        )

    def acquire_lock(self, instance_id: str, holder: str, operation: str) -> LockState:
        """Acquire the lock or enqueue the requester in FIFO order."""

        with self._transaction() as connection:
            self._ensure_instance_row(connection, instance_id)
            row = self._get_lock_row(connection, instance_id)
            if row["lock_status"] == "free":
                connection.execute(
                    "DELETE FROM lock_queue WHERE instance_id = ? AND holder = ?",
                    (instance_id, holder),
                )
                connection.execute(
                    """
                    UPDATE instance_locks
                    SET lock_status = 'hold', holder = ?, operation = ?, updated_at = ?
                    WHERE instance_id = ?
                    """,
                    (holder, operation, self._timestamp(), instance_id),
                )
            elif row["holder"] == holder:
                connection.execute(
                    "DELETE FROM lock_queue WHERE instance_id = ? AND holder = ?",
                    (instance_id, holder),
                )
                connection.execute(
                    """
                    UPDATE instance_locks
                    SET operation = ?, updated_at = ?
                    WHERE instance_id = ?
                    """,
                    (operation, self._timestamp(), instance_id),
                )
            else:
                connection.execute(
                    """
                    INSERT INTO lock_queue (instance_id, holder, operation, requested_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(instance_id, holder)
                    DO UPDATE SET operation = excluded.operation
                    """,
                    (instance_id, holder, operation, self._timestamp()),
                )
        return self.get_lock_state(instance_id)

    def release_lock(self, instance_id: str, holder: str, force: bool = False) -> LockState:
        """Release the lock and promote the next queued holder if present."""

        with self._transaction() as connection:
            self._ensure_instance_row(connection, instance_id)
            row = self._get_lock_row(connection, instance_id)
            if row["lock_status"] == "free":
                return self._read_lock_state_in_tx(connection, instance_id)
            if not force and row["holder"] not in (None, holder):
                raise RuntimeError("lock-held-by-other")

            next_holder = connection.execute(
                """
                SELECT id, holder, operation
                FROM lock_queue
                WHERE instance_id = ?
                ORDER BY id ASC
                LIMIT 1
                """,
                (instance_id,),
            ).fetchone()
            if next_holder is None:
                connection.execute(
                    """
                    UPDATE instance_locks
                    SET lock_status = 'free', holder = NULL, operation = NULL, updated_at = ?
                    WHERE instance_id = ?
                    """,
                    (self._timestamp(), instance_id),
                )
            else:
                connection.execute(
                    "DELETE FROM lock_queue WHERE id = ?",
                    (int(next_holder["id"]),),
                )
                connection.execute(
                    """
                    UPDATE instance_locks
                    SET lock_status = 'hold', holder = ?, operation = ?, updated_at = ?
                    WHERE instance_id = ?
                    """,
                    (
                        str(next_holder["holder"]),
                        next_holder["operation"] or "busy",
                        self._timestamp(),
                        instance_id,
                    ),
                )
            return self._read_lock_state_in_tx(connection, instance_id)

    def claim_action(self, instance_id: str, holder: str, action: str, force: bool = False) -> bool:
        """Atomically gate a lifecycle action behind the lock authority."""

        if force:
            return False
        with self._transaction() as connection:
            self._ensure_instance_row(connection, instance_id)
            row = self._get_lock_row(connection, instance_id)
            if row["lock_status"] == "free":
                connection.execute(
                    """
                    UPDATE instance_locks
                    SET lock_status = 'hold', holder = ?, operation = ?, updated_at = ?
                    WHERE instance_id = ?
                    """,
                    (holder, f"action:{action}", self._timestamp(), instance_id),
                )
                return True
            if row["holder"] != holder:
                raise RuntimeError("lock-held-by-other")
            return False

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS instance_locks (
                    instance_id TEXT PRIMARY KEY,
                    lock_status TEXT NOT NULL DEFAULT 'free',
                    holder TEXT,
                    operation TEXT,
                    updated_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS lock_queue (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    instance_id TEXT NOT NULL,
                    holder TEXT NOT NULL,
                    operation TEXT,
                    requested_at TEXT NOT NULL,
                    UNIQUE(instance_id, holder)
                )
                """
            )
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_lock_queue_instance_id
                ON lock_queue(instance_id, id)
                """
            )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute("PRAGMA synchronous = NORMAL")
        return connection

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _ensure_instance_row(self, connection: sqlite3.Connection, instance_id: str) -> None:
        connection.execute(
            """
            INSERT INTO instance_locks (instance_id, lock_status, holder, operation, updated_at)
            VALUES (?, 'free', NULL, NULL, ?)
            ON CONFLICT(instance_id) DO NOTHING
            """,
            (instance_id, self._timestamp()),
        )

    def _get_lock_row(self, connection: sqlite3.Connection, instance_id: str) -> sqlite3.Row:
        row = connection.execute(
            """
            SELECT lock_status, holder, operation
            FROM instance_locks
            WHERE instance_id = ?
            """,
            (instance_id,),
        ).fetchone()
        if row is None:
            raise RuntimeError(f"Missing lock row for {instance_id}")
        return row

    def _read_lock_state_in_tx(self, connection: sqlite3.Connection, instance_id: str) -> LockState:
        row = self._get_lock_row(connection, instance_id)
        queue_rows = connection.execute(
            """
            SELECT holder
            FROM lock_queue
            WHERE instance_id = ?
            ORDER BY id ASC
            """,
            (instance_id,),
        ).fetchall()
        return LockState(
            lock=str(row["lock_status"]),
            holder=row["holder"],
            operation=row["operation"],
            queue=[str(item["holder"]) for item in queue_rows],
        )

    def _timestamp(self) -> str:
        return datetime.now(UTC).isoformat(timespec="seconds")
