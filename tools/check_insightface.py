"""人工图像预处理及真实 ONNX 推理自检；不读取人脸或数据库，不代表精度验收。"""
import json
import sys
from pathlib import Path
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import settings
from app.engines.insightface import InsightFaceEngine
import numpy as np


def check(device):
    engine = InsightFaceEngine(settings.model_copy(update={"device": device}))
    started = perf_counter()
    engine.start()
    output = {"requested_device": device, "startup_ms": round((perf_counter() - started) * 1000, 2), **engine.status()}
    try:
        if not engine.ready:
            raise RuntimeError(output["message"])
        detector = engine.app.det_model
        if detector.static_shape_sessions or any(session is not detector.session for session in detector.resolution_sessions.values()):
            raise RuntimeError("检测实际会话与受控会话不一致")
        from insightface.app.common import Face
        from insightface.addons.liveness import DESTINATION_LANDMARKS
        image = np.zeros((320, 320, 3), dtype=np.uint8)
        face = Face(bbox=np.array([80, 80, 240, 240], dtype=np.float32),
                    kps=DESTINATION_LANDMARKS * 2 + 80, det_score=1.0)
        for task, operation in {
            "detection": lambda: engine.app.det_model.detect(image),
            "recognition": lambda: engine.app.models["recognition"].get(image, face),
            "liveness": lambda: engine.app.addons["liveness"].get(image, face),
        }.items():
            start = perf_counter()
            engine._run(task, operation)
            output.setdefault("inference_ms", {})[task] = round((perf_counter() - start) * 1000, 2)
        if face.embedding.shape != (512,) or not np.isfinite(face.embedding).all() or face.liveness.status != "ok":
            raise RuntimeError("人工张量输出结构异常")
        output.update(tasks=engine.status()["tasks"], detection_session_controlled=True,
                      liveness_status=face.liveness.status,
                      synthetic_liveness_score=float(face.liveness.live_score), embedding_dim=512)
        print(json.dumps(output, ensure_ascii=False, indent=2))
    finally:
        engine.stop()


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    for device in ("auto", "cpu"):
        check(device)
    print("仅确认人工输入的运行环境、预处理与输出结构；真人/翻拍与可靠精度尚待样本验收。")
