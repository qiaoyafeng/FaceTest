"""浏览器验收专用 fake 服务，只写 .tmp，不代表真实活体或模型精度。"""
import base64
from dataclasses import replace
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
(ROOT / ".tmp").mkdir(exist_ok=True)
DATA = Path(tempfile.mkdtemp(prefix="browser-fixture-", dir=ROOT / ".tmp"))
os.environ.update(ARCFACE_DATA_DIR=str(DATA), ARCFACE_DB=str(DATA / "test.db"),
                  ARCFACE_MOCK="1", ARCFACE_REQUIRE_LIVENESS="true")

from app import main
from app.config import Settings
from app.engines.base import Observation
from app.engines.registry import Registry
from app.pipeline import Pipeline
from app.sessions import SessionManager
from test_pipeline import FakeEngine, picture
import uvicorn


class FixtureEngine(FakeEngine):
    def status(self):
        return {**super().status(), "mock": True, "mode": "mock", "message": "浏览器 fake 验收，不是真实算法",
                "tasks": {n: {"device": "CPU", "providers": ["Fixture"]} for n in ("detection", "recognition", "liveness")}}

    def enroll(self, data):
        value = super().enroll(data)
        value.template = replace(value.template, mode="mock")
        return value

    def verify(self, data, template, check_liveness=True):
        template.require(self.name, "test", "hash", "mock")
        value = super().enroll(data)
        return Observation(.9, value.box, 320, 240, liveness=1, liveness_score=.95, liveness_status="ok")


engines = {n: FixtureEngine(n) for n in ("arcsoft", "insightface")}
main.registry = Registry(engines)
main.pipeline = Pipeline(main.registry, Settings(quality_enabled=False, confirm_frames=3))
main.sessions = SessionManager(confirm_frames=3)


@main.app.get("/__fixture")
def fixture():
    return {"image": "data:image/jpeg;base64," + base64.b64encode(picture()).decode(), "data_dir": str(DATA)}


@main.app.post("/__fixture/state")
def fixture_state(payload: dict):
    engines[payload["engine"]].ready = payload["ready"]
    return {"ready": engines[payload["engine"]].ready}


if __name__ == "__main__":
    uvicorn.run(main.app, host="127.0.0.1", port=8124)
