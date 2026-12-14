"""虹软 ArcFace 3.0 (Windows x64) 的 ctypes 封装。

对外提供：
    engine.start() / engine.stop()
    engine.status()                       -> dict（激活状态、版本、到期时间）
    engine.enroll(image_bytes)            -> EnrollResult（人脸特征 + 人脸框）
    engine.verify(image_bytes, feature)   -> VerifyResult（相似度 + 活体/属性）
    engine.detect(image_bytes)            -> 人脸框列表（用于前端实时预览）

说明：
  * SDK 不是线程安全的，所有调用都在同一把可重入锁内串行执行；
  * 引擎只初始化一次（IMAGE 模式），服务关闭时反初始化；
  * 未激活或缺少 APPID/SDKKEY 时不会初始化引擎，接口层返回 503 并给出提示。
"""

from __future__ import annotations

import ctypes
import io
import os
import threading
from ctypes import (
    POINTER,
    Structure,
    byref,
    c_char_p,
    c_float,
    c_int32,
    c_long,
    c_ubyte,
    c_uint32,
    c_void_p,
    cast,
    string_at,
)
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from . import config

# ------------------------------------------------------------------ 常量
ASF_FACE_DETECT = 0x00000001
ASF_FACERECOGNITION = 0x00000004
ASF_AGE = 0x00000008
ASF_GENDER = 0x00000010
ASF_FACE3DANGLE = 0x00000020
ASF_LIVENESS = 0x00000080

ASF_DETECT_MODE_IMAGE = -1  # 0xFFFFFFFF
ASF_OP_0_ONLY = 1
ASF_DETECT_MODEL_RGB = 1
ASVL_PAF_RGB24_B8G8R8 = 0x201

MOK = 0
MERR_ASF_ALREADY_ACTIVATED = 0x16002
MERR_ASF_NOT_ACTIVATED = 0x16003

ERROR_MESSAGES = {
    0x7001: "无效的 APPID，请到虹软官网确认应用信息",
    0x7002: "无效的 SDKKEY",
    0x7003: "APPID 与 SDKKEY 不匹配",
    0x7004: "SDKKEY 与当前 SDK 版本不匹配",
    0x7005: "当前系统版本不受支持",
    0x7006: "SDK 有效期已过，请重新下载",
    0x12001: "无效的输入内存",
    0x12002: "无效的输入图像参数",
    0x12003: "无效的人脸信息",
    0x12004: "当前设备无可用 GPU",
    0x12005: "两个人脸特征的版本不一致",
    0x14001: "人脸特征提取失败",
    0x14002: "人脸特征检测内存错误",
    0x14003: "人脸特征格式错误",
    0x14004: "人脸特征参数错误",
    0x14005: "人脸特征置信度过低（请靠近、正脸、保证光线充足）",
    0x15001: "引擎不支持的检测属性组合",
    0x15002: "需要检测的属性未初始化",
    0x15003: "待获取的属性未经过 Process 处理",
    0x15004: "Process 不支持的属性组合",
    0x15005: "无效的输入图像",
    0x15006: "无效的人脸信息",
    0x16001: "SDK 激活失败（请检查网络及目录写权限）",
    0x16002: "SDK 已激活",
    0x16003: "SDK 未激活",
    0x16004: "检测人脸尺寸参数不支持",
    0x16005: "激活文件与 SDK 类型不匹配",
    0x16006: "设备不匹配",
    0x16007: "唯一标识不合法",
    0x16008: "参数为空",
    0x16009: "活体检测已过期",
    0x1600A: "版本不支持",
    0x1600B: "签名错误",
    0x1600C: "激活信息保存异常",
    0x1600D: "唯一标识校验失败",
    0x1600E: "颜色空间不支持",
    0x1600F: "图像宽高不支持（宽度需 4 字节对齐）",
    0x16010: "权限被拒绝",
    0x16011: "激活数据被破坏，请删除激活文件后重新激活",
    0x16012: "服务端未知错误",
    0x16013: "网络权限被拒绝",
    0x16014: "激活文件与 SDK 版本不匹配，请重新激活",
    0x16015: "设备信息太少，无法生成设备指纹",
    0x16016: "本地时间与服务器时间相差过大（请校准系统时间）",
    0x16017: "数据校验异常",
    0x16018: "APPID/APPKEY 与当前 SDK 版本不一致",
    0x16019: "请求过于频繁，请稍后再试",
    0x1601A: "激活文件不存在",
    0x1601B: "检测模型不支持",
    0x1601C: "设备时间不正确",
    0x1601D: "年度激活数量超出限制",
    0x1601E: "IP 已被拉黑，请稍后再试",
    0x17001: "无法解析服务器主机地址",
    0x17002: "无法连接激活服务器",
    0x17003: "网络连接超时",
    0x17004: "网络未知错误",
}


def describe_error(code: int) -> str:
    if code in ERROR_MESSAGES:
        return ERROR_MESSAGES[code]
    return f"未知错误（错误码 0x{code:08X} / {code}）"


# ------------------------------------------------------------------ 结构体
class MRECT(Structure):
    _fields_ = [
        ("left", c_int32),
        ("top", c_int32),
        ("right", c_int32),
        ("bottom", c_int32),
    ]


class ASVLOFFSCREEN(Structure):
    _fields_ = [
        ("u32PixelArrayFormat", c_uint32),
        ("i32Width", c_int32),
        ("i32Height", c_int32),
        ("ppu8Plane", POINTER(c_ubyte) * 4),
        ("pi32Pitch", c_int32 * 4),
    ]


class ASF_SingleFaceInfo(Structure):
    _fields_ = [("faceRect", MRECT), ("faceOrient", c_int32)]


class ASF_MultiFaceInfo(Structure):
    _fields_ = [
        ("faceRect", POINTER(MRECT)),
        ("faceOrient", POINTER(c_int32)),
        ("faceNum", c_int32),
        ("faceID", POINTER(c_int32)),
    ]


class ASF_FaceFeature(Structure):
    _fields_ = [("feature", POINTER(c_ubyte)), ("featureSize", c_int32)]


class ASF_VERSION(Structure):
    _fields_ = [
        ("Version", c_char_p),
        ("BuildDate", c_char_p),
        ("CopyRight", c_char_p),
    ]


class ASF_ActiveFileInfo(Structure):
    _fields_ = [
        ("startTime", c_char_p),
        ("endTime", c_char_p),
        ("platform", c_char_p),
        ("sdkType", c_char_p),
        ("appId", c_char_p),
        ("sdkKey", c_char_p),
        ("sdkVersion", c_char_p),
        ("fileVersion", c_char_p),
    ]


class ASF_LivenessThreshold(Structure):
    _fields_ = [("thresholdmodel_BGR", c_float), ("thresholdmodel_IR", c_float)]


class ASF_LivenessInfo(Structure):
    _fields_ = [("isLive", POINTER(c_int32)), ("num", c_int32)]


class ASF_AgeInfo(Structure):
    _fields_ = [("ageArray", POINTER(c_int32)), ("num", c_int32)]


class ASF_GenderInfo(Structure):
    _fields_ = [("genderArray", POINTER(c_int32)), ("num", c_int32)]


class ASF_Face3DAngle(Structure):
    _fields_ = [
        ("roll", POINTER(c_float)),
        ("yaw", POINTER(c_float)),
        ("pitch", POINTER(c_float)),
        ("status", POINTER(c_int32)),
        ("num", c_int32),
    ]


# ------------------------------------------------------------------ 结果对象
@dataclass
class FaceBox:
    left: int
    top: int
    right: int
    bottom: int
    orient: int = 1

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top

    @property
    def area(self) -> int:
        return max(0, self.width) * max(0, self.height)

    def as_dict(self) -> dict:
        return {
            "left": self.left,
            "top": self.top,
            "right": self.right,
            "bottom": self.bottom,
            "orient": self.orient,
        }


@dataclass
class EnrollResult:
    feature: bytes
    box: FaceBox
    width: int
    height: int
    faces: int
    sdk_version: str


@dataclass
class VerifyResult:
    similarity: float
    box: FaceBox
    width: int
    height: int
    faces: int
    liveness: int | None = None
    age: int | None = None
    gender: str | None = None


# ------------------------------------------------------------------ 异常
class ArcFaceError(RuntimeError):
    def __init__(self, message: str, code: int | None = None):
        super().__init__(message)
        self.message = message
        self.code = code


class EngineNotReady(ArcFaceError):
    pass


class NoFaceError(ArcFaceError):
    pass


class MultiFaceError(ArcFaceError):
    pass


class ImageDecodeError(ArcFaceError):
    pass


# ------------------------------------------------------------------ 工具
def _load_library() -> ctypes.CDLL:
    if os.name != "nt":
        raise ArcFaceError("当前实现仅支持 Windows x64")

    native: Path = config.NATIVE_DIR
    dll = native / "libarcsoft_face_engine.dll"
    if not dll.is_file():
        raise ArcFaceError(f"未找到 SDK 动态库：{dll}")

    # 让引擎能找到同目录的 libarcsoft_face.dll 以及 VC++ 2013 运行库
    try:
        os.add_dll_directory(str(native))
    except OSError:
        pass

    lib = ctypes.CDLL(str(dll))

    lib.ASFGetVersion.argtypes = []
    lib.ASFGetVersion.restype = ASF_VERSION
    lib.ASFGetActiveFileInfo.argtypes = [POINTER(ASF_ActiveFileInfo)]
    lib.ASFGetActiveFileInfo.restype = c_long
    lib.ASFOnlineActivation.argtypes = [c_char_p, c_char_p]
    lib.ASFOnlineActivation.restype = c_long
    lib.ASFInitEngine.argtypes = [c_int32, c_int32, c_int32, c_int32, c_int32, POINTER(c_void_p)]
    lib.ASFInitEngine.restype = c_long
    lib.ASFUninitEngine.argtypes = [c_void_p]
    lib.ASFUninitEngine.restype = c_long
    lib.ASFSetLivenessParam.argtypes = [c_void_p, POINTER(ASF_LivenessThreshold)]
    lib.ASFSetLivenessParam.restype = c_long
    lib.ASFDetectFacesEx.argtypes = [
        c_void_p,
        POINTER(ASVLOFFSCREEN),
        POINTER(ASF_MultiFaceInfo),
        c_int32,
    ]
    lib.ASFDetectFacesEx.restype = c_long
    lib.ASFProcessEx.argtypes = [
        c_void_p,
        POINTER(ASVLOFFSCREEN),
        POINTER(ASF_MultiFaceInfo),
        c_int32,
    ]
    lib.ASFProcessEx.restype = c_long
    lib.ASFGetAge.argtypes = [c_void_p, POINTER(ASF_AgeInfo)]
    lib.ASFGetAge.restype = c_long
    lib.ASFGetGender.argtypes = [c_void_p, POINTER(ASF_GenderInfo)]
    lib.ASFGetGender.restype = c_long
    lib.ASFGetLivenessScore.argtypes = [c_void_p, POINTER(ASF_LivenessInfo)]
    lib.ASFGetLivenessScore.restype = c_long
    lib.ASFFaceFeatureExtractEx.argtypes = [
        c_void_p,
        POINTER(ASVLOFFSCREEN),
        POINTER(ASF_SingleFaceInfo),
        POINTER(ASF_FaceFeature),
    ]
    lib.ASFFaceFeatureExtractEx.restype = c_long
    lib.ASFFaceFeatureCompare.argtypes = [
        c_void_p,
        POINTER(ASF_FaceFeature),
        POINTER(ASF_FaceFeature),
        POINTER(c_float),
        c_int32,
    ]
    lib.ASFFaceFeatureCompare.restype = c_long
    return lib


def decode_image(data: bytes) -> tuple[np.ndarray, int, int]:
    """把任意常见图片解码为 BGR24、宽度 4 字节对齐的连续数组。"""
    if not data:
        raise ImageDecodeError("图片数据为空")
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
    except Exception as exc:  # noqa: BLE001
        raise ImageDecodeError("无法解析图片，请使用 JPG / PNG / BMP 格式") from exc

    image = ImageOps.exif_transpose(image)
    if image.mode != "RGB":
        image = image.convert("RGB")

    if max(image.size) > config.MAX_IMAGE_SIDE:
        image.thumbnail((config.MAX_IMAGE_SIDE, config.MAX_IMAGE_SIDE), Image.LANCZOS)

    array = np.asarray(image)
    if array.ndim != 3 or array.shape[2] != 3:
        raise ImageDecodeError("图片颜色格式不支持")
    height, width = array.shape[:2]
    width -= width % 4  # SDK 要求宽度 4 字节对齐
    if width < 16 or height < 16:
        raise ImageDecodeError("图片尺寸过小")
    bgr = np.ascontiguousarray(array[:, :width, ::-1])
    return bgr, width, height


def _largest_index(boxes: list[FaceBox]) -> int:
    return max(range(len(boxes)), key=lambda i: boxes[i].area) if boxes else -1


def _parse_timestamp(value: bytes | None) -> str | None:
    if not value:
        return None
    try:
        return datetime.fromtimestamp(int(value.decode("ascii", "ignore"))).strftime("%Y-%m-%d")
    except (ValueError, OSError):
        return value.decode("utf-8", "ignore") or None


# ------------------------------------------------------------------ 引擎
class FaceEngine:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._lib: ctypes.CDLL | None = None
        self._handle: c_void_p | None = None
        self._started = False
        self._ready = False
        self._activated = False
        self._mock = config.MOCK
        self._sdk_version = ""
        self._build_date = ""
        self._expires_from: str | None = None
        self._expires_to: str | None = None
        self._message = "SDK 尚未初始化"
        self._last_error: str | None = None

    # -------------------------------------------------- 生命周期
    @property
    def ready(self) -> bool:
        return self._ready

    @property
    def mock(self) -> bool:
        return self._mock

    def status(self) -> dict:
        return {
            "loaded": self._lib is not None,
            "activated": self._activated,
            "ready": self._ready,
            "mock": self._mock,
            "version": self._sdk_version,
            "build_date": self._build_date,
            "expires_from": self._expires_from,
            "expires_to": self._expires_to,
            "message": self._message,
            "threshold": config.THRESHOLD,
            "compare_model": config.COMPARE_MODEL,
            "compare_model_name": config.COMPARE_MODEL_NAME,
            "require_liveness": config.REQUIRE_LIVENESS,
        }

    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            self._started = True

            if self._mock:
                self._ready = True
                self._message = "模拟模式：未加载真实人脸 SDK，仅用于界面联调"
                self._sdk_version = "mock"
                return

            try:
                self._lib = _load_library()
            except Exception as exc:  # noqa: BLE001
                self._message = f"加载 SDK 动态库失败：{exc}"
                return

            try:
                version = self._lib.ASFGetVersion()
                self._sdk_version = (version.Version or b"").decode("utf-8", "ignore")
                self._build_date = (version.BuildDate or b"").decode("utf-8", "ignore")
            except Exception as exc:  # noqa: BLE001
                self._message = f"读取 SDK 版本失败：{exc}"
                return

            if not config.APPID or not config.SDKKEY:
                # 没有凭据时，如果本机已存在激活文件，仍然可以直接初始化引擎
                if self._has_active_file():
                    self._activated = True
                    self._message = "已使用本地激活文件（未配置 APPID / SDKKEY）"
                    self._init_engine()
                else:
                    self._message = "未配置 APPID / SDKKEY，请编辑 .env 后重启服务"
                return

            self._activate()
            if not self._activated:
                return

            self._init_engine()

    def stop(self) -> None:
        with self._lock:
            if self._lib is not None and self._handle is not None:
                try:
                    self._lib.ASFUninitEngine(self._handle)
                except Exception:  # noqa: BLE001
                    pass
            self._handle = None
            self._ready = False
            self._started = False

    def _activate(self) -> None:
        assert self._lib is not None
        try:
            result = self._lib.ASFOnlineActivation(
                config.APPID.encode("utf-8"), config.SDKKEY.encode("utf-8")
            )
        except Exception as exc:  # noqa: BLE001
            self._message = f"调用激活接口失败：{exc}"
            return

        if result == MOK or result == MERR_ASF_ALREADY_ACTIVATED:
            self._activated = True
            self._message = "SDK 已激活" if result == MOK else "SDK 已激活（激活文件已存在）"
            self._read_active_file_info()
            return

        # 在线激活失败（例如临时断网）时，如果本机已有有效激活文件，仍可继续初始化
        if self._has_active_file():
            self._activated = True
            self._message = (
                f"在线激活失败（{describe_error(int(result))}），已使用本地激活文件"
            )
            return

        self._activated = False
        self._message = f"SDK 激活失败：{describe_error(int(result))}"
        self._last_error = f"ASFOnlineActivation -> {int(result)}"

    def _has_active_file(self) -> bool:
        """判断本机是否已存在激活文件（存在则无需再次联网激活）。"""
        if self._lib is None:
            return False
        info = ASF_ActiveFileInfo()
        try:
            result = self._lib.ASFGetActiveFileInfo(byref(info))
        except Exception:  # noqa: BLE001
            return False
        if result != MOK:
            return False
        self._expires_from = _parse_timestamp(info.startTime)
        self._expires_to = _parse_timestamp(info.endTime)
        return True

    def _read_active_file_info(self) -> None:
        self._has_active_file()

    def _init_engine(self) -> None:
        assert self._lib is not None
        mask = (
            ASF_FACE_DETECT
            | ASF_FACERECOGNITION
            | ASF_AGE
            | ASF_GENDER
            | ASF_FACE3DANGLE
            | ASF_LIVENESS
        )
        handle = c_void_p()
        result = self._lib.ASFInitEngine(
            c_int32(ASF_DETECT_MODE_IMAGE),
            c_int32(ASF_OP_0_ONLY),
            c_int32(config.DETECT_SCALE),
            c_int32(config.MAX_FACES),
            c_int32(mask),
            byref(handle),
        )
        if result != MOK:
            self._handle = None
            self._ready = False
            self._message = f"初始化人脸引擎失败：{describe_error(int(result))}"
            self._last_error = f"ASFInitEngine -> {int(result)}"
            return

        self._handle = handle
        self._ready = True
        self._message = "人脸引擎已就绪"

        threshold = ASF_LivenessThreshold()
        threshold.thresholdmodel_BGR = 0.5
        threshold.thresholdmodel_IR = 0.7
        try:
            self._lib.ASFSetLivenessParam(handle, byref(threshold))
        except Exception:  # noqa: BLE001
            pass

    def _ensure_ready(self) -> None:
        if not self._ready or (self._handle is None and not self._mock):
            raise EngineNotReady(self._message or "人脸引擎未就绪")

    # -------------------------------------------------- 图像准备
    @staticmethod
    def _offscreen(bgr: np.ndarray) -> tuple[ASVLOFFSCREEN, ctypes.Array]:
        height, width = bgr.shape[:2]
        buffer = (c_ubyte * (width * height * 3)).from_buffer_copy(bgr.tobytes())
        offscreen = ASVLOFFSCREEN()
        offscreen.u32PixelArrayFormat = ASVL_PAF_RGB24_B8G8R8
        offscreen.i32Width = width
        offscreen.i32Height = height
        offscreen.ppu8Plane[0] = cast(buffer, POINTER(c_ubyte))
        offscreen.pi32Pitch[0] = width * 3
        return offscreen, buffer

    def _detect_native(
        self, offscreen: ASVLOFFSCREEN, width: int, height: int
    ) -> tuple[ASF_MultiFaceInfo, list[FaceBox]]:
        assert self._lib is not None and self._handle is not None
        multi = ASF_MultiFaceInfo()
        result = self._lib.ASFDetectFacesEx(
            self._handle, byref(offscreen), byref(multi), c_int32(ASF_DETECT_MODEL_RGB)
        )
        if result != MOK:
            raise ArcFaceError(f"人脸检测失败：{describe_error(int(result))}", int(result))

        boxes: list[FaceBox] = []
        for index in range(int(multi.faceNum)):
            rect = multi.faceRect[index]
            left = max(0, min(int(rect.left), width - 1))
            top = max(0, min(int(rect.top), height - 1))
            right = max(left + 1, min(int(rect.right), width))
            bottom = max(top + 1, min(int(rect.bottom), height))
            orient = int(multi.faceOrient[index]) if multi.faceOrient else 0
            boxes.append(FaceBox(left, top, right, bottom, orient))
        return multi, boxes

    # -------------------------------------------------- 对外接口
    def detect(self, data: bytes) -> tuple[list[FaceBox], int, int]:
        """检测人脸，返回（人脸框列表, 图片宽, 图片高）。"""
        with self._lock:
            self._ensure_ready()
            bgr, width, height = decode_image(data)
            if self._mock:
                return [self._mock_box(width, height)], width, height
            offscreen, _buffer = self._offscreen(bgr)
            _, boxes = self._detect_native(offscreen, width, height)
            return boxes, width, height

    def enroll(self, data: bytes) -> EnrollResult:
        """注册：要求画面中恰好一张人脸，返回可持久化的人脸特征。"""
        with self._lock:
            self._ensure_ready()
            bgr, width, height = decode_image(data)
            if self._mock:
                return EnrollResult(
                    feature=self._mock_feature(bgr),
                    box=self._mock_box(width, height),
                    width=width,
                    height=height,
                    faces=1,
                    sdk_version="mock",
                )

            offscreen, _buffer = self._offscreen(bgr)
            _multi, boxes = self._detect_native(offscreen, width, height)
            if not boxes:
                raise NoFaceError("未检测到人脸，请正对摄像头后重试")
            if len(boxes) > 1:
                raise MultiFaceError(f"检测到 {len(boxes)} 张人脸，注册时画面中只能有一人")

            box = boxes[0]
            single = ASF_SingleFaceInfo()
            single.faceRect = MRECT(box.left, box.top, box.right, box.bottom)
            single.faceOrient = box.orient
            feature = ASF_FaceFeature()
            result = self._lib.ASFFaceFeatureExtractEx(  # type: ignore[union-attr]
                self._handle, byref(offscreen), byref(single), byref(feature)
            )
            if result != MOK:
                raise ArcFaceError(
                    f"人脸特征提取失败：{describe_error(int(result))}", int(result)
                )
            size = int(feature.featureSize)
            if size <= 0 or size > 1_000_000 or not feature.feature:
                raise ArcFaceError("人脸特征数据异常，请重新采集")
            raw = string_at(feature.feature, size )
            return EnrollResult(
                feature=raw,
                box=box,
                width=width,
                height=height,
                faces=len(boxes),
                sdk_version=self._sdk_version,
            )

    def verify(
        self, data: bytes, enrolled_feature: bytes, check_liveness: bool = False
    ) -> VerifyResult:
        """比对：返回相似度以及（可选的）活体/年龄/性别信息。"""
        with self._lock:
            self._ensure_ready()
            bgr, width, height = decode_image(data)
            if self._mock:
                return VerifyResult(
                    similarity=self._mock_similarity(bgr, enrolled_feature),
                    box=self._mock_box(width, height),
                    width=width,
                    height=height,
                    faces=1,
                    liveness=1 if check_liveness else None,
                    age=28 if check_liveness else None,
                    gender="男" if check_liveness else None,
                )

            offscreen, _buffer = self._offscreen(bgr)
            multi, boxes = self._detect_native(offscreen, width, height)
            if not boxes:
                raise NoFaceError("未检测到人脸，请正对摄像头后重试")

            index = _largest_index(boxes)
            box = boxes[index]

            liveness: int | None = None
            age: int | None = None
            gender: str | None = None
            if check_liveness:
                liveness, age, gender = self._process_attributes(offscreen, multi, index)

            single = ASF_SingleFaceInfo()
            single.faceRect = MRECT(box.left, box.top, box.right, box.bottom)
            single.faceOrient = box.orient
            feature = ASF_FaceFeature()
            result = self._lib.ASFFaceFeatureExtractEx(  # type: ignore[union-attr]
                self._handle, byref(offscreen), byref(single), byref(feature)
            )
            if result != MOK:
                raise ArcFaceError(
                    f"人脸特征提取失败：{describe_error(int(result))}", int(result)
                )
            size = int(feature.featureSize)
            if size <= 0 or not feature.feature:
                raise ArcFaceError("人脸特征数据异常，请重新采集")
            probe = string_at(feature.feature, size)

            similarity = self._compare_features(probe, enrolled_feature)
            return VerifyResult(
                similarity=similarity,
                box=box,
                width=width,
                height=height,
                faces=len(boxes),
                liveness=liveness,
                age=age,
                gender=gender,
            )

    # -------------------------------------------------- 内部实现
    def _process_attributes(
        self, offscreen: ASVLOFFSCREEN, multi: ASF_MultiFaceInfo, index: int
    ) -> tuple[int | None, int | None, str | None]:
        assert self._lib is not None and self._handle is not None
        mask = ASF_AGE | ASF_GENDER | ASF_FACE3DANGLE | ASF_LIVENESS
        result = self._lib.ASFProcessEx(self._handle, byref(offscreen), byref(multi), c_int32(mask))
        if result != MOK:
            return None, None, None

        liveness: int | None = None
        age: int | None = None
        gender: str | None = None

        info = ASF_LivenessInfo()
        if self._lib.ASFGetLivenessScore(self._handle, byref(info)) == MOK and info.isLive:
            liveness_index = index if 0 <= index < int(info.num) else 0
            liveness = int(info.isLive[liveness_index])

        ages = ASF_AgeInfo()
        if self._lib.ASFGetAge(self._handle, byref(ages)) == MOK and ages.ageArray:
            value = int(ages.ageArray[index]) if index < int(ages.num) else int(ages.ageArray[0])
            age = value if value > 0 else None

        genders = ASF_GenderInfo()
        if self._lib.ASFGetGender(self._handle, byref(genders)) == MOK and genders.genderArray:
            value = (
                int(genders.genderArray[index])
                if index < int(genders.num)
                else int(genders.genderArray[0])
            )
            gender = {0: "男", 1: "女"}.get(value)
        return liveness, age, gender

    def _compare_features(self, feature_a: bytes, feature_b: bytes) -> float:
        assert self._lib is not None and self._handle is not None
        if not feature_b:
            raise ArcFaceError("未找到已注册的人脸特征")

        buffer_a = (c_ubyte * len(feature_a)).from_buffer_copy(feature_a)
        buffer_b = (c_ubyte * len(feature_b)).from_buffer_copy(feature_b)
        face_a = ASF_FaceFeature(cast(buffer_a, POINTER(c_ubyte)), len(feature_a))
        face_b = ASF_FaceFeature(cast(buffer_b, POINTER(c_ubyte)), len(feature_b))
        score = c_float(0.0)
        result = self._lib.ASFFaceFeatureCompare(
            self._handle, byref(face_a), byref(face_b), byref(score), c_int32(config.COMPARE_MODEL)
        )
        if result != MOK:
            raise ArcFaceError(f"人脸比对失败：{describe_error(int(result))}", int(result))
        return float(score.value)

    # -------------------------------------------------- 模拟模式
    @staticmethod
    def _mock_box(width: int, height: int) -> FaceBox:
        box_w = int(width * 0.36)
        box_h = int(height * 0.52)
        left = (width - box_w) // 2
        top = int(height * 0.18)
        return FaceBox(left, top, left + box_w, top + box_h, 1)

    @staticmethod
    def _mock_vector(bgr: np.ndarray) -> np.ndarray:
        image = Image.fromarray(np.ascontiguousarray(bgr[:, :, ::-1])).convert("L")
        image = image.resize((32, 32), Image.BILINEAR)
        vector = np.asarray(image, dtype=np.float32).ravel()
        vector = vector - float(vector.mean())
        norm = float(np.linalg.norm(vector))
        if norm < 1e-6:
            norm = 1.0
        return vector / norm

    def _mock_feature(self, bgr: np.ndarray) -> bytes:
        # 模拟特征固定 4096 字节（1024 个 float32），与真实特征互不兼容
        return self._mock_vector(bgr).astype("<f4").tobytes()

    def _mock_similarity(self, bgr: np.ndarray, enrolled_feature: bytes) -> float:
        try:
            vector = np.frombuffer(enrolled_feature, dtype="<f4")
        except (ValueError, TypeError):
            return 0.0
        if vector.size != 1024:
            return 0.0
        probe = self._mock_vector(bgr)
        score = float(np.dot(probe, vector))
        return max(0.0, min(1.0, score))


engine = FaceEngine()
