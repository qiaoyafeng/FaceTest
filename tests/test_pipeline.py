import importlib.util
import io
from types import SimpleNamespace
import numpy as np
import pytest
from PIL import Image
from app.config import Settings
from app.engines.base import FaceBox, FaceError, Enrollment, Observation, Template


def picture():
    output = io.BytesIO()
    Image.fromarray(np.full((240, 320, 3), 120, dtype=np.uint8)).save(output, "JPEG")
    return output.getvalue()


class FakeEngine:
    def __init__(self, name="arcsoft", faces=1, live=1, score=0.9, ready=True):
        self.name, self.faces, self.live, self.score, self.ready = name, faces, live, score, ready
        self.calls = []

    def status(self):
        return dict(engine=self.name, ready=self.ready, mock=False, mode="real", model_id="test", model_fingerprint="hash", liveness_supported=True, message="测试引擎")

    def start(self):
        pass

    def stop(self):
        self.calls.append("stop")

    def detect(self, data):
        return [FaceBox(10, 10, 150, 200)] * self.faces, 320, 240

    def enroll(self, data):
        self.calls.append("enroll")
        return Enrollment(Template(self.name, "test", "hash", b"feature"), FaceBox(10, 10, 150, 200), 320, 240)

    def verify(self, data, template, check_liveness=True):
        template.require(self.name, "test", "hash", "real")
        self.calls.append(check_liveness)
        return Observation(self.score, FaceBox(10, 10, 150, 200), 320, 240, self.faces, self.live, liveness_score=.95 if self.name == "insightface" else None, liveness_status="ok" if self.live is not None else "unknown")


def make_pipeline(**options):
    assert importlib.util.find_spec("app.pipeline"), "缺少统一后端规则"
    from app.pipeline import Pipeline
    from app.engines.registry import Registry
    engines = {"arcsoft": FakeEngine(**options), "insightface": FakeEngine("insightface")}
    return Pipeline(Registry(engines), Settings(quality_enabled=False)), engines


def test_registration_creates_two_separate_templates():
    pipeline, engines = make_pipeline()
    results, states = pipeline.enroll_all(picture())
    assert set(results) == {"arcsoft", "insightface"}
    assert results["arcsoft"].template.engine == "arcsoft"
    assert states["insightface"]["ready"] is True
    assert engines["arcsoft"].calls == ["enroll"]


def test_registration_one_engine_unavailable_does_not_lose_other():
    pipeline, engines = make_pipeline(ready=False)
    results, states = pipeline.enroll_all(picture())
    assert set(results) == {"insightface"}
    assert not states["arcsoft"]["ready"]


@pytest.mark.parametrize("faces,status", [(0, "no_face"), (2, "multi_face")])
def test_single_and_live_share_face_count_rejection(faces, status):
    pipeline, _ = make_pipeline(faces=faces)
    result = pipeline.verify("arcsoft", picture(), Template("arcsoft", "test", "hash", b"feature"))
    assert not result["success"]
    assert result["status"] == status


@pytest.mark.parametrize("live", [0, None, -1, -2])
def test_score_pass_is_not_success_when_liveness_fails(live):
    pipeline, engines = make_pipeline(live=live)
    result = pipeline.verify("arcsoft", picture(), Template("arcsoft", "test", "hash", b"feature"))
    assert result["matched"] is True
    assert result["success"] is False
    assert result["status"] == "liveness_failed"
    assert engines["arcsoft"].calls == [True]


def test_threshold_equality_passes_and_low_score_fails():
    pipeline, engines = make_pipeline(score=0.8)
    template = Template("arcsoft", "test", "hash", b"feature")
    assert pipeline.verify("arcsoft", picture(), template)["success"]
    engines["arcsoft"].score = 0.799
    assert pipeline.verify("arcsoft", picture(), template)["status"] == "low_similarity"


def test_nonfinite_score_fails_closed():
    pipeline, _ = make_pipeline(score=float("nan"))
    result = pipeline.verify("arcsoft", picture(), Template("arcsoft", "test", "hash", b"feature"))
    assert not result["success"]


def test_missing_feature_is_reported():
    pipeline, _ = make_pipeline()
    assert pipeline.verify("arcsoft", picture(), None)["status"] == "feature_missing"


def test_quality_rejects_flat_or_dark_image():
    pipeline, engines = make_pipeline()
    pipeline.policy = Settings(quality_enabled=True)
    result = pipeline.verify("arcsoft", picture(), Template("arcsoft", "test", "hash", b"feature"))
    assert result["status"] == "low_quality"
    assert engines["arcsoft"].calls == []


def test_quality_response_includes_configured_thresholds():
    pipeline, _ = make_pipeline()
    result = pipeline.verify("arcsoft", picture(), Template("arcsoft", "test", "hash", b"feature"))
    assert result["quality_thresholds"]["blur_min"] == 30
    assert result["quality_thresholds"]["enabled"] is False


@pytest.mark.parametrize("live_score", [None, .799, float("nan"), float("inf")])
def test_insightface_backend_checks_independent_liveness_score(live_score):
    pipeline, engines = make_pipeline()
    original = engines["insightface"].verify
    def verify(*args, **kwargs):
        result = original(*args, **kwargs)
        result.liveness_score = live_score
        return result
    engines["insightface"].verify = verify
    result = pipeline.verify("insightface", picture(), Template("insightface", "test", "hash", b"feature"))
    assert not result["success"] and result["reason"] == "liveness_failed"


def test_liveness_capability_missing_is_rejected():
    pipeline, engines = make_pipeline()
    original = engines["arcsoft"].status
    engines["arcsoft"].status = lambda: {**original(), "liveness_supported": False}
    result = pipeline.verify("arcsoft", picture(), Template("arcsoft", "test", "hash", b"feature"))
    assert result["reason"] == "liveness_unsupported"
