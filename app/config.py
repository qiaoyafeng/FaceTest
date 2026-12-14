"""全局配置：路径、SDK 凭据、比对阈值等。

配置来源优先级：环境变量 > 项目根目录 .env 文件 > 默认值。
"""

from __future__ import annotations

import os
from pathlib import Path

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
REQUIRE_LIVENESS = _env_bool("ARCFACE_REQUIRE_LIVENESS", default=False)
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
HOST = _env("ARCFACE_HOST", default="127.0.0.1")
PORT = _env_int("ARCFACE_PORT", default=8000)

COMPARE_MODEL_NAME = {1: "生活照模型", 2: "证件照模型"}.get(COMPARE_MODEL, f"模型 {COMPARE_MODEL}")

MAX_PAYLOAD_CHARS = int(MAX_UPLOAD_MB * 1024 * 1024 * 4 / 3) + 1024


def ensure_dirs() -> None:
    """创建运行期需要的目录。"""
    for path in (DATA_DIR, FACES_DIR, SNAPSHOTS_DIR):
        path.mkdir(parents=True, exist_ok=True)
