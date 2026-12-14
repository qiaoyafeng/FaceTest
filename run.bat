@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

where uv >nul 2>&1
if errorlevel 1 (
    echo [ERROR] uv not found. Install it first, see README section 4.1.
    echo         Recommended: powershell -c "irm https://astral.sh/uv/install.ps1 | iex"
    echo         Or:          python -m pip install uv
    pause
    exit /b 1
)

echo [1/2] 同步 InsightFace GPU/CPU 依赖...
uv sync --frozen --extra insightface-gpu --link-mode copy
if errorlevel 1 (
    echo.
    echo [ERROR] uv sync failed. Check network and uv.lock, then retry.
    pause
    exit /b 1
)

echo ============================================================
echo   InsightFace 人脸比对台
if not exist models\insightface\manifest.json echo [提示] 请先运行 uv run --extra insightface-gpu python tools\prepare_models.py
echo   Open: http://127.0.0.1:8000
echo   Press Ctrl+C to stop
echo ============================================================

start "" /min cmd /c "timeout /t 5 >nul & start http://127.0.0.1:8000"
uv run --frozen --no-sync --extra insightface-gpu uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1

pause