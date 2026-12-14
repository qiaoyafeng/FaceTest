"""独立于任何 SDK 的引擎契约、特征身份与结果对象。"""
from dataclasses import dataclass
from typing import Protocol


class FaceError(RuntimeError):
    def __init__(self, message: str, code: str = "engine_error", status: int = 422):
        super().__init__(message)
        self.message, self.code, self.status = message, code, status


class ImageDecodeError(FaceError):
    def __init__(self, message: str):
        super().__init__(message, "bad_image", 400)


@dataclass
class FaceBox:
    left: int
    top: int
    right: int
    bottom: int
    orient: int = 1

    @property
    def width(self):
        return self.right - self.left

    @property
    def height(self):
        return self.bottom - self.top

    @property
    def area(self):
        return max(0, self.width) * max(0, self.height)

    def as_dict(self):
        return dict(left=self.left, top=self.top, right=self.right, bottom=self.bottom, orient=self.orient)


@dataclass(frozen=True)
class Template:
    engine: str
    model_id: str
    model_fingerprint: str
    feature: bytes
    mode: str = "real"
    dtype: str = "opaque"
    dim: int = 0

    def require(self, engine, model_id, fingerprint, mode):
        if (self.engine, self.model_id, self.model_fingerprint, self.mode) != (engine, model_id, fingerprint, mode):
            raise FaceError("注册特征与当前引擎、模型或模式不兼容，请补录", "feature_mismatch")
        if not self.feature:
            raise FaceError("缺少人脸特征，请补录", "feature_missing")


@dataclass
class Enrollment:
    template: Template
    box: FaceBox
    width: int
    height: int
    faces: int = 1


@dataclass
class Observation:
    similarity: float
    box: FaceBox
    width: int
    height: int
    faces: int = 1
    liveness: int | None = None
    liveness_score: float | None = None
    liveness_status: str = "unknown"
    age: int | None = None
    gender: str | None = None


class Provider(Protocol):
    name: str
    def start(self) -> None: ...
    def stop(self) -> None: ...
    def status(self) -> dict: ...
    def detect(self, data: bytes) -> tuple[list[FaceBox], int, int]: ...
    def enroll(self, data: bytes) -> Enrollment: ...
    def verify(self, data: bytes, template: Template, check_liveness: bool = True) -> Observation: ...
