import pytest
from app import config


def test_settings_exist_and_default_to_gpu_with_cpu_fallback():
    assert hasattr(config, "Settings"), "缺少类型化 Settings"
    value = config.Settings()
    assert value.device == "auto"
    assert value.allow_cpu_fallback is True
    assert value.require_liveness is True
    assert value.engines == ("insightface",)
    assert value.default_engine == "insightface"


def test_settings_reject_default_engine_outside_enabled():
    assert hasattr(config, "Settings"), "缺少启用引擎校验"
    with pytest.raises(ValueError):
        config.Settings(engines=("insightface",), default_engine="arcsoft")
    with pytest.raises(ValueError):
        config.Settings(engines=())


@pytest.mark.parametrize("values", [
    {"threshold": 1.1}, {"insightface_threshold": -1.1},
    {"confirm_frames": 0}, {"device": "magic"},
    {"require_liveness": False}, {"brightness_min": 230, "brightness_max": 40},
])
def test_settings_reject_invalid_values(values):
    assert hasattr(config, "Settings"), "缺少配置验证"
    with pytest.raises(ValueError):
        config.Settings(**values)
