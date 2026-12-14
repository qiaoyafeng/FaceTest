import sqlite3
import pytest
from app import config, db
from app.engines.base import Template


@pytest.fixture
def database(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    db.init_db()
    return config.DB_PATH


def create(templates):
    return db.create_user(name="测试", employee_no=None, department=None, note=None, photo=None, templates=templates)


def test_user_can_have_only_insightface_feature(database):
    assert hasattr(db, "get_template"), "缺少多引擎特征存储"
    value = Template("insightface", "buffalo_l", "hash", b"1234", dtype="float32", dim=1)
    uid = create([value])
    status = dict(model_id="buffalo_l", model_fingerprint="hash", mode="real")
    assert db.get_template(uid, "insightface", status) == value
    assert db.get_template(uid, "arcsoft", status) is None
    assert len(db.list_users()) == 1


def test_user_deletion_removes_all_templates(database):
    assert hasattr(db, "get_template"), "缺少多引擎特征存储"
    uid = create([Template("arcsoft", "v3", "a", b"a"), Template("insightface", "buffalo_l", "b", b"b")])
    db.delete_user(uid)
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT count(*) FROM face_features").fetchone()[0] == 0
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_supplement_preserves_user_and_other_engine(database):
    assert hasattr(db, "save_template"), "缺少补录功能"
    first = Template("arcsoft", "v3", "a", b"a")
    uid = create([first])
    db.save_template(uid, Template("insightface", "buffalo_l", "b", b"b"))
    assert len(db.list_users()) == 1
    assert db.get_template(uid, "arcsoft", dict(model_id="v3", model_fingerprint="a", mode="real")) == first


def test_migration_preserves_old_rows_and_marks_success_unknown(tmp_path, monkeypatch):
    assert hasattr(db, "get_template"), "缺少历史数据迁移"
    path = tmp_path / "legacy.db"
    monkeypatch.setattr(config, "DB_PATH", path)
    legacy = db.SCHEMA.replace("feature       BLOB,", "feature       BLOB NOT NULL,").replace("feature_size  INTEGER,", "feature_size  INTEGER NOT NULL,")
    with sqlite3.connect(path) as connection:
        connection.executescript(legacy)
        connection.execute("INSERT INTO users(name,feature,feature_size,sdk_version,created_at) VALUES('旧人员',?,3,'v3','2026-01-01')", (b"abc",))
        connection.execute("INSERT INTO records(user_id,matched,created_at) VALUES(1,1,'2026-01-01')")
        connection.execute("CREATE INDEX idx_custom_department ON users(department)")
    db.init_db()
    db.init_db()
    assert db.get_user(1)["name"] == "旧人员"
    assert db.list_records()[0]["success"] is None
    assert db.record_stats()["success"] == 0
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT count(*) FROM face_features").fetchone()[0] == 1
        assert connection.execute("SELECT user_id FROM records").fetchone()[0] == 1
        assert connection.execute("SELECT name FROM sqlite_master WHERE name='idx_custom_department'").fetchone()
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    assert path.with_suffix(".pre-v2.bak").exists()


def test_migration_failure_rolls_back_schema_and_rows(tmp_path, monkeypatch):
    path = tmp_path / "rollback.db"
    monkeypatch.setattr(config, "DB_PATH", path)
    legacy = db.SCHEMA.replace("feature       BLOB,", "feature       BLOB NOT NULL,").replace("feature_size  INTEGER,", "feature_size  INTEGER NOT NULL,")
    with sqlite3.connect(path) as connection:
        connection.executescript(legacy)
        connection.execute("INSERT INTO users(name,feature,feature_size,created_at) VALUES('旧人员',?,3,'2026-01-01')", (b"abc",))
        connection.execute("INSERT INTO records(user_id,matched,created_at) VALUES(1,1,'2026-01-01')")
    def fail(*args):
        raise RuntimeError("模拟模板迁移失败")
    monkeypatch.setattr(db, "_insert_template", fail)
    with pytest.raises(RuntimeError, match="迁移失败"):
        db.init_db()
    with sqlite3.connect(path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 0
        assert any(row[1] == "feature" and row[3] == 1 for row in connection.execute("PRAGMA table_info(users)"))
        assert connection.execute("SELECT feature FROM users").fetchone()[0] == b"abc"
        assert connection.execute("SELECT user_id FROM records").fetchone()[0] == 1
        assert not connection.execute("SELECT 1 FROM sqlite_master WHERE name='face_features'").fetchone()
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    assert path.with_suffix(".pre-v2.bak").exists()


def test_supplement_database_failure_preserves_previous_template(database, monkeypatch):
    original = Template("insightface", "buffalo_l", "hash", b"original")
    uid = create([original])
    def fail(*args):
        raise sqlite3.IntegrityError("模拟补录保存失败")
    monkeypatch.setattr(db, "_insert_template", fail)
    with pytest.raises(sqlite3.IntegrityError):
        db.save_template(uid, Template("insightface", "buffalo_l", "hash", b"new"))
    assert db.get_template(uid, "insightface", dict(model_id="buffalo_l", model_fingerprint="hash", mode="real")) == original


def test_template_transaction_rolls_back_on_constraint_error(database):
    assert hasattr(db, "get_template"), "缺少事务特征存储"
    with pytest.raises(Exception):
        create([Template("arcsoft", "v3", "a", b"a"), Template("arcsoft", "v3", "a", b"second")])
    assert db.list_users() == []


def test_record_success_is_final_decision_and_session_unique(database):
    values = dict(user_id=None, user_name=None, matched=True, confidence=.9, threshold=.8,
                  liveness=0, age=None, gender=None, faces_detected=1, snapshot=None,
                  client_ip=None, mode="real", success=False, engine="insightface", session_id="s")
    rid = db.add_record(**values)
    assert db.add_record(**values) == rid
    assert db.list_records()[0]["success"] is False
    assert db.list_records(only_success=True) == []
    assert db.record_stats()["failed"] == 1
