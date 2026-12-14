"""测试在导入应用前隔离数据目录，绝不使用现有人员数据。"""
import atexit
import os
import shutil
import tempfile
from pathlib import Path

TEMP_DIR = Path(__file__).resolve().parents[1] / ".tmp"
TEMP_DIR.mkdir(exist_ok=True)
TEST_ROOT = Path(tempfile.mkdtemp(prefix="arcface-tests-", dir=TEMP_DIR))
# 会话结束后删除本次临时数据，避免 .tmp 持续累积
atexit.register(shutil.rmtree, TEST_ROOT, ignore_errors=True)
os.environ["ARCFACE_DATA_DIR"] = str(TEST_ROOT)
os.environ["ARCFACE_DB"] = str(TEST_ROOT / "test.db")
os.environ["ARCFACE_MOCK"] = "1"
os.environ["ARCFACE_REQUIRE_LIVENESS"] = "1"
