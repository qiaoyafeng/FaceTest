import importlib.util
import json
import hashlib
import pytest


def base_module():
    assert importlib.util.find_spec("app.engines"), "缺少独立引擎层"
    from app.engines import base
    return base


def test_box_uses_decoded_image_coordinates():
    base = base_module()
    box = base.FaceBox(10, 20, 110, 140)
    assert box.area == 12000
    assert box.as_dict()["right"] == 110


def test_templates_cannot_cross_engine_or_model():
    base = base_module()
    template = base.Template("arcsoft", "v3", "hash", b"feature")
    with pytest.raises(base.FaceError, match="特征"):
        template.require("insightface", "buffalo_l", "other", "real")
    with pytest.raises(base.FaceError):
        template.require("arcsoft", "v4", "hash", "real")
    with pytest.raises(base.FaceError):
        template.require("arcsoft", "v3", "hash", "mock")


def test_model_manifest_rejects_changed_files(tmp_path):
    base_module()
    from app.engines.insightface import verify_models
    path = tmp_path / "models" / "buffalo_l"
    path.mkdir(parents=True)
    (path / "fake.onnx").write_bytes(b"changed")
    (tmp_path / "manifest.json").write_text(json.dumps({
        "files": {"models/buffalo_l/fake.onnx": hashlib.sha256(b"original").hexdigest()}
    }))
    with pytest.raises(Exception, match="校验"):
        verify_models(tmp_path)


def test_environment_error_is_not_any_model_or_input_error():
    base_module()
    from app.engines.insightface import environment_error
    assert environment_error(RuntimeError("CUDA failure 100: no CUDA-capable device"))
    assert environment_error(RuntimeError("LoadLibrary failed for cudnn64.dll"))
    assert not environment_error(ValueError("invalid landmarks"))
    assert not environment_error(FileNotFoundError("model.onnx"))


def test_registry_builds_only_enabled_engines(monkeypatch):
    base_module()
    from app import config
    from app.engines.registry import Registry

    monkeypatch.setattr(config, "settings", config.Settings(engines=("insightface",)))
    assert list(Registry().engines) == ["insightface"]

    monkeypatch.setattr(config, "settings", config.Settings(engines=("arcsoft", "insightface")))
    assert list(Registry().engines) == ["arcsoft", "insightface"]
