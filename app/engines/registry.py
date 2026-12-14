"""一个服务内常驻的已启用引擎；选择操作不改变全局默认值。"""
from .base import FaceError


def _enabled_engines():
    """只构建 FACE_ENGINES 中启用的引擎，未启用的模块不导入。"""
    from ..config import settings

    engines = {}
    for name in settings.engines:
        if name == "arcsoft":
            from .arcsoft import ArcSoftEngine

            engines[name] = ArcSoftEngine()
        elif name == "insightface":
            from .insightface import InsightFaceEngine

            engines[name] = InsightFaceEngine()
    return engines


class Registry:
    def __init__(self, engines=None):
        if engines is None:
            engines = _enabled_engines()
        self.engines = engines
        self.errors = {}

    def start(self):
        for name, engine in self.engines.items():
            try:
                engine.start()
            except Exception as exc:
                self.errors[name] = str(exc)

    def stop(self):
        for engine in self.engines.values():
            try:
                engine.stop()
            except Exception:
                pass

    def status(self):
        results = {}
        for name, engine in self.engines.items():
            status = engine.status()
            if name in self.errors:
                status = {**status, "ready": False, "message": self.errors[name]}
            results[name] = status
        return results

    def get(self, name):
        if name not in self.engines:
            raise FaceError("未知的人脸引擎", "bad_engine", 422)
        status = self.status()[name]
        if not status["ready"]:
            raise FaceError(status.get("message") or "引擎未就绪", "engine_unavailable", 503)
        return self.engines[name]
