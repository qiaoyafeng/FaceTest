"""全局配置：路径、SDK 凭据、比对阈值等。

配置来源优先级：环境变量 > 项目根目录 .env 文件 > 默认值。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal
import hashlib

from pydantic import BaseModel, ConfigDict, Field, model_validator

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    """极简 .env 解析，避免额外依赖。已存在的环境变量不会被覆盖。"""
    env_file = BASE_DIR / ".env"
    if not env_file.is_file():
        return
    for raw_line in env_file.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_dotenv()


def _env(*names: str, default: str = "") -> str:
    for name in names:
        value = os.environ.get(name)
        if value is not None and value.strip() != "":
            return value.strip()
    return default


def _env_bool(*names: str, default: bool = False) -> bool:
    raw = _env(*names, default="1" if default else "0").lower()
    return raw in {"1", "true", "yes", "on", "y"}


def _env_int(*names: str, default: int) -> int:
    try:
        return int(_env(*names, default=str(default)))
    except ValueError:
        return default


def _env_float(*names: str, default: float) -> float:
    try:
        return float(_env(*names, default=str(default)))
    except ValueError:
        return default


def _env_prefix(name: str) -> str:
    """子路径前缀：统一成 /a/b 形式；空值表示部署在域名根。"""
    value = _env(name).strip().strip("/")
    return f"/{value}" if value else ""


# ---------------------------------------------------------------- 路径
DATA_DIR = Path(_env("ARCFACE_DATA_DIR", default=str(BASE_DIR / "data"))).resolve()
NATIVE_DIR = Path(_env("ARCFACE_NATIVE_DIR", default=str(BASE_DIR / "native"))).resolve()
FACES_DIR = DATA_DIR / "faces"
SNAPSHOTS_DIR = DATA_DIR / "snapshots"
DB_PATH = Path(_env("ARCFACE_DB", default=str(DATA_DIR / "arcface.db"))).resolve()
STATIC_DIR = BASE_DIR / "app" / "static"

# ---------------------------------------------------------------- SDK 凭据
APPID = _env("APPID", "ARCFACE_APPID", "ARCFACE_APP_ID")
SDKKEY = _env("SDKKEY", "ARCFACE_SDKKEY", "ARCFACE_SDK_KEY")

# ---------------------------------------------------------------- 算法参数
# 人脸比对阈值：生活照模型推荐 0.80，证件照模型推荐 0.82
THRESHOLD = _env_float("ARCFACE_THRESHOLD", default=0.80)
# 1 = ASF_LIFE_PHOTO（生活照），2 = ASF_ID_PHOTO（证件照）
COMPARE_MODEL = _env_int("ARCFACE_COMPARE_MODEL", default=1)
# 是否强制要求活体检测通过才算比对成功
REQUIRE_LIVENESS = _env_bool("ARCFACE_REQUIRE_LIVENESS", default=True)
# 最小人脸尺寸（相对长边），IMAGE 模式推荐 32
DETECT_SCALE = _env_int("ARCFACE_DETECT_SCALE", default=32)
# 单张图片最多检测的人脸数
MAX_FACES = _env_int("ARCFACE_MAX_FACES", default=5)
# 上传图片大小上限（MB）
MAX_UPLOAD_MB = _env_int("ARCFACE_MAX_UPLOAD_MB", default=10)
# 送入算法前，图片长边缩放上限（过大的图片会显著拖慢检测）
MAX_IMAGE_SIDE = _env_int("ARCFACE_MAX_IMAGE_SIDE", default=1600)

# 模拟模式：没有激活凭据时用于前端联调，返回模拟的人脸框/特征/相似度
MOCK = _env_bool("ARCFACE_MOCK", default=False)

# ---------------------------------------------------------------- Web 服务
# 监听套接字：本地运行与容器共用同一套 APP_HOST / APP_PORT（默认 0.0.0.0:8000）
HOST = _env("APP_HOST", default="0.0.0.0")
PORT = _env_int("APP_PORT", default=8000)
# 反向代理子路径（如 /ipt/face-check），用于静态资源、接口与 /docs 的带前缀 URL
ROOT_PATH = _env_prefix("APP_ROOT_PATH")

COMPARE_MODEL_NAME = {1: "生活照模型", 2: "证件照模型"}.get(COMPARE_MODEL, f"模型 {COMPARE_MODEL}")

MAX_PAYLOAD_CHARS = int(MAX_UPLOAD_MB * 1024 * 1024 * 4 / 3) + 1024


class Settings(BaseModel):
    """服务启动时固定的判定策略；页面选择引擎不修改此对象。"""

    model_config = ConfigDict(frozen=True)
    engines: tuple[Literal["arcsoft", "insightface"], ...] = ("insightface",)
    default_engine: Literal["arcsoft", "insightface"] = "insightface"
    device: Literal["auto", "cuda", "cpu"] = "auto"
    gpu_device_id: int = Field(0, ge=0)
    allow_cpu_fallback: bool = True
    require_liveness: bool = True
    threshold: float = Field(0.80, ge=0, le=1)
    insightface_threshold: float = Field(0.50, ge=-1, le=1)
    insightface_liveness_threshold: float = Field(0.80, ge=0, le=1)
    arcsoft_liveness_threshold: float = Field(0.50, ge=0, le=1)
    arcsoft_ir_liveness_threshold: float = Field(0.70, ge=0, le=1)
    compare_model: int = Field(1, ge=1, le=2)
    model_root: Path = BASE_DIR / "models" / "insightface"
    model_id: str = "buffalo_l"
    quality_enabled: bool = True
    min_face_size: int = Field(80, ge=16)
    blur_min: float = Field(30, ge=0)
    brightness_min: float = Field(30, ge=0, le=255)
    brightness_max: float = Field(225, ge=0, le=255)
    confirm_frames: int = Field(1, ge=1, le=20)
    session_ttl: int = Field(30, ge=1, le=300)
    max_sessions: int = Field(512, ge=1)

    @model_validator(mode="after")
    def validate_policy(self):
        if not self.engines:
            raise ValueError("至少启用一个人脸引擎")
        if self.default_engine not in self.engines:
            raise ValueError("默认引擎必须包含在启用引擎中")
        if not self.require_liveness:
            raise ValueError("真实比对必须开启 ARCFACE_REQUIRE_LIVENESS")
        if self.brightness_min >= self.brightness_max:
            raise ValueError("亮度下限必须小于上限")
        if self.model_id != "buffalo_l":
            raise ValueError("第一版仅支持 buffalo_l 模型")
        return self

    @property
    def fingerprint(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()

    def score_threshold(self, engine: str) -> float:
        return self.threshold if engine == "arcsoft" else self.insightface_threshold

    @classmethod
    def from_env(cls):
        names = {
            "default_engine": "FACE_DEFAULT_ENGINE", "device": "INSIGHTFACE_DEVICE",
            "gpu_device_id": "INSIGHTFACE_GPU_DEVICE_ID",
            "allow_cpu_fallback": "INSIGHTFACE_ALLOW_CPU_FALLBACK",
            "require_liveness": "ARCFACE_REQUIRE_LIVENESS", "threshold": "ARCFACE_THRESHOLD",
            "compare_model": "ARCFACE_COMPARE_MODEL",
            "insightface_threshold": "INSIGHTFACE_THRESHOLD",
            "insightface_liveness_threshold": "INSIGHTFACE_LIVENESS_THRESHOLD",
            "arcsoft_liveness_threshold": "ARCFACE_LIVENESS_THRESHOLD",
            "arcsoft_ir_liveness_threshold": "ARCFACE_IR_LIVENESS_THRESHOLD",
            "model_root": "INSIGHTFACE_MODEL_ROOT", "model_id": "INSIGHTFACE_MODEL_ID",
            "quality_enabled": "FACE_QUALITY_ENABLED", "min_face_size": "FACE_MIN_SIZE",
            "blur_min": "FACE_BLUR_MIN", "brightness_min": "FACE_BRIGHTNESS_MIN",
            "brightness_max": "FACE_BRIGHTNESS_MAX", "confirm_frames": "FACE_CONFIRM_FRAMES",
            "session_ttl": "FACE_SESSION_TTL", "max_sessions": "FACE_MAX_SESSIONS",
        }
        values = {field: _env(name) for field, name in names.items() if _env(name)}
        engines = _env("FACE_ENGINES")
        if engines:
            values["engines"] = tuple(
                dict.fromkeys(part.strip().lower() for part in engines.split(",") if part.strip())
            )
        return cls(**values)


settings = Settings.from_env()


def ensure_dirs() -> None:
    """创建运行期需要的目录。"""
    for path in (DATA_DIR, FACES_DIR, SNAPSHOTS_DIR):
        path.mkdir(parents=True, exist_ok=True)
