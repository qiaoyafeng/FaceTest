"""FastAPI 应用：人员注册、人脸比对、比对记录。"""

from __future__ import annotations

import base64
import csv
import io
import logging
import re
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import numpy as np
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Receive, Scope, Send

from . import config, db
from .engines.base import FaceError
from .engines.registry import Registry
from .pipeline import Pipeline
from .sessions import SessionManager
from .arcface import (
    ArcFaceError,
    EngineNotReady,
    FaceBox,
    ImageDecodeError,
    MultiFaceError,
    NoFaceError,
    decode_image,
    engine,
)

registry = Registry()
pipeline = Pipeline(registry)
sessions = SessionManager(config.settings.confirm_frames, config.settings.session_ttl, config.settings.max_sessions)

logger = logging.getLogger("arcface")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

DATA_URL_RE = re.compile(r"^data:image/[A-Za-z0-9.+\-]+;base64,", re.IGNORECASE)
WHITESPACE_RE = re.compile(r"\s+")

LIVENESS_TEXT = {
    1: "真人",
    0: "非真人（疑似照片/翻拍）",
    -1: "不确定",
    -2: "画面中超过一张人脸",
    -3: "人脸过小",
    -4: "人脸角度过大",
    -5: "人脸超出边界",
}


# ------------------------------------------------------------------ 启动/关闭
@asynccontextmanager
async def lifespan(_: FastAPI):
    config.ensure_dirs()
    db.init_db()
    await run_in_threadpool(registry.start)
    for name, status in registry.status().items():
        logger.info("引擎 %s: %s", name, status.get("message"))
    try:
        yield
    finally:
        await run_in_threadpool(registry.stop)


class RootPathMiddleware:
    """子路径反代兼容：把请求 path 归一成带 APP_ROOT_PATH 前缀的形式。

    Starlette 按 scope["root_path"] 从 path 中剥离前缀来匹配路由与静态挂载。
    若反向代理已剥离前缀（如 proxy_pass http://127.0.0.1:8000/），Mount 会把
    子作用域的 root_path 叠成「前缀+挂载点」，而 path 无前缀可剥，静态文件就会 404。
    在路由前补齐前缀后，代理剥离或不剥离前缀两种写法都能正确匹配。
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        root = config.ROOT_PATH
        if root and scope["type"] in ("http", "websocket"):
            path = scope.get("path", "")
            if path == root:
                scope = dict(scope)
                scope["path"] = root + "/"
                raw = scope.get("raw_path")
                if raw is not None:
                    scope["raw_path"] = raw + b"/"
            elif not path.startswith(root + "/"):
                scope = dict(scope)
                scope["path"] = root + path
                raw = scope.get("raw_path")
                if raw is not None:
                    scope["raw_path"] = root.encode() + raw
        await self.app(scope, receive, send)


app = FastAPI(
    title="人脸比对台",
    description="基于 InsightFace 2.1 的人脸注册 / 1:1 比对 / 记录服务（可选启用 Windows ArcFace）",
    version="1.0.0",
    lifespan=lifespan,
)
# FastAPI 0.168 起构造参数 root_path 已弃用；等价地直接赋值，
# 每次请求会把前缀注入 scope，供路由剥离与 OpenAPI 生成带前缀 URL
app.root_path = config.ROOT_PATH
app.add_middleware(RootPathMiddleware)


# ------------------------------------------------------------------ 请求模型
class RegisterPayload(BaseModel):
    name: str = Field(..., description="姓名")
    employee_no: str | None = Field(None, description="工号/编号")
    department: str | None = Field(None, description="部门")
    note: str | None = Field(None, description="备注")
    image: str = Field(..., description="Base64 或 data URL 格式的人脸照片")


class ComparePayload(BaseModel):
    user_id: int = Field(..., description="选定人员的 ID")
    image: str = Field(..., description="摄像头抓拍图片（Base64 / data URL）")
    check_liveness: bool | None = Field(None, description="兼容旧参数，真实比对始终检测活体")
    engine: str | None = None
    session_id: str | None = Field(None, max_length=64)
    frame_seq: int | None = Field(None, ge=0)


class FacePayload(BaseModel):
    engine: str | None = None
    image: str | None = None


# ------------------------------------------------------------------ 通用工具
def decode_image_payload(payload: str) -> bytes:
    if not payload or not payload.strip():
        raise HTTPException(
            status_code=400, detail={"code": "empty_image", "message": "缺少图片数据"}
        )
    if len(payload) > config.MAX_PAYLOAD_CHARS:
        raise HTTPException(
            status_code=413,
            detail={"code": "image_too_large", "message": "图片过大，请缩小后重试"},
        )
    raw = DATA_URL_RE.sub("", payload.strip())
    raw = WHITESPACE_RE.sub("", raw)
    try:
        data = base64.b64decode(raw, validate=True)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=400, detail={"code": "bad_base64", "message": "图片数据格式错误"}
        ) from exc
    if len(data) > config.MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(
            status_code=413,
            detail={"code": "image_too_large", "message": "图片超过大小限制"},
        )
    if len(data) < 128:
        raise HTTPException(
            status_code=400, detail={"code": "image_too_small", "message": "图片数据不完整"}
        )
    return data


def _save_face_crop(bgr: np.ndarray, box: FaceBox) -> str:
    height, width = bgr.shape[:2]
    margin_x = int(box.width * 0.35)
    margin_y = int(box.height * 0.45)
    left = max(0, box.left - margin_x)
    right = min(width, box.right + margin_x)
    top = max(0, box.top - margin_y)
    bottom = min(height, box.bottom + margin_y)
    if right <= left or bottom <= top:
        left, top, right, bottom = box.left, box.top, box.right, box.bottom

    crop = np.ascontiguousarray(bgr[top:bottom, left:right, ::-1])
    from PIL import Image  # 延迟导入，避免启动时加载

    image = Image.fromarray(crop)
    image.thumbnail((480, 480), Image.LANCZOS)

    filename = f"face_{datetime.now():%Y%m%d%H%M%S}_{uuid4().hex[:8]}.jpg"
    image.save(config.FACES_DIR / filename, "JPEG", quality=90, optimize=True)
    return filename


def _save_snapshot(bgr: np.ndarray) -> str:
    from PIL import Image

    image = Image.fromarray(np.ascontiguousarray(bgr[:, :, ::-1]))
    image.thumbnail((720, 720), Image.LANCZOS)
    filename = f"snap_{datetime.now():%Y%m%d%H%M%S}_{uuid4().hex[:8]}.jpg"
    image.save(config.SNAPSHOTS_DIR / filename, "JPEG", quality=82, optimize=True)
    return filename


def _clean(value: str | None, limit: int) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value[:limit] if value else None


def _safe_remove(base: Path, filename: str | None) -> None:
    if not filename:
        return
    candidate = (base / Path(filename).name).resolve()
    try:
        if candidate.is_file() and candidate.parent == base.resolve():
            candidate.unlink()
    except OSError:
        logger.warning("删除文件失败: %s", candidate)


# ------------------------------------------------------------------ 异常处理
@app.exception_handler(FaceError)
async def face_exception_handler(request: Request, exc: FaceError) -> JSONResponse:
    logger.warning("接口失败 %s %s -> HTTP %s code=%s：%s", request.method, request.url.path, exc.status, exc.code, exc)
    return JSONResponse(status_code=exc.status, content={"detail": {"code": exc.code, "message": str(exc)}})


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    detail = exc.detail
    if isinstance(detail, dict):
        code, message = detail.get("code") or "-", detail.get("message") or str(detail)
    else:
        code, message = "-", str(detail)
    logger.warning("接口失败 %s %s -> HTTP %s code=%s：%s", request.method, request.url.path, exc.status_code, code, message)
    return JSONResponse(status_code=exc.status_code, content={"detail": detail}, headers=exc.headers)


ERROR_STATUS = {
    EngineNotReady: 503,
    NoFaceError: 422,
    MultiFaceError: 422,
    ImageDecodeError: 400,
    ArcFaceError: 500,
}
ERROR_CODE = {
    EngineNotReady: "engine_not_ready",
    NoFaceError: "no_face",
    MultiFaceError: "multi_face",
    ImageDecodeError: "bad_image",
    ArcFaceError: "sdk_error",
}


@app.exception_handler(ArcFaceError)
async def arcface_exception_handler(_: Request, exc: ArcFaceError) -> JSONResponse:
    status_code = 500
    code = "sdk_error"
    for cls in type(exc).__mro__:
        if cls in ERROR_STATUS:
            status_code = ERROR_STATUS[cls]
            code = ERROR_CODE[cls]
            break
    logger.warning("ArcFace 调用失败(%s): %s", code, exc)
    return JSONResponse(
        status_code=status_code,
        content={"detail": {"code": code, "message": str(exc)}},
    )


# ------------------------------------------------------------------ 静态资源
app.mount(
    "/media/faces",
    StaticFiles(directory=str(config.FACES_DIR), check_dir=False),
    name="faces",
)
app.mount(
    "/media/snapshots",
    StaticFiles(directory=str(config.SNAPSHOTS_DIR), check_dir=False),
    name="snapshots",
)
app.mount("/static", StaticFiles(directory=str(config.STATIC_DIR)), name="static")


@app.get("/", include_in_schema=False)
def index() -> Response:
    # 子路径反代部署时，把 APP_ROOT_PATH 注入页面里的资源前缀占位符
    html = (config.STATIC_DIR / "index.html").read_text(encoding="utf-8")
    return Response(
        html.replace("__APP_ROOT__", config.ROOT_PATH),
        media_type="text/html",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> Response:
    return Response(status_code=204)


# ------------------------------------------------------------------ 接口
@app.get("/api/health", summary="服务与 SDK 状态")
def health() -> dict:
    statuses = registry.status()
    policy = pipeline.policy
    sdk = statuses.get(policy.default_engine, {})
    return {
        "ok": True, "sdk": sdk, "engines": statuses,
        "stats": db.record_stats(), "mock": sdk.get("mock", False),
        "default_engine": policy.default_engine, "threshold": policy.score_threshold(policy.default_engine),
        "thresholds": {n: policy.score_threshold(n) for n in statuses},
        "compare_model": policy.compare_model, "compare_model_name": config.COMPARE_MODEL_NAME,
        "require_liveness": True, "confirm_frames": policy.confirm_frames,
        "config_fingerprint": policy.fingerprint,
    }


@app.get("/api/users", summary="人员列表")
def users(search: str = Query("", max_length=64)) -> dict:
    items = db.list_users(search.strip())
    return {"total": len(items), "items": items}


@app.post("/api/users", status_code=201, summary="注册人员（姓名 + 人脸）")
def register(payload: RegisterPayload) -> dict:
    name = (payload.name or "").strip()
    if not name:
        raise HTTPException(
            status_code=422, detail={"code": "bad_name", "message": "姓名不能为空"}
        )
    if len(name) > 32:
        raise HTTPException(
            status_code=422, detail={"code": "bad_name", "message": "姓名过长（最多 32 字）"}
        )

    employee_no = _clean(payload.employee_no, 32)
    department = _clean(payload.department, 64)
    note = _clean(payload.note, 200)

    data = decode_image_payload(payload.image)
    results, states = pipeline.enroll_all(data)
    for engine_name, state in states.items():
        if not state.get("ready"):
            logger.warning("注册引擎 %s 未通过 code=%s：%s", engine_name, state.get("code"), state.get("message"))
    if not results:
        reasons = "；".join(dict.fromkeys(state.get("message") or state.get("code") or "未知原因" for state in states.values()))
        raise HTTPException(
            status_code=422,
            detail={"code": "enrollment_failed", "message": reasons or "已启用的人脸引擎均未完成注册，请检查质量和引擎状态", "engines": states},
        )
    bgr, _, _ = decode_image(data)
    photo = _save_face_crop(bgr, next(iter(results.values())).box)

    try:
        user_id = db.create_user(
            name=name,
            employee_no=employee_no,
            department=department,
            note=note,
            templates=[value.template for value in results.values()],
            photo=photo,
        )
    except Exception as exc:  # sqlite3.IntegrityError 等
        _safe_remove(config.FACES_DIR, photo)
        if "UNIQUE" in str(exc).upper():
            raise HTTPException(
                status_code=409,
                detail={"code": "duplicate_employee_no", "message": "工号已存在，请勿重复注册"},
            ) from exc
        raise

    logger.info("注册人员 #%s 引擎=%s", user_id, list(results))
    return {
        "id": user_id,
        "name": name,
        "employee_no": employee_no,
        "department": department,
        "note": note,
        "photo_url": f"/media/faces/{photo}",
        "feature_size": sum(len(value.template.feature) for value in results.values()),
        "engines": states,
        "features": db.feature_states(user_id),
        "created_at": db.now_text(),
    }


@app.post("/api/users/{user_id}/faces", summary="为已有人员补录选定引擎")
def supplement_face(user_id: int, payload: FacePayload) -> dict:
    user = db.get_user(user_id)
    if user is None:
        raise FaceError("人员不存在", "not_found", 404)
    name = payload.engine or pipeline.policy.default_engine
    if payload.image:
        data = decode_image_payload(payload.image)
    else:
        photo = user.get("photo")
        if not photo:
            raise FaceError("没有原注册照片，请重新采集", "feature_missing")
        path = config.FACES_DIR / Path(photo).name
        if not path.is_file():
            raise FaceError("原注册照片不存在，请重新采集", "feature_missing")
        data = path.read_bytes()
    result = pipeline.enroll(name, data)
    db.save_template(user_id, result.template)
    return {"id": user_id, "engine": name, "ready": True, "features": db.feature_states(user_id)}


@app.delete("/api/users/{user_id}", summary="删除人员")
def remove_user(user_id: int) -> dict:
    deleted, photo = db.delete_user(user_id)
    if not deleted:
        raise HTTPException(
            status_code=404, detail={"code": "not_found", "message": "人员不存在"}
        )
    _safe_remove(config.FACES_DIR, photo)
    return {"deleted": True, "id": user_id}


@app.post("/api/detect", summary="人脸检测（用于摄像头实时框选）")
def detect(payload: dict) -> dict:
    data = decode_image_payload(str(payload.get("image") or ""))
    name = payload.get("engine") or pipeline.policy.default_engine
    boxes, width, height = registry.get(name).detect(data)
    return {
        "engine": name,
        "faces": [box.as_dict() for box in boxes],
        "width": width,
        "height": height,
    }


@app.post("/api/compare", summary="与指定人员做人脸比对")
def compare(payload: ComparePayload, request: Request) -> dict:
    user = db.get_user(payload.user_id)
    if user is None:
        raise HTTPException(
            status_code=404, detail={"code": "not_found", "message": "所选人员不存在"}
        )

    data = decode_image_payload(payload.image)
    name = payload.engine or pipeline.policy.default_engine
    registry.get(name)
    template = db.get_template(user["id"], name, registry.status()[name])
    result = pipeline.verify(name, data, template)
    if not result["success"]:
        logger.info("比对未通过 user=%s 引擎=%s status=%s：%s", user["id"], name, result["status"], result["message"])
    result["record_id"] = _persist_result(user, data, request, result)
    return result


def _persist_result(user, data, request, result):
    snapshot = None
    try:
        snapshot = _save_snapshot(decode_image(data)[0])
    except ImageDecodeError:
        pass
    try:
        record_id = db.add_record(
            user_id=user["id"], user_name=user["name"], matched=result["matched"],
            confidence=result["similarity"], threshold=result["threshold"], liveness=result["liveness"],
            age=result["age"], gender=result["gender"], faces_detected=result["faces"], snapshot=snapshot,
            client_ip=request.client.host if request.client else None, mode=result["mode"],
            success=result["success"], engine=result["engine"], model_id=result["model_id"],
            model_fingerprint=result["model_fingerprint"], reason=result["reason"],
            config_fingerprint=result["config_fingerprint"], stages=result["stages"],
            metrics={
                **result["metrics"], "quality_thresholds": result["quality_thresholds"],
                "quality_failures": result.get("quality_failures", []),
                "liveness_threshold": result["liveness_threshold"], "devices": result["devices"],
                "fallback_reasons": result["fallback_reasons"],
            },
            session_id=result.get("session_id"), elapsed_ms=result["elapsed_ms"],
        )
    except Exception:
        _safe_remove(config.SNAPSHOTS_DIR, snapshot)
        raise
    result.update(user={k: user[k] for k in ("id", "name", "employee_no", "department")},
                  snapshot_url=f"/media/snapshots/{snapshot}" if snapshot else None, created_at=db.now_text())
    result["user"]["photo_url"] = f"/media/faces/{user['photo']}" if user["photo"] else None
    return record_id


@app.post("/api/compare/live", summary="实时比对（连续帧，成功才写记录）")
def compare_live(payload: ComparePayload, request: Request) -> dict:
    """供前端在“开始比对”后持续调用：每帧返回检测/比对状态，只有成功时才落库。"""
    user = db.get_user(payload.user_id)
    if user is None:
        raise HTTPException(
            status_code=404, detail={"code": "not_found", "message": "所选人员不存在"}
        )

    data = decode_image_payload(payload.image)
    name = payload.engine or pipeline.policy.default_engine
    registry.get(name)
    status = registry.status()[name]
    template = db.get_template(user["id"], name, status)
    binding = (user["id"], name, status["model_id"], status["model_fingerprint"], status.get("mode", "real"), pipeline.policy.fingerprint)
    return sessions.process(payload.session_id, binding, payload.frame_seq, data,
                            lambda: pipeline.verify(name, data, template),
                            lambda result: _persist_result(user, data, request, result))


@app.get("/api/records", summary="比对记录")
def records(
    limit: int = Query(100, ge=1, le=500),
    only_success: bool = Query(False),
    user_id: int | None = Query(None),
) -> dict:
    items = db.list_records(limit=limit, only_success=only_success, user_id=user_id)
    return {"total": len(items), "items": items, "stats": db.record_stats()}


@app.get("/api/records/export.csv", summary="导出比对记录 CSV")
def export_records(limit: int = Query(2000, ge=1, le=5000)) -> Response:
    rows = db.list_records(limit=limit)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        ["记录号", "时间", "姓名", "最终结果", "相似度", "阈值", "活体", "年龄", "性别", "人脸数", "模式", "引擎", "模型", "原因", "配置", "阶段"]
    )
    for row in rows:
        writer.writerow(
            [
                row["id"],
                row["created_at"],
                row["user_name"] or "",
                "未知（历史记录）" if row["success"] is None else "模拟成功" if row["success"] and row["mode"] == "mock" else "成功" if row["success"] else "失败",
                f"{row['confidence']:.4f}",
                f"{row['threshold']:.2f}",
                LIVENESS_TEXT.get(row["liveness"], "") if row["liveness"] is not None else "",
                row["age"] if row["age"] is not None else "",
                row["gender"] or "",
                row["faces_detected"] if row["faces_detected"] is not None else "",
                "模拟" if row["mode"] == "mock" else "真实",
                row["engine"], row["model_id"], row["reason"], row["config_fingerprint"], str(row["stages"]),
            ]
        )
    content = "\ufeff" + buffer.getvalue()
    return Response(
        content=content.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="face_records.csv"'},
    )
