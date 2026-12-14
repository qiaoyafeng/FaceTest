"""SDK 自检工具：检查动态库、激活状态，并对图片做人脸检测 / 特征提取 / 比对。

用法：
    uv run python tools/check_sdk.py <图片A> [图片B]

示例：
    uv run python tools/check_sdk.py data/smoke/a.jpg data/smoke/b.jpg

不传图片时只检查 SDK 加载与激活状态。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from app import config  # noqa: E402
from app.arcface import ArcFaceError, engine  # noqa: E402


def _read(path: str) -> bytes:
    file = Path(path)
    if not file.is_file():
        raise SystemExit(f"图片不存在：{file}")
    return file.read_bytes()


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description="ArcFace SDK 自检")
    parser.add_argument("image_a", nargs="?", help="用于注册/检测的图片")
    parser.add_argument("image_b", nargs="?", help="用于比对的第二张图片")
    args = parser.parse_args()

    config.ensure_dirs()
    engine.start()

    status = engine.status()
    print("=" * 64)
    print(f"动态库加载   : {'是' if status['loaded'] else '否'}")
    print(f"SDK 版本     : {status['version'] or '-'} ({status['build_date'] or '-'})")
    print(f"激活状态     : {'已激活' if status['activated'] else '未激活'}")
    print(f"引擎就绪     : {'是' if status['ready'] else '否'}")
    print(f"有效期       : {status['expires_from'] or '-'} ~ {status['expires_to'] or '-'}")
    print(f"阈值 / 模型  : {status['threshold']} / {status['compare_model_name']}")
    print(f"提示         : {status['message']}")
    print("=" * 64)

    if status["mock"]:
        print("当前为模拟模式（ARCFACE_MOCK=1），不会调用真实算法。")
    if not status["ready"]:
        print("引擎未就绪，请先按 README 配置 APPID / SDKKEY 并联网激活。")
        return 1

    if not args.image_a:
        print("未提供图片，仅完成引擎自检。")
        return 0

    data_a = _read(args.image_a)
    try:
        boxes, width, height = engine.detect(data_a)
        print(f"图片 A 检测到 {len(boxes)} 张人脸（{width}x{height}）")
        for index, box in enumerate(boxes, 1):
            print(f"  #{index} rect=({box.left},{box.top},{box.right},{box.bottom}) orient={box.orient}")

        enrolled = engine.enroll(data_a)
        print(f"特征提取成功：{len(enrolled.feature)} 字节")
    except ArcFaceError as exc:
        print(f"图片 A 处理失败：{exc}")
        return 2

    if args.image_b:
        data_b = _read(args.image_b)
        try:
            result = engine.verify(data_b, enrolled.feature, check_liveness=True)
        except ArcFaceError as exc:
            print(f"图片 B 处理失败：{exc}")
            return 3
        verdict = "通过" if result.similarity >= config.THRESHOLD else "未通过"
        print(
            f"比对相似度：{result.similarity:.4f}（阈值 {config.THRESHOLD:.2f}，{verdict}）"
        )
        print(f"活体结果：{result.liveness}，年龄：{result.age}，性别：{result.gender}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
