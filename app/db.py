"""SQLite 持久化：人员（含人脸特征 BLOB）与比对记录。"""

from __future__ import annotations

import sqlite3
import json
import hashlib
from .engines.base import Template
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
    feature       BLOB,
    feature_size  INTEGER,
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


FEATURE_SCHEMA = """
CREATE TABLE IF NOT EXISTS face_features (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    engine TEXT NOT NULL, mode TEXT NOT NULL, model_id TEXT NOT NULL,
    model_fingerprint TEXT NOT NULL, dtype TEXT NOT NULL, dim INTEGER NOT NULL,
    feature BLOB NOT NULL, created_at TEXT NOT NULL,
    UNIQUE(user_id, engine, mode, model_fingerprint)
)
"""
RECORD_COLUMNS = {
    "success": "INTEGER", "engine": "TEXT", "model_id": "TEXT",
    "model_fingerprint": "TEXT", "reason": "TEXT", "config_fingerprint": "TEXT",
    "stages": "TEXT", "metrics": "TEXT", "session_id": "TEXT", "elapsed_ms": "REAL",
}


def init_db() -> None:
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _connect() as connection:
        exists = connection.execute("SELECT 1 FROM sqlite_master WHERE name='users'").fetchone()
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if exists and version < 2:
            backup_path = config.DB_PATH.with_suffix(".pre-v2.bak")
            if backup_path.exists():
                raise RuntimeError("已有迁移备份且数据库未迁移，请先检查上次迁移状态")
            with sqlite3.connect(backup_path) as backup:
                connection.backup(backup)
        if version >= 2:
            return
        if not exists:
            connection.executescript(SCHEMA)
        # 在事务外关闭外键，重建 users 时不触发 records 的 SET NULL。
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute("BEGIN IMMEDIATE")
        try:
            before = tuple(connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in ("users", "records"))
            columns = connection.execute("PRAGMA table_info(users)").fetchall()
            if any(row[1] == "feature" and row[3] for row in columns):
                connection.execute(SCHEMA.split(";")[0].replace("IF NOT EXISTS users", "users_v2"))
                connection.execute("INSERT INTO users_v2 SELECT * FROM users")
                indexes = connection.execute("SELECT sql FROM sqlite_master WHERE type='index' AND tbl_name='users' AND sql IS NOT NULL").fetchall()
                connection.execute("DROP TABLE users")
                connection.execute("ALTER TABLE users_v2 RENAME TO users")
                for row in indexes:
                    connection.execute(row[0])
            connection.execute(FEATURE_SCHEMA)
            record_columns = {row[1] for row in connection.execute("PRAGMA table_info(records)")}
            for name, kind in RECORD_COLUMNS.items():
                if name not in record_columns:
                    connection.execute(f"ALTER TABLE records ADD COLUMN {name} {kind}")
            connection.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_records_session ON records(session_id) WHERE session_id IS NOT NULL")
            for row in connection.execute("SELECT * FROM users WHERE feature IS NOT NULL"):
                model = row["sdk_version"] or "unknown"
                # 只有可证明的模拟格式使用 mock，其他未知版本永不匹配当前模型。
                mode = "mock" if model.lower().startswith("mock") else "real"
                fingerprint = hashlib.sha256(f"arcsoft:{model}:{mode}".encode()).hexdigest()
                _insert_template(connection, row["id"], Template("arcsoft", model, fingerprint, bytes(row["feature"]), mode, "float32" if mode == "mock" else "opaque", 1024 if mode == "mock" else 0))
            after = tuple(connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in ("users", "records"))
            if before != after or connection.execute("PRAGMA foreign_key_check").fetchall():
                raise RuntimeError("数据库迁移完整性校验失败")
            connection.execute("PRAGMA user_version=2")
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.execute("PRAGMA foreign_keys=ON")


def _insert_template(connection, user_id, template):
    connection.execute("INSERT INTO face_features(user_id,engine,mode,model_id,model_fingerprint,dtype,dim,feature,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                       (user_id, template.engine, template.mode, template.model_id, template.model_fingerprint, template.dtype, template.dim, template.feature, now_text()))


def get_template(user_id, engine, status):
    with _connect() as connection:
        row = connection.execute("SELECT * FROM face_features WHERE user_id=? AND engine=? AND mode=? AND model_id=? AND model_fingerprint=?",
                                 (user_id, engine, status.get("mode", "real"), status.get("model_id"), status.get("model_fingerprint"))).fetchone()
    return Template(row["engine"], row["model_id"], row["model_fingerprint"], bytes(row["feature"]), row["mode"], row["dtype"], row["dim"]) if row else None


def save_template(user_id, template):
    with _connect() as connection:
        connection.execute("DELETE FROM face_features WHERE user_id=? AND engine=? AND mode=? AND model_fingerprint=?",
                           (user_id, template.engine, template.mode, template.model_fingerprint))
        _insert_template(connection, user_id, template)


def feature_states(user_id):
    with _connect() as connection:
        rows = connection.execute("SELECT engine,mode,model_id,model_fingerprint,dtype,dim,created_at FROM face_features WHERE user_id=?", (user_id,)).fetchall()
    return [dict(row) for row in rows]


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
        "features": feature_states(row["id"]),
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
    feature: bytes | None = None,
    sdk_version: str | None = None,
    photo: str | None = None,
    templates: list[Template] | None = None,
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
                sqlite3.Binary(feature) if feature else None,
                len(feature) if feature else None,
                sdk_version,
                photo,
                now_text(),
            ),
        )
        user_id = int(cursor.lastrowid)
        for template in templates or []:
            _insert_template(connection, user_id, template)
        return user_id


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
    success: bool | None = None,
    engine: str | None = None,
    model_id: str | None = None,
    model_fingerprint: str | None = None,
    reason: str | None = None,
    config_fingerprint: str | None = None,
    stages: dict | None = None,
    metrics: dict | None = None,
    session_id: str | None = None,
    elapsed_ms: float | None = None,
) -> int:
    with _connect() as connection:
        cursor = connection.execute(
            """
            INSERT INTO records (user_id, user_name, matched, confidence, threshold, liveness,
                                 age, gender, faces_detected, snapshot, client_ip, mode, created_at,
                                 success, engine, model_id, model_fingerprint, reason, config_fingerprint,
                                 stages, metrics, session_id, elapsed_ms)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(session_id) WHERE session_id IS NOT NULL DO NOTHING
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
                int(success) if success is not None else None, engine, model_id, model_fingerprint,
                reason, config_fingerprint, json.dumps(stages or {}, ensure_ascii=False),
                json.dumps(metrics or {}, ensure_ascii=False), session_id, elapsed_ms,
            ),
        )
        if session_id:
            return int(connection.execute("SELECT id FROM records WHERE session_id=?", (session_id,)).fetchone()[0])
        return int(cursor.lastrowid)


def _record_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "user_id": row["user_id"],
        "user_name": row["user_name"],
        "matched": bool(row["matched"]),
        "success": bool(row["success"]) if row["success"] is not None else None,
        "engine": row["engine"], "model_id": row["model_id"],
        "model_fingerprint": row["model_fingerprint"], "reason": row["reason"],
        "config_fingerprint": row["config_fingerprint"], "session_id": row["session_id"],
        "stages": json.loads(row["stages"] or "{}"), "metrics": json.loads(row["metrics"] or "{}"),
        "elapsed_ms": row["elapsed_ms"],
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
        clauses.append("success = 1 AND mode = 'real'")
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
            "SELECT COUNT(*) AS n FROM records WHERE success = 1 AND mode = 'real'"
        ).fetchone()["n"]
        today_success = connection.execute(
            "SELECT COUNT(*) AS n FROM records WHERE success = 1 AND mode = 'real' AND created_at LIKE ?",
            (f"{today}%",),
        ).fetchone()["n"]
        failed = connection.execute("SELECT COUNT(*) FROM records WHERE success = 0").fetchone()[0]
        unknown = connection.execute("SELECT COUNT(*) FROM records WHERE success IS NULL").fetchone()[0]
        simulated = connection.execute("SELECT COUNT(*) FROM records WHERE mode='mock'").fetchone()[0]
        users = connection.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]
    return {
        "total": int(total),
        "success": int(success),
        "failed": int(failed),
        "unknown": int(unknown),
        "simulated": int(simulated),
        "today_success": int(today_success),
        "users": int(users),
    }


def photo_path(filename: str) -> Path:
    return config.FACES_DIR / filename
