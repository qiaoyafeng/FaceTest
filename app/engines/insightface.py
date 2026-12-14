"""InsightFace 独立检测/识别/活体；CUDA 环境故障自动回退 CPU。"""
import hashlib
import json
import threading
from pathlib import Path

import numpy as np
from ..config import settings
from ..images import decode_image
from .base import Enrollment, FaceBox, FaceError, Observation, Template

LIVENESS_SHA256 = "87a9ac1dbb16a61eec212957e5095e62a8769c1e188af9b0198f253302c4afdb"


def verify_models(root: Path) -> str:
    try:
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        files = manifest["files"]
        for relative, expected in files.items():
            path = (root / relative).resolve()
            if not path.is_relative_to(root.resolve()) or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                raise ValueError(f"模型文件校验失败：{relative}")
        required = ["models/buffalo_l/det_10g.onnx", "models/buffalo_l/w600k_r50.onnx", "addons/liveness.onnx"]
        if any(name not in files for name in required) or files[required[2]] != LIVENESS_SHA256:
            raise ValueError("模型清单校验失败：缺少检测、识别或官方活体模型")
        return hashlib.sha256(("insightface-2.1:" + files[required[1]]).encode()).hexdigest()
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise FaceError(f"模型校验失败，请运行 tools/prepare_models.py：{exc}", "model_unavailable", 503) from exc


def environment_error(exc: Exception) -> bool:
    text = str(exc).lower()
    return any(key in text for key in ("cuda", "cudnn", "cublas", "loadlibrary", "execution provider", "out of memory", "failed to load library"))


class InsightFaceEngine:
    name = "insightface"

    def __init__(self, policy=settings):
        self.policy = policy
        self._lock = threading.RLock()
        self.app = None
        self.ready = False
        self.error = None
        self.fingerprint = ""
        self.fallback = {}

    def start(self):
        with self._lock:
            try:
                self.fingerprint = verify_models(self.policy.model_root)
                import onnxruntime as ort
                from insightface.app import FaceAnalysis
                if hasattr(ort, "preload_dlls"):
                    try:
                        ort.preload_dlls(directory="")
                    except Exception as exc:
                        if not self.policy.allow_cpu_fallback:
                            raise
                        self.fallback["runtime"] = str(exc)
                cuda = self.policy.device != "cpu" and "CUDAExecutionProvider" in ort.get_available_providers()
                if not cuda and self.policy.device != "cpu":
                    if not self.policy.allow_cpu_fallback:
                        raise RuntimeError("CUDAExecutionProvider 不可用")
                    self.fallback["runtime"] = "GPU 运行环境不可用，自动使用 CPU"
                providers = [("CUDAExecutionProvider", {"device_id": self.policy.gpu_device_id}), "CPUExecutionProvider"] if cuda else ["CPUExecutionProvider"]
                try:
                    self.app = FaceAnalysis(
                        name=str(self.policy.model_root / "models" / self.policy.model_id),
                        root=str(self.policy.model_root), allowed_modules=["detection", "recognition"],
                        # 使用原动态检测会话，避免派生会话绕过设备与回退控制。
                        static_shape_sessions=False,
                        addons=["liveness"], liveness_mode="observe",
                        liveness_threshold=self.policy.insightface_liveness_threshold, providers=providers,
                    )
                    self.app.prepare(ctx_id=self.policy.gpu_device_id if cuda else -1, det_size=(640, 640))
                except Exception as exc:
                    if not cuda or not self.policy.allow_cpu_fallback or not environment_error(exc):
                        raise
                    self.fallback["runtime"] = str(exc)
                    self.app = FaceAnalysis(
                        name=str(self.policy.model_root / "models" / self.policy.model_id),
                        root=str(self.policy.model_root), allowed_modules=["detection", "recognition"],
                        # 使用原动态检测会话，避免派生会话绕过设备与回退控制。
                        static_shape_sessions=False,
                        addons=["liveness"], liveness_mode="observe",
                        liveness_threshold=self.policy.insightface_liveness_threshold,
                        providers=["CPUExecutionProvider"],
                    )
                    self.app.prepare(ctx_id=-1, det_size=(640, 640))
                if "recognition" not in self.app.models or "liveness" not in self.app.addons:
                    raise RuntimeError("缺少识别或活体能力")
                for task, model in self._models().items():
                    if cuda and "CUDAExecutionProvider" not in model.session.get_providers():
                        if not self.policy.allow_cpu_fallback:
                            raise RuntimeError(f"{task} CUDA 初始化失败")
                        self.fallback[task] = "CUDA 会话初始化失败，自动使用 CPU"
                    model.session.disable_fallback()
                # 真实执行一次检测预热；识别/活体使用正确形状的人工张量预热。
                self._run("detection", lambda: self.app.det_model.detect(np.zeros((640, 640, 3), np.uint8)))
                for task in ("recognition", "liveness"):
                    model = self._models()[task]
                    input_info = model.session.get_inputs()[0]
                    shape = [int(x) if isinstance(x, int) and x > 0 else 1 for x in input_info.shape]
                    self._run(task, lambda m=model, n=input_info.name, s=shape: m.session.run(None, {n: np.zeros(s, np.float32)}))
                self.ready, self.error = True, None
            except Exception as exc:
                self.ready, self.error = False, str(exc)

    def _models(self):
        if self.app is None:
            return {}
        return {**self.app.models, **self.app.addons}

    def _run(self, task, operation):
        model = self._models()[task]
        try:
            return operation()
        except Exception as exc:
            if not self.policy.allow_cpu_fallback or "CUDAExecutionProvider" not in model.session.get_providers() or not environment_error(exc):
                raise
            model.session.set_providers(["CPUExecutionProvider"])
            model.session.disable_fallback()
            self.fallback[task] = str(exc)
            return operation()

    def stop(self):
        with self._lock:
            self.app, self.ready = None, False

    def status(self):
        with self._lock:
            tasks = {task: {"providers": model.session.get_providers(), "device": "GPU" if "CUDAExecutionProvider" in model.session.get_providers() else "CPU"} for task, model in self._models().items()}
            return dict(engine=self.name, ready=self.ready, mock=False, mode="real", version="2.1",
                        model_id=self.policy.model_id, model_fingerprint=self.fingerprint,
                        liveness_supported=self.ready, tasks=tasks, fallback_reasons=self.fallback.copy(),
                        message=self.error or "InsightFace 已就绪", error=self.error)

    def _ensure(self):
        if not self.ready:
            raise FaceError(self.error or "InsightFace 未就绪", "engine_unavailable", 503)

    def _detect(self, bgr, width, height):
        bboxes, landmarks = self._run("detection", lambda: self.app.det_model.detect(bgr, max_num=0))
        boxes = []
        for bbox in bboxes:
            left, top = max(0, int(bbox[0])), max(0, int(bbox[1]))
            right, bottom = min(width, int(bbox[2])), min(height, int(bbox[3]))
            if right <= left or bottom <= top:
                raise FaceError("检测到无效人脸框", "bad_detection")
            boxes.append(FaceBox(left, top, right, bottom))
        return boxes, bboxes, landmarks

    def detect(self, data):
        with self._lock:
            self._ensure()
            bgr, width, height = decode_image(data)
            boxes, _, _ = self._detect(bgr, width, height)
            return boxes, width, height

    def _analyze(self, data, live=False):
        from insightface.app.common import Face
        self._ensure()
        bgr, width, height = decode_image(data)
        boxes, bboxes, landmarks = self._detect(bgr, width, height)
        if not boxes:
            raise FaceError("未检测到人脸", "no_face")
        if len(boxes) != 1:
            raise FaceError("画面中只能有一张人脸", "multi_face")
        if landmarks is None:
            raise FaceError("缺少人脸关键点", "bad_landmarks")
        face = Face(bbox=bboxes[0, :4], kps=landmarks[0], det_score=bboxes[0, 4])
        if live:
            self._run("liveness", lambda: self.app.addons["liveness"].get(bgr, face))
        self._run("recognition", lambda: self.app.models["recognition"].get(bgr, face))
        vector = np.asarray(face.embedding, dtype=np.float32).ravel()
        norm = float(np.linalg.norm(vector))
        if vector.size != 512 or not np.isfinite(vector).all() or not np.isfinite(norm) or norm <= 1e-8:
            raise FaceError("识别特征维度或数值异常", "bad_feature")
        return face, vector / norm, boxes[0], width, height

    def enroll(self, data):
        with self._lock:
            _, vector, box, width, height = self._analyze(data)
            template = Template(self.name, self.policy.model_id, self.fingerprint, vector.astype("<f4").tobytes(), dtype="float32", dim=512)
            return Enrollment(template, box, width, height)

    def verify(self, data, template, check_liveness=True):
        with self._lock:
            template.require(self.name, self.policy.model_id, self.fingerprint, "real")
            if template.dtype != "float32" or template.dim != 512 or len(template.feature) != 2048:
                raise FaceError("注册特征格式异常", "feature_mismatch")
            reference = np.frombuffer(template.feature, dtype="<f4")
            norm = float(np.linalg.norm(reference))
            if not np.isfinite(reference).all() or norm <= 1e-8 or not np.isfinite(norm):
                raise FaceError("注册特征数值异常", "feature_mismatch")
            face, vector, box, width, height = self._analyze(data, live=True)
            live = face.liveness
            live_value = None if live is None or live.is_live is None else int(live.is_live)
            return Observation(float(np.clip(np.dot(vector, reference / norm), -1, 1)), box, width, height,
                               liveness=live_value, liveness_score=None if live is None else live.live_score,
                               liveness_status="unknown" if live is None else live.status)
