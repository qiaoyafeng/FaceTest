import base64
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
