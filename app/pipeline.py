"""可测试的统一注册与判定流程，最终成功只由后端计算。"""
from time import perf_counter
import numpy as np
from PIL import Image
from .config import settings
from .images import decode_image
from .engines.base import FaceError


def _num(value) -> str:
    """提示语里的数字：整数值不带 .0（如 200.0 → 200）。"""
    return f"{float(value):g}"


class Pipeline:
    def __init__(self, registry, policy=settings):
        self.registry, self.policy = registry, policy

    def quality_failures(self, metrics):
        """列出未达标的质量项（含实测值与要求阈值），供接口提示与日志使用。"""
        failures = []
        if metrics["face_size"] < self.policy.min_face_size:
            failures.append(f"人脸尺寸 {metrics['face_size']}px 不达标（要求 ≥ {self.policy.min_face_size}px）")
        if metrics["blur"] < self.policy.blur_min:
            failures.append(f"清晰度 {_num(metrics['blur'])} 不达标（要求 ≥ {_num(self.policy.blur_min)}）")
        brightness_range = f"{_num(self.policy.brightness_min)}~{_num(self.policy.brightness_max)}"
        if metrics["brightness"] < self.policy.brightness_min:
            failures.append(f"画面过暗：亮度 {_num(metrics['brightness'])} 不达标（要求 {brightness_range}）")
        if metrics["brightness"] > self.policy.brightness_max:
            failures.append(f"画面过曝：亮度 {_num(metrics['brightness'])} 不达标（要求 {brightness_range}）")
        return failures

    def quality(self, bgr, box):
        if box.left < 0 or box.top < 0 or box.right > bgr.shape[1] or box.bottom > bgr.shape[0] or box.area <= 0:
            raise FaceError(
                f"人脸框超出图像范围（框 {box.left},{box.top},{box.right},{box.bottom}，图像 {bgr.shape[1]}×{bgr.shape[0]}）",
                "low_quality",
            )
        crop = bgr[box.top:box.bottom, box.left:box.right, ::-1]
        gray = np.asarray(Image.fromarray(np.ascontiguousarray(crop)).convert("L").resize((112, 112)), dtype=np.float32)
        laplacian = gray[1:-1, :-2] + gray[1:-1, 2:] + gray[:-2, 1:-1] + gray[2:, 1:-1] - 4 * gray[1:-1, 1:-1]
        metrics = {"face_size": min(box.width, box.height), "blur": round(float(laplacian.var()), 3), "brightness": round(float(gray.mean()), 3)}
        failures = self.quality_failures(metrics)
        return metrics, (not failures or not self.policy.quality_enabled), failures

    def _inspect(self, engine, data):
        bgr, _, _ = decode_image(data)
        boxes, width, height = engine.detect(data)
        if not boxes:
            raise FaceError("未检测到人脸，请正对摄像头", "no_face")
        if len(boxes) != 1:
            raise FaceError(f"画面中只能有一张人脸（检测到 {len(boxes)} 张）", "multi_face")
        metrics, ok, failures = self.quality(bgr, boxes[0])
        return boxes[0], width, height, metrics, ok, failures

    def enroll(self, name, data):
        engine = self.registry.get(name)
        _, _, _, _, ok, failures = self._inspect(engine, data)
        if not ok:
            raise FaceError(f"人脸质量不达标：{'；'.join(failures)}", "low_quality")
        return engine.enroll(data)

    def enroll_all(self, data):
        results, states = {}, {}
        for name in self.registry.engines:
            try:
                results[name] = self.enroll(name, data)
                states[name] = {"ready": True, "message": "特征已保存", "mode": results[name].template.mode}
            except Exception as exc:
                states[name] = {"ready": False, "code": getattr(exc, "code", "engine_error"), "message": str(exc)}
        return results, states

    def verify(self, name, data, template):
        started = perf_counter()
        threshold = self.policy.score_threshold(name)
        status = self.registry.status().get(name, {})
        stages = {key: "pending" for key in ("image", "detect", "quality", "liveness", "feature", "score", "decision")}
        output = dict(engine=name, model_id=status.get("model_id"), model_fingerprint=status.get("model_fingerprint"),
                      mode=status.get("mode", "real"), success=False, matched=False,
                      similarity=0.0, threshold=threshold, liveness=None, liveness_text="未检测",
                      liveness_score=None, liveness_status="unknown", faces=0, box=None, width=None, height=None,
                      age=None, gender=None, stages=stages, metrics={}, quality_failures=[], config_fingerprint=self.policy.fingerprint,
                      quality_thresholds=dict(enabled=self.policy.quality_enabled, min_face_size=self.policy.min_face_size,
                                              blur_min=self.policy.blur_min, brightness_min=self.policy.brightness_min,
                                              brightness_max=self.policy.brightness_max),
                      liveness_threshold=self.policy.insightface_liveness_threshold if name == "insightface" else self.policy.arcsoft_liveness_threshold,
                      devices=status.get("tasks", {}), fallback_reasons=status.get("fallback_reasons", {}))
        def finish(code, message, success=False):
            stages["decision"] = "passed" if success else "rejected"
            output.update(status=code, reason=code, message=message, success=success, elapsed_ms=round((perf_counter() - started) * 1000, 2))
            return output
        try:
            engine = self.registry.get(name)
            if template is None:
                raise FaceError("此人员缺少当前引擎特征，请补录", "feature_missing")
            template.require(name, status["model_id"], status["model_fingerprint"], status.get("mode", "real"))
            box, width, height, metrics, ok, failures = self._inspect(engine, data)
            output.update(box=box.as_dict(), width=width, height=height, faces=1, metrics=metrics, quality_failures=failures)
            stages.update(image="passed", detect="passed", quality="passed" if ok else "rejected")
            if not ok:
                return finish("low_quality", f"人脸质量不达标：{'；'.join(failures)}")
            if status.get("liveness_supported") is False:
                stages["liveness"] = "rejected"
                raise FaceError("当前引擎缺少活体能力", "liveness_unsupported", 503)
            result = engine.verify(data, template, check_liveness=True)
            actual = engine.status()
            output.update(devices=actual.get("tasks", {}), fallback_reasons=actual.get("fallback_reasons", {}))
            if result.faces != 1:
                raise FaceError("画面中只能有一张人脸", "multi_face")
            if not np.isfinite(result.similarity):
                raise FaceError("比对分数异常", "bad_score")
            matched = result.similarity >= threshold
            live_score = result.liveness_score
            valid_live_score = live_score is not None and np.isfinite(live_score) and 0 <= live_score <= 1
            live = result.liveness == 1 and result.liveness_status == "ok"
            if name == "insightface":
                live = live and valid_live_score and live_score >= self.policy.insightface_liveness_threshold
            output.update(similarity=round(float(result.similarity), 4), matched=matched,
                          liveness=result.liveness, liveness_score=float(live_score) if valid_live_score else None, liveness_status=result.liveness_status,
                          liveness_text="真人" if live else "活体未通过或不确定", age=result.age, gender=result.gender)
            stages.update(liveness="passed" if live else "rejected", feature="passed", score="passed" if matched else "rejected")
            if not live:
                detail = f"活体检测未通过：{output['liveness_text']}"
                if name == "insightface":
                    score_text = f"{live_score:.4f}" if valid_live_score else "无效"
                    detail += f"，活体分数 {score_text}（要求 ≥ {self.policy.insightface_liveness_threshold}）"
                elif result.liveness is None:
                    detail += "，未返回活体结果"
                else:
                    detail += f"，活体返回码 {result.liveness}"
                return finish("liveness_failed", detail + "；请使用真人实时拍摄")
            if not matched:
                return finish("low_similarity", f"相似度 {output['similarity']} 低于阈值 {threshold}，请调整角度或光线")
            return finish("success", "比对成功", True)
        except FaceError as exc:
            if exc.code in ("no_face", "multi_face"):
                stages["detect"] = "rejected"
                output["faces"] = 0 if exc.code == "no_face" else 2
            return finish(exc.code, exc.message)
        except Exception as exc:
            return finish("engine_error", f"引擎计算失败：{exc}")
