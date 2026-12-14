from types import SimpleNamespace, ModuleType
import sys
import pytest
from app.config import Settings
from app.engines.insightface import InsightFaceEngine
from app.engines.base import FaceError, Template


class FakeSession:
    def __init__(self, providers):
        self.providers = [p[0] if isinstance(p, tuple) else p for p in providers]
        self.runs = 0
        self.switched = 0
    def get_providers(self):
        return self.providers
    def set_providers(self, providers):
        self.providers = providers
        self.switched += 1
    def disable_fallback(self):
        pass
    def get_inputs(self):
        return [SimpleNamespace(name="input", shape=[1, 3, 112, 112])]
    def run(self, *args):
        self.runs += 1
        return []


def engine(monkeypatch, available=True, creation_error=None, task_error=None, cpu_error=False, fallback=True, live=True):
    import app.engines.insightface as module
    monkeypatch.setattr(module, "verify_models", lambda root: "hash")
    ort = ModuleType("onnxruntime")
    ort.get_available_providers = lambda: ["CPUExecutionProvider"] + (["CUDAExecutionProvider"] if available else [])
    ort.preload_dlls = lambda **kwargs: None
    monkeypatch.setitem(sys.modules, "onnxruntime", ort)
    calls = []
    class Model:
        def __init__(self, name, providers):
            self.session = FakeSession(providers)
            original = self.session.run
            def run(*args):
                if name == task_error and (cpu_error or "CUDAExecutionProvider" in self.session.providers):
                    self.session.runs += 1
                    raise RuntimeError("CUDA cuDNN incompatible")
                return original(*args)
            self.session.run = run
        def detect(self, data, **kwargs):
            self.session.run(None, {})
            return [], None
    class Analysis:
        def __init__(self, providers, **kwargs):
            calls.append(providers)
            if creation_error and isinstance(providers[0], tuple):
                raise creation_error
            self.models = {n: Model(n, providers) for n in ("detection", "recognition")}
            self.addons = {"liveness": Model("liveness", providers)} if live else {}
            self.det_model = self.models["detection"]
            self.det_model.static_shape_sessions = kwargs.get("static_shape_sessions", True)
        def prepare(self, **kwargs):
            pass
    app = ModuleType("insightface.app")
    app.FaceAnalysis = Analysis
    monkeypatch.setitem(sys.modules, "insightface.app", app)
    value = InsightFaceEngine(Settings(allow_cpu_fallback=fallback))
    value.start()
    return value, calls


def test_gpu_priority_executes_all_tasks(monkeypatch):
    e, _ = engine(monkeypatch)
    assert e.ready
    assert all(t["device"] == "GPU" for t in e.status()["tasks"].values())
    assert all(m.session.runs == 1 for m in e._models().values())


def test_detection_uses_the_controlled_session_without_derived_fallback(monkeypatch):
    e, _ = engine(monkeypatch)
    assert e.ready
    assert e.app.det_model.static_shape_sessions is False, "派生检测会话会绕过主会话的回退控制"


def test_no_gpu_auto_cpu(monkeypatch):
    e, _ = engine(monkeypatch, available=False)
    assert e.ready and e.status()["fallback_reasons"]
    assert all(t["device"] == "CPU" for t in e.status()["tasks"].values())


def test_initialization_environment_error_cpu_retry(monkeypatch):
    e, calls = engine(monkeypatch, creation_error=RuntimeError("LoadLibrary cudnn64.dll failed"))
    assert e.ready and len(calls) == 2
    assert all(t["device"] == "CPU" for t in e.status()["tasks"].values())


@pytest.mark.parametrize("task", ["detection", "recognition", "liveness"])
def test_inference_failure_switches_only_failed_task_once(monkeypatch, task):
    e, _ = engine(monkeypatch, task_error=task)
    assert e.ready
    session = e._models()[task].session
    assert session.switched == 1 and session.runs == 2
    e._run(task, lambda: session.run(None, {}))
    assert session.switched == 1
    assert e.status()["tasks"][task]["device"] == "CPU"
    assert task in e.status()["fallback_reasons"]


def test_cpu_retry_has_upper_bound(monkeypatch):
    e, _ = engine(monkeypatch, task_error="liveness", cpu_error=True)
    assert not e.ready
    assert e._models()["liveness"].session.runs == 2


@pytest.mark.parametrize("options", [{"fallback":False,"available":False}, {"fallback":False,"task_error":"detection"}, {"live":False}, {"creation_error":ValueError("invalid model file")}])
def test_missing_capability_or_input_error_never_silently_passes(monkeypatch, options):
    e, calls = engine(monkeypatch, **options)
    assert not e.ready
    assert len(calls) <= 1


def test_model_missing_never_downloads_or_falls_back(monkeypatch, tmp_path):
    e = InsightFaceEngine(Settings(model_root=tmp_path))
    e.start()
    assert not e.ready and e.app is None and not e.fallback


def test_template_dimension_rejected_before_inference():
    e = InsightFaceEngine()
    e.fingerprint = "hash"
    with pytest.raises(FaceError, match="格式"):
        e.verify(b"image", Template("insightface", "buffalo_l", "hash", b"a", dtype="float32", dim=1), check_liveness=False)
