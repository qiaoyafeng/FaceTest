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
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from . import config, db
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
    await run_in_threadpool(engine.start)
    status = engine.status()
    logger.info("SDK: %s", status["message"])
    if status["version"]:
        logger.info("SDK 版本: %s (%s)", status["version"], status["build_date"])
    if status["expires_to"]:
        logger.info("激活有效期至: %s", status["expires_to"])
    yield
    await run_in_threadpool(engine.stop)


app = FastAPI(
    title="ArcFace 人脸比对台",
    description="基于虹软 ArcFace 3.0 Windows x64 SDK 的人脸注册 / 比对 / 记录服务",
    version="1.0.0",
    lifespan=lifespan,
)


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
    check_liveness: bool | None = Field(None, description="是否进行 RGB 活体检测")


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
def index() -> FileResponse:
    return FileResponse(
        config.STATIC_DIR / "index.html", headers={"Cache-Control": "no-store"}
    )


@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> Response:
    return Response(status_code=204)


# ------------------------------------------------------------------ 接口
@app.get("/api/health", summary="服务与 SDK 状态")
def health() -> dict:
    status = engine.status()
    stats = db.record_stats()
    return {
        "ok": True,
        "sdk": status,
        "stats": stats,
        "mock": status["mock"],
        "threshold": config.THRESHOLD,
        "compare_model": config.COMPARE_MODEL,
        "compare_model_name": config.COMPARE_MODEL_NAME,
        "require_liveness": config.REQUIRE_LIVENESS,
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
    result = engine.enroll(data)
    bgr, _, _ = decode_image(data)
    photo = _save_face_crop(bgr, result.box)

    try:
        user_id = db.create_user(
            name=name,
            employee_no=employee_no,
            department=department,
            note=note,
            feature=result.feature,
            sdk_version=result.sdk_version,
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

    logger.info("注册人员 #%s %s（特征 %s 字节）", user_id, name, len(result.feature))
    return {
        "id": user_id,
        "name": name,
        "employee_no": employee_no,
        "department": department,
        "note": note,
        "photo_url": f"/media/faces/{photo}",
        "feature_size": len(result.feature),
        "created_at": db.now_text(),
    }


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
    boxes, width, height = engine.detect(data)
    return {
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
    # 配置要求活体时必须检测；否则按请求参数决定（仅用于展示活体/年龄/性别）
    check_liveness = bool(config.REQUIRE_LIVENESS or payload.check_liveness)
    result = engine.verify(data, bytes(user["feature"]), check_liveness=check_liveness)

    threshold = config.THRESHOLD
    matched = result.similarity >= threshold
    liveness_ok = True if not config.REQUIRE_LIVENESS else result.liveness == 1
    success = bool(matched and liveness_ok)

    snapshot = _save_snapshot(decode_image(data)[0])
    created_at = db.now_text()
    record_id = db.add_record(
        user_id=user["id"],
        user_name=user["name"],
        matched=matched,
        confidence=result.similarity,
        threshold=threshold,
        liveness=result.liveness,
        age=result.age,
        gender=result.gender,
        faces_detected=result.faces,
        snapshot=snapshot,
        client_ip=request.client.host if request.client else None,
        mode="mock" if engine.mock else "real",
    )

    logger.info(
        "比对 #%s 用户=%s 相似度=%.4f 阈值=%.2f 结果=%s",
        record_id,
        user["name"],
        result.similarity,
        threshold,
        "成功" if success else "失败",
    )

    return {
        "record_id": record_id,
        "user": {
            "id": user["id"],
            "name": user["name"],
            "employee_no": user["employee_no"],
            "department": user["department"],
            "photo_url": f"/media/faces/{user['photo']}" if user["photo"] else None,
        },
        "matched": matched,
        "success": success,
        "similarity": round(result.similarity, 4),
        "threshold": threshold,
        "liveness": result.liveness,
        "liveness_text": LIVENESS_TEXT.get(result.liveness) if result.liveness is not None else None,
        "age": result.age,
        "gender": result.gender,
        "faces": result.faces,
        "mode": "mock" if engine.mock else "real",
        "snapshot_url": f"/media/snapshots/{snapshot}",
        "created_at": created_at,
    }


@app.post("/api/compare/live", summary="实时比对（连续帧，成功才写记录）")
def compare_live(payload: ComparePayload, request: Request) -> dict:
    """供前端在“开始比对”后持续调用：每帧返回检测/比对状态，只有成功时才落库。"""
    user = db.get_user(payload.user_id)
    if user is None:
        raise HTTPException(
            status_code=404, detail={"code": "not_found", "message": "所选人员不存在"}
        )

    data = decode_image_payload(payload.image)
    check_liveness = bool(config.REQUIRE_LIVENESS or payload.check_liveness)
    threshold = config.THRESHOLD
    mode = "mock" if engine.mock else "real"

    try:
        result = engine.verify(data, bytes(user["feature"]), check_liveness=check_liveness)
    except NoFaceError:
        return {
            "status": "no_face",
            "success": False,
            "matched": False,
            "similarity": 0.0,
            "threshold": threshold,
            "faces": 0,
            "liveness": None,
            "liveness_text": None,
            "age": None,
            "gender": None,
            "box": None,
            "width": None,
            "height": None,
            "mode": mode,
            "message": "未检测到人脸，请正对摄像头",
        }

    base = {
        "matched": False,
        "similarity": round(result.similarity, 4),
        "threshold": threshold,
        "faces": result.faces,
        "liveness": result.liveness,
        "liveness_text": LIVENESS_TEXT.get(result.liveness)
        if result.liveness is not None
        else None,
        "age": result.age,
        "gender": result.gender,
        "box": result.box.as_dict(),
        "width": result.width,
        "height": result.height,
        "mode": mode,
    }

    if result.faces > 1:
        return {
            **base,
            "status": "multi_face",
            "success": False,
            "message": f"检测到 {result.faces} 张人脸，请确保画面中只有一人",
        }

    matched = result.similarity >= threshold
    liveness_ok = True if not config.REQUIRE_LIVENESS else result.liveness == 1
    if not matched or not liveness_ok:
        if not matched:
            status = "low_similarity"
            message = (
                f"相似度 {result.similarity:.2f} 低于阈值 {threshold:.2f}，"
                "请调整角度或光线，系统会自动继续比对"
            )
        else:
            status = "liveness_failed"
            message = "活体检测未通过，请使用真人实时拍摄"
        return {
            **base,
            "status": status,
            "success": False,
            "matched": matched,
            "message": message,
        }

    snapshot = _save_snapshot(decode_image(data)[0])
    created_at = db.now_text()
    record_id = db.add_record(
        user_id=user["id"],
        user_name=user["name"],
        matched=True,
        confidence=result.similarity,
        threshold=threshold,
        liveness=result.liveness,
        age=result.age,
        gender=result.gender,
        faces_detected=result.faces,
        snapshot=snapshot,
        client_ip=request.client.host if request.client else None,
        mode=mode,
    )
    logger.info(
        "实时比对成功 #%s 用户=%s 相似度=%.4f 阈值=%.2f",
        record_id,
        user["name"],
        result.similarity,
        threshold,
    )

    return {
        **base,
        "status": "success",
        "success": True,
        "matched": True,
        "record_id": record_id,
        "user": {
            "id": user["id"],
            "name": user["name"],
            "employee_no": user["employee_no"],
            "department": user["department"],
            "photo_url": f"/media/faces/{user['photo']}" if user["photo"] else None,
        },
        "snapshot_url": f"/media/snapshots/{snapshot}",
        "created_at": created_at,
        "message": "比对成功",
    }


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
        ["记录号", "时间", "姓名", "结果", "相似度", "阈值", "活体", "年龄", "性别", "人脸数", "模式"]
    )
    for row in rows:
        writer.writerow(
            [
                row["id"],
                row["created_at"],
                row["user_name"] or "",
                "成功" if row["matched"] else "失败",
                f"{row['confidence']:.4f}",
                f"{row['threshold']:.2f}",
                LIVENESS_TEXT.get(row["liveness"], "") if row["liveness"] is not None else "",
                row["age"] if row["age"] is not None else "",
                row["gender"] or "",
                row["faces_detected"] if row["faces_detected"] is not None else "",
                "模拟" if row["mode"] == "mock" else "真实",
            ]
        )
    content = "\ufeff" + buffer.getvalue()
    return Response(
        content=content.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="arcface_records.csv"'},
    )
