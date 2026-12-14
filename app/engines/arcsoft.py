"""包装原有虹软实现，保留 SDK 生命周期与内部串行锁。"""
import hashlib
from ..arcface import engine, ArcFaceError, NoFaceError, MultiFaceError, EngineNotReady
from .base import Enrollment, Observation, Template, FaceError


def arcsoft_fingerprint(version, mode):
    return hashlib.sha256(f"arcsoft:{version}:{mode}".encode()).hexdigest()


class ArcSoftEngine:
    name = "arcsoft"

    def __init__(self, native=engine):
        self.native = native

    def start(self):
        self.native.start()

    def stop(self):
        self.native.stop()

    def status(self):
        status = self.native.status()
        mode = "mock" if status["mock"] else "real"
        version = status["version"] or "unknown"
        return {**status, "engine": self.name, "mode": mode, "model_id": version,
                "model_fingerprint": arcsoft_fingerprint(version, mode),
                "liveness_supported": status["ready"], "tasks": {name: {"device": "CPU", "providers": ["ArcSoftSDK"]} for name in ("detection", "recognition", "liveness")},
                "fallback_reasons": {}}

    def _call(self, operation):
        try:
            return operation()
        except ArcFaceError as exc:
            code = "no_face" if isinstance(exc, NoFaceError) else "multi_face" if isinstance(exc, MultiFaceError) else "engine_unavailable" if isinstance(exc, EngineNotReady) else "sdk_error"
            raise FaceError(str(exc), code, 503 if code == "engine_unavailable" else 422) from exc

    def detect(self, data):
        return self._call(lambda: self.native.detect(data))

    def enroll(self, data):
        result = self._call(lambda: self.native.enroll(data))
        status = self.status()
        template = Template(self.name, status["model_id"], status["model_fingerprint"], result.feature, status["mode"],
                            "float32" if status["mock"] else "opaque", 1024 if status["mock"] else 0)
        return Enrollment(template, result.box, result.width, result.height, result.faces)

    def verify(self, data, template, check_liveness=True):
        status = self.status()
        template.require(self.name, status["model_id"], status["model_fingerprint"], status["mode"])
        result = self._call(lambda: self.native.verify(data, template.feature, check_liveness=True))
        return Observation(result.similarity, result.box, result.width, result.height, result.faces,
                           result.liveness, liveness_status="ok" if result.liveness in (0, 1) else "unknown",
                           age=result.age, gender=result.gender)
