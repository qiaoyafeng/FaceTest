"""显式准备官方研究模型；服务业务请求不下载模型。"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import urllib.request
from urllib.error import HTTPError
import zipfile

LIVENESS_SHA256 = "87a9ac1dbb16a61eec212957e5095e62a8769c1e188af9b0198f253302c4afdb"
BASE_DIR = Path(__file__).resolve().parent.parent


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def validate_download(path, expected):
    if expected and digest(path) != expected.removeprefix("sha256:"):
        raise ValueError(f"SHA256 校验失败：{path.name}")


def download(url, path, expected=None):
    if path.exists():
        validate_download(path, expected)
        return
    part = path.with_suffix(path.suffix + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": "ArcFaceTest-model-preparation"})
    with urllib.request.urlopen(request, timeout=120) as response, part.open("wb") as target:
        total = 0
        while chunk := response.read(1024 * 1024):
            target.write(chunk)
            total += len(chunk)
            if total % (16 * 1024 * 1024) == 0:
                print(f"{path.name}: {total // (1024 * 1024)} MiB", flush=True)
    validate_download(part, expected)
    part.replace(path)


def archive_asset():
    request = urllib.request.Request("https://api.github.com/repos/deepinsight/insightface/releases/tags/v0.7", headers={"User-Agent": "ArcFaceTest"})
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            release = json.load(response)
        return next(item for item in release["assets"] if item["name"] == "buffalo_l.zip")
    except HTTPError as exc:
        if exc.code not in (403, 429):
            raise
        return {"browser_download_url": "https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_l.zip"}


def prepare(root, archive=None):
    root.mkdir(parents=True, exist_ok=True)
    if archive is None:
        asset = archive_asset()
        archive = root / "buffalo_l.zip"
        download(asset["browser_download_url"], archive, asset.get("digest"))
    model_dir = root / "models" / "buffalo_l"
    model_dir.mkdir(parents=True, exist_ok=True)
    # 只取识别流程必需的两个官方模型，不提取任意路径或其他归档成员。
    with zipfile.ZipFile(archive) as source:
        for name in ("det_10g.onnx", "w600k_r50.onnx"):
            member = next(item for item in source.infolist() if Path(item.filename).name == name)
            with source.open(member) as src, (model_dir / name).open("wb") as dst:
                shutil.copyfileobj(src, dst)
    addon = root / "addons" / "liveness.onnx"
    addon.parent.mkdir(parents=True, exist_ok=True)
    download("https://github.com/deepinsight/insightface-model-addons/releases/download/addons/liveness.onnx", addon, LIVENESS_SHA256)
    files = {path.relative_to(root).as_posix(): digest(path) for path in (model_dir / "det_10g.onnx", model_dir / "w600k_r50.onnx", addon)}
    manifest = dict(model="buffalo_l", insightface_version="2.1", source="deepinsight/insightface releases/v0.7", files=files)
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"模型准备完成：{root}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=BASE_DIR / "models" / "insightface")
    parser.add_argument("--archive", type=Path, help="离线 buffalo_l.zip 路径")
    args = parser.parse_args()
    prepare(args.root.resolve(), args.archive)
