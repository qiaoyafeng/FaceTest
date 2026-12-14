"""SQLite 持久化：人员（含人脸特征 BLOB）与比对记录。"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT    NOT NULL,
    employee_no   TEXT,
    department    TEXT,
    note          TEXT,
    feature       BLOB    NOT NULL,
    feature_size  INTEGER NOT NULL,
    sdk_version   TEXT,
    photo         TEXT,
    created_at    TEXT    NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_users_employee_no
    ON users(employee_no)
    WHERE employee_no IS NOT NULL AND employee_no <> '';

CREATE TABLE IF NOT EXISTS records (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id        INTEGER,
    user_name      TEXT,
    matched        INTEGER NOT NULL DEFAULT 0,
    confidence     REAL    NOT NULL DEFAULT 0,
    threshold      REAL    NOT NULL DEFAULT 0,
    liveness       INTEGER,
    age            INTEGER,
    gender         TEXT,
    faces_detected INTEGER,
    snapshot       TEXT,
    client_ip      TEXT,
    mode           TEXT    NOT NULL DEFAULT 'real',
    created_at     TEXT    NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_records_created_at ON records(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_records_user_id ON records(user_id);
"""


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _connect() -> sqlite3.Connection:
    connection = sqlite3.connect(config.DB_PATH, timeout=15)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    return connection


def init_db() -> None:
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _connect() as connection:
        connection.executescript(SCHEMA)


# ------------------------------------------------------------------ 人员
def _user_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "employee_no": row["employee_no"],
        "department": row["department"],
        "note": row["note"],
        "photo": row["photo"],
        "photo_url": f"/media/faces/{row['photo']}" if row["photo"] else None,
        "feature_size": row["feature_size"],
        "sdk_version": row["sdk_version"],
        "created_at": row["created_at"],
    }


def list_users(search: str = "") -> list[dict[str, Any]]:
    query = "SELECT * FROM users"
    params: list[Any] = []
    if search:
        query += " WHERE name LIKE ? OR employee_no LIKE ? OR department LIKE ?"
        like = f"%{search}%"
        params = [like, like, like]
    query += " ORDER BY id DESC"
    with _connect() as connection:
        rows = connection.execute(query, params).fetchall()
    return [_user_row(row) for row in rows]


def get_user(user_id: int) -> dict[str, Any] | None:
    with _connect() as connection:
        row = connection.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    return dict(row) if row else None


def create_user(
    *,
    name: str,
    employee_no: str | None,
    department: str | None,
    note: str | None,
    feature: bytes,
    sdk_version: str,
    photo: str | None,
) -> int:
    with _connect() as connection:
        cursor = connection.execute(
            """
            INSERT INTO users (name, employee_no, department, note, feature, feature_size,
                               sdk_version, photo, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                name,
                employee_no or None,
                department or None,
                note or None,
                sqlite3.Binary(feature),
                len(feature),
                sdk_version,
                photo,
                now_text(),
            ),
        )
        return int(cursor.lastrowid)


def delete_user(user_id: int) -> tuple[bool, str | None]:
    with _connect() as connection:
        row = connection.execute("SELECT photo FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None:
            return False, None
        connection.execute("DELETE FROM users WHERE id = ?", (user_id,))
    return True, row["photo"]


def count_users() -> int:
    with _connect() as connection:
        row = connection.execute("SELECT COUNT(*) AS n FROM users").fetchone()
    return int(row["n"])


# ------------------------------------------------------------------ 记录
def add_record(
    *,
    user_id: int | None,
    user_name: str | None,
    matched: bool,
    confidence: float,
    threshold: float,
    liveness: int | None,
    age: int | None,
    gender: str | None,
    faces_detected: int | None,
    snapshot: str | None,
    client_ip: str | None,
    mode: str,
) -> int:
    with _connect() as connection:
        cursor = connection.execute(
            """
            INSERT INTO records (user_id, user_name, matched, confidence, threshold, liveness,
                                 age, gender, faces_detected, snapshot, client_ip, mode, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                user_name,
                1 if matched else 0,
                round(float(confidence), 6),
                round(float(threshold), 6),
                liveness,
                age,
                gender,
                faces_detected,
                snapshot,
                client_ip,
                mode,
                now_text(),
            ),
        )
        return int(cursor.lastrowid)


def _record_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "user_id": row["user_id"],
        "user_name": row["user_name"],
        "matched": bool(row["matched"]),
        "confidence": round(float(row["confidence"]), 4),
        "threshold": round(float(row["threshold"]), 4),
        "liveness": row["liveness"],
        "age": row["age"],
        "gender": row["gender"],
        "faces_detected": row["faces_detected"],
        "snapshot_url": f"/media/snapshots/{row['snapshot']}" if row["snapshot"] else None,
        "mode": row["mode"],
        "created_at": row["created_at"],
    }


def list_records(
    *,
    limit: int = 100,
    only_success: bool = False,
    user_id: int | None = None,
) -> list[dict[str, Any]]:
    query = "SELECT * FROM records"
    clauses: list[str] = []
    params: list[Any] = []
    if only_success:
        clauses.append("matched = 1")
    if user_id is not None:
        clauses.append("user_id = ?")
        params.append(user_id)
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    query += " ORDER BY created_at DESC, id DESC LIMIT ?"
    params.append(max(1, min(limit, 1000)))
    with _connect() as connection:
        rows = connection.execute(query, params).fetchall()
    return [_record_row(row) for row in rows]


def record_stats() -> dict[str, int]:
    today = datetime.now().strftime("%Y-%m-%d")
    with _connect() as connection:
        total = connection.execute("SELECT COUNT(*) AS n FROM records").fetchone()["n"]
        success = connection.execute(
            "SELECT COUNT(*) AS n FROM records WHERE matched = 1"
        ).fetchone()["n"]
        today_success = connection.execute(
            "SELECT COUNT(*) AS n FROM records WHERE matched = 1 AND created_at LIKE ?",
            (f"{today}%",),
        ).fetchone()["n"]
        users = connection.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]
    return {
        "total": int(total),
        "success": int(success),
        "failed": int(total) - int(success),
        "today_success": int(today_success),
        "users": int(users),
    }


def photo_path(filename: str) -> Path:
    return config.FACES_DIR / filename
