import importlib.util
import pytest


def test_download_digest_is_verified(tmp_path):
    assert importlib.util.find_spec("tools.prepare_models"), "缺少可复现模型准备步骤"
    from tools.prepare_models import validate_download
    path = tmp_path / "download.onnx"
    path.write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="SHA256"):
        validate_download(path, "0" * 64)


def test_rate_limited_metadata_uses_same_official_release(monkeypatch):
    from tools import prepare_models
    from urllib.error import HTTPError
    assert hasattr(prepare_models, "archive_asset"), "下载不应强依赖 GitHub API 配额"
    def limited(*args, **kwargs):
        raise HTTPError("https://api.github.com", 403, "rate limit exceeded", {}, None)
    monkeypatch.setattr(prepare_models.urllib.request, "urlopen", limited)
    asset = prepare_models.archive_asset()
    assert asset["browser_download_url"] == "https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_l.zip"
