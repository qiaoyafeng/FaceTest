"""python -m app：按 .env 的 APP_HOST / APP_PORT 启动服务。

Dockerfile 的 CMD 与 run.bat 都使用该入口，保证本地与容器共用同一套监听配置。
"""

from __future__ import annotations

import uvicorn

from . import config

if __name__ == "__main__":
    # 实时比对会话保存在进程内存，必须单 worker
    uvicorn.run("app.main:app", host=config.HOST, port=config.PORT, workers=1)
