# 人脸比对台 — InsightFace 单引擎服务镜像
# 依赖与版本由 uv.lock 锁定；模型与数据通过 volume 挂载，不打包进镜像。
FROM python:3.14-slim

# 通过阿里云 PyPI 源安装 uv/uvx（不从 ghcr.io 拉取，中国大陆构建更快）
RUN pip install --no-cache-dir -i https://mirrors.aliyun.com/pypi/simple/ uv

# cv2 / onnxruntime 运行时依赖（libGL、glib 与 OpenMP）
RUN apt-get update && apt-get install -y --no-install-recommends \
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
    ARCFACE_HOST=0.0.0.0

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=5).status == 200 else 1)"

# 实时比对会话保存在进程内存，必须单 worker
CMD ["uv", "run", "--frozen", "--no-sync", "--extra", "insightface-gpu", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
