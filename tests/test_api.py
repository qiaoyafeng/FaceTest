import base64
import logging
import pytest
from fastapi.testclient import TestClient
from app import config, main, db
from app.config import Settings
from app.engines.registry import Registry
from app.pipeline import Pipeline
from test_pipeline import FakeEngine, picture


@pytest.fixture
def api(tmp_path, monkeypatch):
    assert hasattr(main, "registry"), "API 尚未接入双引擎"
    for name, value in {"DATA_DIR": tmp_path, "DB_PATH": tmp_path / "api.db", "FACES_DIR": tmp_path / "faces", "SNAPSHOTS_DIR": tmp_path / "snapshots"}.items():
        monkeypatch.setattr(config, name, value)
    engines = {n: FakeEngine(n) for n in ("arcsoft", "insightface")}
    reg = Registry(engines)
    monkeypatch.setattr(main, "registry", reg)
    monkeypatch.setattr(main, "pipeline", Pipeline(reg, Settings(quality_enabled=False)))
    from app.sessions import SessionManager
    monkeypatch.setattr(main, "sessions", SessionManager())
    with TestClient(main.app) as client:
        yield client, engines


def register(client):
    return client.post("/api/users", json=dict(name="研究人员", image=base64.b64encode(picture()).decode()))


@pytest.mark.parametrize("failed", [None, "arcsoft", "insightface", "both"])
def test_registration_partial_and_complete_failure(api, failed):
    client, engines = api
    for name, engine in engines.items():
        engine.ready = failed not in (name, "both")
    response = register(client)
    assert response.status_code == (422 if failed == "both" else 201)
    assert db.count_users() == (0 if failed == "both" else 1)
    if failed != "both":
        states = response.json()["engines"]
        assert states["arcsoft"]["ready"] == (failed != "arcsoft")
        assert states["insightface"]["ready"] == (failed != "insightface")
    else:
        assert list(config.FACES_DIR.iterdir()) == []


def test_switch_compare_and_supplement_same_user(api):
    client, engines = api
    engines["insightface"].ready = False
    uid = register(client).json()["id"]
    engines["insightface"].ready = True
    payload = dict(user_id=uid, image=base64.b64encode(picture()).decode(), engine="insightface", check_liveness=False)
    assert client.post("/api/compare", json=payload).json()["reason"] == "feature_missing"
    assert client.post(f"/api/users/{uid}/faces", json=dict(engine="insightface")).status_code == 200
    assert db.count_users() == 1
    result = client.post("/api/compare", json=payload).json()
    assert result["success"] and engines["insightface"].calls[-1] is True
    payload["engine"] = "arcsoft"
    assert client.post("/api/compare", json=payload).json()["success"]
    assert main.pipeline.policy.default_engine == "insightface"


def test_live_session_record_once_and_liveness_rejection(api):
    client, engines = api
    uid = register(client).json()["id"]
    payload = dict(user_id=uid, image=base64.b64encode(picture()).decode(), engine="arcsoft", frame_seq=1)
    engines["arcsoft"].live = 0
    assert not client.post("/api/compare/live", json=payload).json()["success"]
    assert db.list_records() == []
    engines["arcsoft"].live = 1
    result = client.post("/api/compare/live", json=payload).json()
    payload["session_id"] = result["session_id"]
    assert client.post("/api/compare/live", json=payload).json()["record_id"] == result["record_id"]
    assert len(db.list_records()) == 1
    health = client.get("/api/health").json()
    assert set(health["engines"]) == {"arcsoft", "insightface"}
    assert health["default_engine"] == "insightface"
    assert health["sdk"]["engine"] == "insightface"


def test_registration_database_failure_cleans_photo(api, monkeypatch):
    client, _ = api
    def fail(**values):
        raise RuntimeError("保存失败")
    monkeypatch.setattr(db, "create_user", fail)
    with pytest.raises(RuntimeError):
        register(client)
    assert list(config.FACES_DIR.iterdir()) == []


def test_supplement_failure_preserves_existing_feature(api):
    client, engines = api
    uid = register(client).json()["id"]
    original = db.get_template(uid, "insightface", engines["insightface"].status())
    engines["insightface"].faces = 0
    assert client.post(f"/api/users/{uid}/faces", json=dict(engine="insightface")).status_code == 422
    assert db.get_template(uid, "insightface", engines["insightface"].status()) == original


def test_subpath_with_stripping_proxy(api, monkeypatch):
    """nginx 已剥离前缀（proxy_pass .../）：后端收到无前缀路径，静态挂载仍要 200。"""
    client, _ = api
    monkeypatch.setattr(config, "ROOT_PATH", "/ipt/face-check")
    monkeypatch.setattr(main.app, "root_path", "/ipt/face-check")
    page = client.get("/")
    assert page.status_code == 200
    assert "/ipt/face-check/static/app.js" in page.text
    assert client.get("/static/styles.css").status_code == 200
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/api/health").status_code == 200


def test_subpath_with_non_stripping_proxy(api, monkeypatch):
    """nginx 未剥离前缀（proxy_pass 不带尾斜杠）：后端收到带前缀路径也要正常。"""
    client, _ = api
    monkeypatch.setattr(config, "ROOT_PATH", "/ipt/face-check")
    monkeypatch.setattr(main.app, "root_path", "/ipt/face-check")
    assert client.get("/ipt/face-check").status_code == 200
    assert client.get("/ipt/face-check/").status_code == 200
    assert client.get("/ipt/face-check/static/styles.css").status_code == 200
    assert client.get("/ipt/face-check/static/app.js").status_code == 200
    assert client.get("/ipt/face-check/api/health").status_code == 200


def test_failed_request_logs_specific_reason(api, monkeypatch, caplog):
    client, _ = api
    monkeypatch.setattr(main.pipeline, "policy", Settings(quality_enabled=True))
    with caplog.at_level(logging.WARNING, logger="arcface"):
        response = register(client)
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["code"] == "enrollment_failed"
    assert "人脸质量不达标" in detail["message"] and "要求 ≥ 30" in detail["message"]
    for state in detail["engines"].values():
        assert state["code"] == "low_quality"
        assert "清晰度" in state["message"] and "要求 ≥ 30" in state["message"]
    logs = "\n".join(record.getMessage() for record in caplog.records)
    assert "接口失败 POST /api/users -> HTTP 422 code=enrollment_failed" in logs
    assert "注册引擎 arcsoft 未通过 code=low_quality" in logs
    assert "要求 ≥ 30" in logs
    assert db.count_users() == 0


def test_compare_failure_logs_reason(api, caplog):
    client, engines = api
    uid = register(client).json()["id"]
    engines["arcsoft"].score = 0.6
    payload = dict(user_id=uid, image=base64.b64encode(picture()).decode(), engine="arcsoft")
    with caplog.at_level(logging.INFO, logger="arcface"):
        result = client.post("/api/compare", json=payload).json()
    assert result["status"] == "low_similarity"
    assert "相似度 0.6 低于阈值 0.8" in result["message"]
    logs = "\n".join(record.getMessage() for record in caplog.records)
    assert "比对未通过" in logs and "low_similarity" in logs and "低于阈值 0.8" in logs
