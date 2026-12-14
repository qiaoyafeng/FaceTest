"""接口冒烟测试（需先启动服务，建议在模拟模式下运行）。

用法：
    uv run python tools/api_smoke_test.py [--base-url http://127.0.0.1:8000]

流程：注册 → 列表 → 同图比对（期望成功）→ 异图比对（期望失败）→ 记录 →
      实时比对（成功落库、失败不落库）→ 检测。
模拟模式（ARCFACE_MOCK=1）下无需真实人脸；真实模式下请把脚本中的图片换成真实人脸照片。
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import random
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime

from PIL import Image, ImageDraw


def make_image(seed: int, size=(640, 480)) -> str:
    random.seed(seed)
    image = Image.new("RGB", size, (18, 24, 38))
    draw = ImageDraw.Draw(image)
    for _ in range(260):
        x = random.randint(0, size[0])
        y = random.randint(0, size[1])
        r = random.randint(2, 46)
        color = (
            random.randint(30, 255),
            random.randint(30, 255),
            random.randint(30, 255),
        )
        draw.ellipse([x - r, y - r, x + r, y + r], outline=color, width=random.randint(1, 4))
    draw.ellipse([200, 120, 440, 360], fill=(90, 110, 160))
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=90)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def call(method: str, url: str, payload: dict | None = None) -> tuple[int, dict | list]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(body)
        except json.JSONDecodeError:
            parsed = {"raw": body}
        return error.code, parsed


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    base = args.base_url.rstrip("/")

    failures: list[str] = []

    def check(condition: bool, label: str, detail: object = "") -> None:
        print(("  [PASS] " if condition else "  [FAIL] ") + label + (f"  {detail}" if detail else ""))
        if not condition:
            failures.append(label)

    status, health = call("GET", f"{base}/api/health")
    print("健康检查:", status, "mock=", health.get("mock"), "ready=", health.get("sdk", {}).get("ready"))
    check(status == 200 and health.get("sdk", {}).get("ready"), "服务与引擎就绪")

    name = f"冒烟测试{datetime.now():%H%M%S}"
    image_a = make_image(seed=7)
    image_b = make_image(seed=99)

    status, created = call(
        "POST",
        f"{base}/api/users",
        {
            "name": name,
            "employee_no": f"SMOKE-{int(time.time())}",
            "department": "测试部",
            "note": "api smoke",
            "image": image_a,
        },
    )
    print("注册:", status, created if status != 201 else {"id": created.get("id"), "name": created.get("name")})
    check(status == 201, "注册接口返回 201")
    user_id = created.get("id") if isinstance(created, dict) else None

    status, users = call("GET", f"{base}/api/users")
    check(status == 200 and any(item.get("id") == user_id for item in users.get("items", [])), "人员列表中包含新注册人员")

    status, detected = call("POST", f"{base}/api/detect", {"image": image_a})
    check(status == 200 and isinstance(detected.get("faces"), list), "人脸检测接口可用", detected.get("faces"))

    status, same = call("POST", f"{base}/api/compare", {"user_id": user_id, "image": image_a})
    check(status == 200 and bool(same.get("success")), "同一张图片比对成功", same.get("similarity"))

    status, other = call("POST", f"{base}/api/compare", {"user_id": user_id, "image": image_b})
    check(status == 200 and not bool(other.get("success")), "不同图片比对失败", other.get("similarity"))

    status, records = call("GET", f"{base}/api/records?limit=20")
    check(status == 200 and len(records.get("items", [])) >= 2, "比对记录已写入", records.get("total"))

    status, live_ok = call("POST", f"{base}/api/compare/live", {"user_id": user_id, "image": image_a})
    check(
        status == 200 and live_ok.get("status") == "success" and live_ok.get("record_id"),
        "实时比对成功并生成记录",
        live_ok.get("similarity"),
    )

    status, live_fail = call("POST", f"{base}/api/compare/live", {"user_id": user_id, "image": image_b})
    check(
        status == 200 and live_fail.get("status") == "low_similarity" and not live_fail.get("record_id"),
        "实时比对失败不生成记录",
        live_fail.get("similarity"),
    )

    status, records_after = call("GET", f"{base}/api/records?limit=20")
    check(
        records_after.get("total") == records.get("total") + 1,
        "实时比对只新增一条成功记录",
        f"{records.get('total')} -> {records_after.get('total')}",
    )

    status, error = call("POST", f"{base}/api/compare", {"user_id": 999999, "image": image_a})
    check(status == 404, "不存在的用户返回 404")

    print()
    if failures:
        print(f"失败 {len(failures)} 项：" + "、".join(failures))
        return 1
    print("全部通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
