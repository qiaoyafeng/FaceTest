# 人脸比对台 — InsightFace 单引擎服务镜像
# 依赖与版本由 uv.lock 锁定；模型与数据通过 volume 挂载，不打包进镜像。
FROM python:3.14-slim

# 通过阿里云 PyPI 源安装 uv/uvx（不从 ghcr.io 拉取，中国大陆构建更快）
RUN pip install --no-cache-dir -i https://mirrors.aliyun.com/pypi/simple/ uv

# cv2 / onnxruntime 运行时依赖（libGL、glib 与 OpenMP）
# apt 源换阿里云 Debian 镜像（同时兼容 sources.list 与 deb822 的 .sources）
RUN for f in /etc/apt/sources.list /etc/apt/sources.list.d/*.sources; do \
        if [ -f "$f" ]; then sed -i 's|deb.debian.org|mirrors.aliyun.com|g' "$f"; fi; \
    done \
    && apt-get update && apt-get install -y --no-install-recommends \
    libgl1 libglib2.0-0 libgomp1 \
    && rm -rf /var/lib/apt/lists/*

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_DEFAULT_INDEX=https://mirrors.aliyun.com/pypi/simple/ \
    PYTHONUNBUFFERED=1

WORKDIR /app

# 依赖层：pyproject/uv.lock 不变时复用缓存；容器不装 dev 组
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev --extra insightface-gpu

COPY app ./app
COPY tools ./tools

ENV ARCFACE_DATA_DIR=/app/data \
    INSIGHTFACE_MODEL_ROOT=/app/models/insightface \
    APP_HOST=0.0.0.0 \
    APP_PORT=8000

EXPOSE 8000

# 健康检查端口跟随 APP_PORT（compose 会注入，容器内外一致）
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD python -c "import os,urllib.request,sys; port=os.environ.get('APP_PORT','8000'); sys.exit(0 if urllib.request.urlopen(f'http://127.0.0.1:{port}/api/health', timeout=5).status == 200 else 1)"

# 实时比对会话保存在进程内存，必须单 worker；监听地址/端口由 APP_HOST、APP_PORT 决定
CMD ["uv", "run", "--frozen", "--no-sync", "--extra", "insightface-gpu", "python", "-m", "app"]
