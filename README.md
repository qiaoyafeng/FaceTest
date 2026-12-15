# 人脸比对台

基于 **InsightFace 2.1**、FastAPI 与原生前端的 **1:1 人脸比对研究系统**；可选启用 **虹软 ArcFace 3.0（仅 Windows x64）**，默认关闭。

浏览器完成「一次注册 → 选择引擎与人员 → 摄像头比对 → 展示后端决策及记录」。默认只启用 InsightFace：独立执行检测、识别与官方 RGB 活体，优先 GPU，环境不支持时自动使用 CPU。设置 `FACE_ENGINES=arcsoft,insightface` 可在 Windows 上恢复双引擎，切换不安装依赖、不重载模型、不重启；Linux 部署保持默认单引擎即可。

---

## 1. 功能

| 模块 | 能力 |
| --- | --- |
| 人脸注册 | 一张照片提取所有已启用引擎的特征；至少一个成功才创建人员；失败引擎可对同一人员补录；静态注册不代表活体通过 |
| 人脸比对 | 选择比对对象后点击“开始比对”，持续抓拍、检测并逐帧比对；实时提示「未检测到人脸 / 多张人脸 / 相似度不足」；匹配成功自动停止并展示成功结果与抓拍图 |
| 比对记录 | 实时比对成功时自动生成一条记录（相似度、活体、抓拍图）；支持全部/仅成功筛选、快照灯箱、CSV 导出、统计 |
| 实时检测 | 预览画面叠加人脸框；比对过程中逐帧返回人脸位置、相似度与状态提示 |
| 引擎状态 | 已启用引擎的独立可用性、模型、活体能力、检测/识别/活体实际设备与回退原因 |
| 主题切换 | 默认**明亮蓝 + 扁平化**主题；右上角一键切换深色主题，选择自动记忆（localStorage） |
| 模拟模式 | 无激活凭据时可预览完整界面流程（记录带「模拟」标记，不参与真实业务） |

---

## 2. 目录结构

```text
FaceTest/                    # 推荐仓库/服务器部署目录名：face-check（如 /opt/face-check）
├─ app/
│  ├─ config.py            # 配置（.env / 环境变量）
│  ├─ arcface.py           # 虹软 SDK ctypes 封装（可选，仅 Windows 启用 ArcFace 时加载）
│  ├─ engines/             # 已启用引擎的适配器与注册表（默认仅 InsightFace）
│  ├─ images.py            # 共享解码与坐标基准
│  ├─ pipeline.py          # 质量、活体、阈值与最终决策
│  ├─ sessions.py          # 单 worker 实时去重与确认
│  ├─ db.py                # SQLite 双特征、迁移与幂等记录
│  ├─ main.py              # FastAPI 接口与静态资源
│  └─ static/              # 前端（index.html / styles.css / app.js）
├─ native/                 # 可选：虹软 SDK 动态库 + VC++ 2013 运行库（仅 Windows 用）
├─ tools/
│  ├─ prepare_models.py    # 显式准备、核验官方模型并写 manifest
│  ├─ check_insightface.py # 人工输入的真实 GPU/CPU 与预处理自检
│  ├─ check_sdk.py         # SDK 自检：激活状态、检测、特征提取、两图比对
│  ├─ api_smoke_test.py    # 接口冒烟测试（注册 → 比对 → 记录，建议模拟模式）
│  ├─ ui_smoke_test.mjs    # 浏览器端到端测试（实时比对流程，无头 Chrome + 假摄像头）
│  └─ carve_vcredist.py    # 从微软 vcredist 提取 VC++ 2013 运行库（记录来源）
├─ tests/                  # fake 引擎、临时 SQLite 与前端回归测试
├─ models/insightface/      # 本地 ONNX 与 manifest（不提交）
├─ data/                   # 运行期生成：arcface.db、faces/、snapshots/
├─ .env                    # APPID / SDKKEY 与参数（需要填写）
├─ pyproject.toml          # 依赖声明（PEP 621）
├─ uv.lock                 # uv 锁定的依赖版本
├─ .python-version         # 指定 Python 3.14
├─ run.bat                 # 一键启动（uv sync + uv run，Windows）
├─ Dockerfile              # 服务镜像（InsightFace + uv，单 worker）
├─ compose.yaml            # Docker Compose（CPU 可直接运行，名字/端口/路径读 .env）
├─ compose.gpu.yaml        # GPU 覆写（NVIDIA 设备与 INSIGHTFACE_DEVICE=cuda）
├─ .dockerignore           # 构建上下文排除项
├─ .venv/                  # uv 管理的虚拟环境（自动生成，勿提交）
└─ README.md
```

> `tools/` 中除 `check_sdk.py` 外的脚本是开发/排障辅助工具，可按需保留或删除。

---

## 3. 环境要求

- Windows 10 / 11 x64 或 Linux x86_64（glibc 2.28+）
- **64 位** Python 3.11+（本项目保持 `.python-version` 的 3.14，已验证 3.14.6 / NumPy 2）
- [uv](https://docs.astral.sh/uv/)（Python 版本与依赖管理）
- Chrome / Edge 等支持 `getUserMedia` 的浏览器
- 摄像头
- NVIDIA 驱动兼容 CUDA 13（`onnxruntime-gpu==1.32.0` 所需；无 GPU 时自动回退 CPU）
- 可选（Docker 部署）：Docker 24+、Docker Compose v2；GPU 需 NVIDIA Container Toolkit
- 可选：虹软 ArcFace 3.0 Windows x64 SDK 的 **APPID / SDKKEY**（仅启用 ArcFace 时需要）

> 摄像头 API 要求安全上下文：请通过 `http://127.0.0.1:8000` 或 `http://localhost:8000` 访问；直接用局域网 IP 的 http 地址无法打开摄像头。

---

## 4. 安装与启动

### 4.1 安装 uv 与依赖

如果还没有 uv：

```bat
powershell -c "irm https://astral.sh/uv/install.ps1 | iex"
```

或 `python -m pip install uv`。安装后重开终端，确认 `uv --version` 可用。

在项目根目录执行：

```bat
uv sync --frozen --extra insightface-gpu --link-mode copy
```

此 extra 固定 `insightface==2.1`、`onnxruntime-gpu[cuda,cudnn]==1.32.0`，Windows / Linux 共用同一套配置；`[tool.uv] exclude-dependencies` 排除 InsightFace 元数据中的 CPU `onnxruntime`，避免与 GPU distribution 冲突。首次安装 CUDA/cuDNN 包较大；不要另装 `onnxruntime`。

常用命令：

```bat
uv add requests          # 新增依赖（自动更新 pyproject.toml 与 uv.lock）
uv remove requests       # 移除依赖
uv lock --upgrade        # 升级依赖版本
uv sync --extra insightface-gpu   # 同步时保留 GPU extra
uv run --extra insightface-gpu python -V
```

### 4.2 启用引擎（FACE_ENGINES / FACE_DEFAULT_ENGINE）

编辑项目根目录 `.env`（可从 `.env.example` 复制）：

```ini
FACE_ENGINES=insightface
FACE_DEFAULT_ENGINE=insightface
```

`FACE_ENGINES` 逗号分隔，默认仅 `insightface`；`FACE_DEFAULT_ENGINE` 必须包含在其中，否则启动报配置错误。服务只构建启用列表内的引擎，未启用的模块不会被导入。

可选（仅 Windows x64）：需要双引擎时设为 `FACE_ENGINES=arcsoft,insightface`，并填写虹软激活凭据：

```ini
APPID=你的APPID
SDKKEY=你的SDKKEY
```

其他可调参数见第 8 节。

### 4.3 一次性准备模型与 GPU 环境

```bat
uv run --frozen --extra insightface-gpu python tools/prepare_models.py
```

Windows 与 Linux 均可使用上述正斜杠路径（Windows 也可写成 `tools\prepare_models.py`）。

程序从官方 `deepinsight/insightface` v0.7 release 获取 `buffalo_l.zip`，仅提取 `det_10g.onnx` 与 `w600k_r50.onnx`；从官方 `insightface-model-addons` 的 `addons` release 获取 `liveness.onnx`，核对 SHA256 `87a9ac1dbb16a61eec212957e5095e62a8769c1e188af9b0198f253302c4afdb`。`manifest.json` 记录来源、版本和每个文件校验值，启动再次校验；离线 ZIP 可用 `--archive 路径`，自定义目录可用 `--root 路径` 并配置 `INSIGHTFACE_MODEL_ROOT`。业务请求绝不下载模型，模型缺失时该引擎明确不可用。

锁定 Runtime 的 CUDA/cuDNN DLL 由 extra 的 NVIDIA 包提供，调用 `preload_dlls(directory="")`；目标机器还需要兼容的 NVIDIA 驱动与 Microsoft Visual C++ 2015–2022 x64 Runtime。此锁文件在本机使用 CUDA 13.5 / cuDNN 9.29 / RTX 3060 / 驱动 610.88，检测、识别、活体分别实际预热通过。不同机器应以 health 与真实推理为准，不以显卡存在或 available providers 代替验证。

`INSIGHTFACE_DEVICE=auto` 默认尝试 GPU；无 GPU、CUDA 会话初始化失败或环境类推理错误时允许自动 CPU 回退并仅重试一次，失败会话后续不重复尝试 CUDA。模型缺失、输入错误、活体缺失不触发设备回退；回退不改变模型、阈值或活体要求。检测固定使用同一个受控动态会话，关闭 SCRFD 派生会话，确保 health 与回退控制对应实际执行会话。默认部署不加载虹软 SDK；启用 ArcFace 时其仍使用原 CPU SDK。

### 4.4 启动

旧 `.env` 若包含 `ARCFACE_REQUIRE_LIVENESS=false`，请先改为 `true`，否则启动会明确报配置冲突；程序不修改已有凭据。

Windows：双击 `run.bat`（默认同步 GPU extra、单 worker）。Linux 使用同一入口：

```bash
uv run --frozen --extra insightface-gpu python -m app
```

监听地址与端口读取 `.env` 的 `APP_HOST` / `APP_PORT`（默认 `0.0.0.0:8000`，Docker 部署容器内外一致）。

`onnxruntime-gpu` 若提示找不到 CUDA/cuDNN 库，按其报错提示设置 `LD_LIBRARY_PATH`（或安装系统 CUDA 运行时），并确认 NVIDIA 驱动版本兼容。

浏览器打开 <http://127.0.0.1:8000>。

> 可选（仅启用 ArcFace 时）：首次激活需要联网。激活成功后，虹软 SDK 会在**启动时的工作目录**（即项目根目录）生成 `asf_install.dat`、`fr_sdk_*.dat` 等激活文件，请勿删除；之后离线也能使用到有效期结束（以控制台显示为准）。若删除激活文件或更换设备，需要重新联网激活。

### 4.5 Docker Compose 部署（推荐服务器）

镜像内只打包 `app/` 与 `tools/`，模型与数据通过 volume 挂载；容器固定单 worker（实时比对会话保存在进程内存）。

**1）准备 `.env`**

```bash
cp .env.example .env
```

容器名、镜像名、Compose 项目名、端口与挂载路径全部由 `.env` 控制，常用项：

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `COMPOSE_PROJECT_NAME` | `face-check` | Compose 项目名（容器/网络前缀） |
| `APP_CONTAINER_NAME` | `face-check` | 容器名 |
| `APP_IMAGE` | `face-check:latest` | 镜像名 |
| `APP_HOST` / `APP_PORT` | `0.0.0.0` / `8000` | 服务监听地址与端口，容器内外一致 |
| `APP_ROOT_PATH` | 空 | 反向代理子路径前缀（如 `/ipt/face-check`，不带末尾斜杠），留空为域名根部署 |
| `APP_DATA_DIR` / `APP_MODELS_DIR` | `./data` / `./models` | 宿主机数据与模型目录，挂载到 `/app/data`、`/app/models` |

**2）准备模型**（二选一）

- 宿主机已执行过第 4.3 节，`./models/insightface/` 存在 manifest 与 ONNX 文件，直接挂载即可；
- 或使用一次性容器下载并校验：

```bash
# GPU 部署时叠加 -f compose.gpu.yaml
docker compose run --rm app python tools/prepare_models.py
```

**3）启动**

```bash
# GPU（推荐）：需宿主安装 NVIDIA 驱动与 nvidia-container-toolkit
docker compose -f compose.yaml -f compose.gpu.yaml up -d --build

# CPU：无 GPU 时自动回退
docker compose up -d --build
```

**4）验证与运维**

```bash
docker compose ps                      # 容器状态与 healthcheck
docker compose logs -f                # 查看日志
curl http://127.0.0.1:8000/api/health # 应返回 engines 仅含 insightface
docker compose down                   # 停止
docker compose up -d --build          # 更新代码/依赖后重建
```

> 浏览器需通过 `http://127.0.0.1:8000`（或 HTTPS 反向代理）访问才能使用摄像头。
> 容器以 root 运行，`./data` 与 `./models` 中的文件属主为 root；如需非 root 可自行在 `compose.yaml` 增加 `user: "UID:GID"` 并确保目录可写。
> GPU 容器内 CUDA/cuDNN 库由 `onnxruntime-gpu[cuda,cudnn]` 的 nvidia-* 轮子提供，宿主只需驱动与 toolkit，无需安装 CUDA。

**5）子路径反向代理部署（如 `/ipt/face-check/`）**

服务通过 `APP_ROOT_PATH` 支持挂在域名的任意子路径下，nginx 只需按现有方式做前缀转发（`proxy_pass` 末尾带 `/` 剥离前缀或不带 `/` 保留前缀均可），不需要为静态资源单独加规则：

```bash
# .env 增加（不带末尾斜杠；部署在域名根时留空）
APP_ROOT_PATH=/ipt/face-check
```

页面由服务端注入前缀：`<link>`/`<script>`、接口请求、抓拍图与 CSV 导出链接都会带上该前缀；服务端同时按 `root_path` 剥离路由前缀并让 `/docs` 等生成带前缀的 URL，因此代理是否已剥离前缀都能正常匹配（含 `/static`、`/media` 挂载）。

```nginx
# 可选：需路径访问时补斜杠
location = /ipt/face-check { return 301 /ipt/face-check/; }

location /ipt/face-check/ {
    proxy_pass http://127.0.0.1:8000/;   # 末尾的 / 剥掉前缀，路径转发到后端根
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "Upgrade";
}
```

注意：`location` 前缀需与对外完整路径一致（HTML 能打开就说明已一致）；修改 `.env` 后重启容器（更新代码时用 `docker compose up -d --build`）。

---

## 5. SDK 与 VC++ 运行库说明（可选，仅 Windows）

虹软 `libarcsoft_face_engine.dll` 依赖 **Visual C++ 2013 运行库**（`MSVCP120.dll`、`MSVCR120.dll`），官方 Demo 说明也要求安装 `vcredist_x64_vs2013.exe`。本机未安装该运行库，因此从微软官方 vcredist 2013 x64 安装包中提取了这两个 DLL，放入 `native/` 与引擎同目录，Python 启动时通过 `os.add_dll_directory` 加载：

```text
native/
├─ libarcsoft_face.dll          （ArcSoft SDK lib/X64）
├─ libarcsoft_face_engine.dll   （ArcSoft SDK lib/X64）
├─ msvcp120.dll                 （VC++ 2013 x64 运行库）
└─ msvcr120.dll                 （VC++ 2013 x64 运行库）
```

如果目标机器已经全局安装 VC++ 2013 x64 运行库，可以删除 `native/msvcp120.dll`、`native/msvcr120.dll`。若移动项目目录，保持 `native/` 与 `app/` 同级即可。

---

## 6. 实现要点

### 6.1 调用链

```text
点击“开始比对”
        │  每 ~550ms 抓拍一帧（640px JPEG dataURL）
        ▼
POST /api/compare/live { user_id, engine, image, session_id, frame_seq }
        │
        ▼
FastAPI ── base64 解码 ── Pillow 解码为 RGB ── 转 BGR24（宽度 4 字节对齐）
        │
        ▼
Pipeline → 指定引擎（ArcFace ctypes / InsightFace ONNX）
        ├─ 独立检测 → 恰好单脸
        ├─ 质量：尺寸、固定裁剪清晰度、平均亮度
        ├─ 强制独立 RGB 活体 → 特征提取
        └─ 当前引擎阈值 → 后端最终决策 → 会话连续确认
        │
        ├─ 未检测到人脸 / 多张人脸 / 相似度不足 → 返回状态，前端继续抓拍并提示
        └─ 质量通过且活体通过且分数达标且帧数确认 → 幂等记录 → 前端停止
```

- 前端串行发帧；后端会话绑定人员、引擎、模型、模式、配置版本。默认连续 1 帧，可设 3；失败清零，重复序号或图像不累计，确认后返回原 record_id。闲置 TTL 默认 30 秒、上限 512 会话，当前仅支持单 worker。多帧不构成可信采集证明或安全防重放。
- 连续比对时暂停预览用的人脸检测轮询，直接复用每帧比对返回的人脸框绘制跟踪框。
- 用户可以随时点击“停止比对”；切换页签、切换比对人员、关闭摄像头也会自动停止。
- 已启用的引擎各自独立：InsightFace 走 ONNX 会话；启用 ArcFace 时以 `ASF_DETECT_MODE_IMAGE` 初始化，`combinedMask = 人脸检测 | 人脸特征 | 年龄 | 性别 | 3D 角度 | RGB 活体`。
- 虹软 SDK 不是线程安全的，所有调用在 `FaceEngine` 内部通过一把可重入锁串行化；FastAPI 的同步路由跑在线程池中，天然并发安全。
- 注册、补录、单次与实时比对均要求恰好一张人脸；单次多脸拒绝是相对旧版的兼容性变化。页面切换引擎递增请求代次，忽略旧响应，停止旧会话；引擎不可用不偷偷切回其他引擎。
- InsightFace 特征为 512 维 float32 L2 归一化向量，余弦范围 [-1, 1]，不是概率；虹软 BLOB 不透明（可选）。两套特征禁止互用，两种分数不平均、不直接比较大小。
- `matched` 仅表示身份分数达标；`success` 还要求质量、活体及实时连续确认通过。活体失败、未知、能力缺失和推理错误均拒绝放行。

### 6.2 数据库

`data/arcface.db`（SQLite，WAL）：

```sql
users(id, name, employee_no UNIQUE, department, note,
      feature BLOB, feature_size, sdk_version, photo, created_at)

face_features(user_id, engine, mode, model_id, model_fingerprint,
              dtype, dim, feature BLOB, created_at)
records(id, user_id, user_name, matched, success, confidence, threshold,
        liveness, age, gender, faces_detected, snapshot, client_ip, mode,
        engine, model_id, model_fingerprint, reason, config_fingerprint,
        stages, metrics, elapsed_ms, session_id UNIQUE, created_at)
```

- 工号非空时唯一；所有已启用引擎的特征在同一人员事务内保存。补录按钮按人员缺失的已启用引擎生成并固定请求目标，不受左侧检测引擎选择影响；特征齐全时可重录所选引擎。补录失败保留原特征。
- 启动迁移 v2 前使用 SQLite backup 生成 `.pre-v2.bak`，事务保留人员/记录数、索引与外键，重复启动不重复迁移；旧列改 nullable，不为 InsightFace-only 人员填写伪虹软特征。
- 历史 `arcsoft` 特征与记录不迁移、不删除；页面把未启用引擎的记录显示为「历史引擎」，CSV 仍保留真实 `engine` 值。旧模板保留 SDK 身份，未知或与当前模型不兼容时明确要求补录，不转换 BLOB。
- 历史 records.success 为 NULL（未知），不从 matched 反推活体成功；统计与仅成功筛选排除历史未知及模拟成功。
- 删除人员后，其历史记录保留（`user_id` 置空，姓名快照仍保留）。
- `mode` 为 `real` / `mock`，模拟模式产生的记录会标记「模拟」。

### 6.3 界面主题

- 默认「明亮蓝 + 扁平化」主题，右上角按钮可切换深色主题。
- 主题通过 `<html data-theme="light|dark">` 控制，颜色全部集中在 `app/static/styles.css` 顶部的 CSS 变量（`:root` 与 `[data-theme="dark"]`），改品牌色只需调整 `--accent` 等变量。
- 选择写入 `localStorage["arcface-theme"]`，刷新后保持；首次访问固定为明亮主题。
- `<head>` 内联脚本在页面渲染前应用主题，避免深色用户刷新时白屏闪烁。
- 扁平化设计：无渐变、无毛玻璃、弱阴影，以纯色块 + 1px 边框区分层级。

---

## 7. 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/health` | 已启用引擎状态、默认引擎、阈值与统计 |
| GET | `/api/users?search=` | 人员列表 |
| POST | `/api/users` | 一次注册尝试所有已启用引擎，返回 engines 就绪/失败原因 |
| POST | `/api/users/{id}/faces` | 显式补录单引擎：engine、可选 image；省略照片时尝试原照 |
| DELETE | `/api/users/{id}` | 删除人员 |
| POST | `/api/detect` | 人脸检测（实时框选） |
| POST | `/api/compare` | 单次比对（成功/失败都写记录，供接口调用） |
| POST | `/api/compare/live` | 实时会话与 frame_seq，只有连续确认成功时写一次记录 |
| GET | `/api/records?limit=&only_success=&user_id=` | 比对记录 |
| GET | `/api/records/export.csv` | 导出 CSV（UTF-8 BOM，Excel 直接打开） |
| GET | `/docs` | FastAPI 自动接口文档 |

注册请求：

```json
POST /api/users
{
  "name": "张三",
  "employee_no": "E1001",
  "department": "研发部",
  "note": "前台",
  "image": "data:image/jpeg;base64,/9j/4AAQ..."
}
```

比对请求与响应：

```json
POST /api/compare
{ "user_id": 1, "engine": "insightface", "image": "data:image/jpeg;base64,...", "check_liveness": true }

{
  "record_id": 12,
  "user": { "id": 1, "name": "张三", "photo_url": "/media/faces/face_....jpg" },
  "matched": true,
  "success": true,
  "similarity": 0.9321,
  "threshold": 0.5,
  "engine": "insightface",
  "reason": "success",
  "liveness": 1,
  "age": null,
  "gender": null,
  "faces": 1,
  "mode": "real",
  "snapshot_url": "/media/snapshots/snap_....jpg",
  "created_at": "2026-12-12 18:20:31"
}
```

检测、比对、补录的 `engine` 可省略，采用 `FACE_DEFAULT_ENGINE`；新用户注册始终尝试所有已启用引擎，不受页面所选引擎限制。`check_liveness=false` 不能关闭强制活体。缺少当前引擎/模型/模式的模板返回 `feature_missing`，在原人员上补录即可，不重复创建。

实时比对（前端每帧调用，只有成功才落库）：首次可不带 session_id，后续必须携带返回的会话和递增 frame_seq；切换人员、引擎、模型或配置须创建新会话。

```json
POST /api/compare/live
{ "user_id": 1, "engine": "insightface", "image": "data:image/jpeg;base64,...", "check_liveness": true }

// 未匹配（HTTP 200，前端继续抓拍）
{
  "status": "low_similarity",
  "success": false,
  "matched": false,
  "similarity": 0.6132,
  "threshold": 0.8,
  "faces": 1,
  "box": { "left": 120, "top": 80, "right": 360, "bottom": 320, "orient": 1 },
  "width": 640,
  "height": 480,
  "message": "相似度 0.6132 低于阈值 0.8，请调整角度或光线"
}

// 成功（只有这种结果会生成记录）
{
  "status": "success",
  "success": true,
  "matched": true,
  "similarity": 0.9812,
  "record_id": 13,
  "user": { "id": 1, "name": "张三", "photo_url": "/media/faces/face_....jpg" },
  "snapshot_url": "/media/snapshots/snap_....jpg",
  "created_at": "2026-12-14 10:30:12",
  "message": "比对成功"
}
```

| status | 含义 | 前端行为 |
| --- | --- | --- |
| `no_face` | 未检测到人脸 | 提示正对摄像头，继续抓拍 |
| `multi_face` | 画面中多张人脸 | 提示保持画面中只有一人，继续 |
| `low_similarity` | 相似度低于阈值 | 红色提示并显示相似度，继续 |
| `liveness_failed` | 强制活体未通过或未知 | 提示真人实时拍摄，继续 |
| `low_quality` | 尺寸、清晰度或曝光不达标（message 含实测值与要求阈值） | 根据提示改善采集条件 |
| `feature_missing` | 当前引擎模板缺失或不兼容 | 在原人员上补录 |
| `confirming` | 当前帧通过，连续帧数未达到 | 保持姿态，继续 |
| `success` | 匹配成功 | 停止抓拍、展示成功结果并生成记录 |

错误响应统一为 `{"detail": {"code": "...", "message": "..."}}`，常见 `code`：

| code | HTTP | 含义 |
| --- | --- | --- |
| `engine_not_ready` | 503 | SDK 未激活 / 缺凭据 / 初始化失败 |
| `no_face` | 422 | 注册 / 单次比对未检测到人脸（实时接口以 `status` 返回） |
| `multi_face` | 422 | 注册时检测到多张人脸（实时接口以 `status` 返回） |
| `bad_image` | 400 | 图片无法解码 |
| `duplicate_employee_no` | 409 | 工号已存在 |
| `sdk_error` | 500 | 其他算法错误（message 含中文原因与错误码） |

质量或采集不达标时，`message` 会给出具体原因与要求，例如：`人脸质量不达标：清晰度 12.3 不达标（要求 ≥ 30）；画面过暗：亮度 21 不达标（要求 30~225）`。所有接口失败（4xx/5xx）都会在服务日志输出 `接口失败 <方法> <路径> -> HTTP <状态码> code=<code>：<message>`，比对未通过也会记录具体 status 与 message。

---

## 8. 配置项（.env）

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `FACE_ENGINES` | `insightface` | 启用的引擎（逗号分隔），可选 `arcsoft`（仅 Windows）；未启用的引擎不构建、不在页面显示 |
| `FACE_DEFAULT_ENGINE` | `insightface` | 省略 engine 的请求默认值，必须包含在 `FACE_ENGINES` 中；页面独立选择不修改它 |
| `APPID` / `SDKKEY` | 空 | 可选：虹软应用凭据（启用 ArcFace 时需要） |
| `ARCFACE_THRESHOLD` | `0.80` | 可选：虹软比对通过阈值 |
| `ARCFACE_COMPARE_MODEL` | `1` | 可选：`1` 生活照模型，`2` 证件照模型 |
| `ARCFACE_REQUIRE_LIVENESS` | `true` | 必须开启，false 启动报配置冲突 |
| `INSIGHTFACE_DEVICE` / `INSIGHTFACE_GPU_DEVICE_ID` | `auto` / `0` | auto、cuda、cpu；优先 CUDA 设备 0 |
| `INSIGHTFACE_ALLOW_CPU_FALLBACK` | `true` | CUDA 环境故障自动 CPU 回退 |
| `INSIGHTFACE_MODEL_ROOT` / `INSIGHTFACE_MODEL_ID` | `models/insightface` / `buffalo_l` | 本地模型目录及固定模型 |
| `INSIGHTFACE_THRESHOLD` | `0.50` | 余弦实验阈值 [-1,1] |
| `INSIGHTFACE_LIVENESS_THRESHOLD` | `0.80` | 官方活体实验阈值 |
| `ARCFACE_LIVENESS_THRESHOLD` / `ARCFACE_IR_LIVENESS_THRESHOLD` | `0.50` / `0.70` | 可选：虹软 SDK 独立活体阈值 |
| `FACE_QUALITY_ENABLED` / `FACE_MIN_SIZE` | `true` / `80` | 注册与比对质量开关、最小像素尺寸 |
| `FACE_BLUR_MIN` | `30` | 112×112 灰度裁剪的 Laplacian 方差下限 |
| `FACE_BRIGHTNESS_MIN` / `FACE_BRIGHTNESS_MAX` | `30` / `225` | 平均灰度区间 |
| `FACE_CONFIRM_FRAMES` | `1` | 实时连续确认帧数，可设 3 做实验 |
| `FACE_SESSION_TTL` / `FACE_MAX_SESSIONS` | `30` / `512` | 单 worker 会话闲置秒数及数量上限 |
| `ARCFACE_MOCK` | `0` | 可选：`1` 启用虹软模拟模式（界面联调） |
| `APP_HOST` / `APP_PORT` | `0.0.0.0` / `8000` | 服务监听地址与端口（`run.bat`、容器同一套配置） |
| `ARCFACE_DATA_DIR` | `data` | 数据目录 |
| `ARCFACE_MAX_IMAGE_SIDE` | `1600` | 送入算法前的长边上限 |

> 修改 `.env` 后需重启服务。

---

## 9. 阈值与效果

- InsightFace 使用余弦相似度 `INSIGHTFACE_THRESHOLD`（默认 `0.50`，范围 [-1, 1]）；数值越高越像，阈值需用真实样本校准。
- 可选（启用 ArcFace 时）：`ASFFaceFeatureCompare` 返回 0~1 的相似度；官方推荐生活照 vs 生活照 `0.80`，证件照或证件照 vs 生活照 `0.82`。
- 阈值越低越容易通过（误识率上升），越高越严格（拒识率上升）。生产环境建议用真实样本统计后微调。
- 影响效果的因素：光照、遮挡、人脸大小（建议人脸宽度 ≥ 128px）、大角度侧脸、模糊。
- 更换模型/SDK/模拟模式后特征隔离，使用已有人员补录入口重新提取，不从另一引擎模板转换。
- RGB 活体依赖设备与场景，不能承诺生产级防攻击。必须用自愿采集的同人/异人/无脸/多脸/低质量/打印照片及屏幕翻拍样本校准；分别统计身份分数、活体结果、误接受/误拒绝及耗时，样本不足不宣称可靠精度。

---

## 10. 常见问题

**Q1：页面顶部提示「人脸引擎未就绪」**
先看提示里的原因，常见为模型或 GPU 问题：
- 模型缺失或校验失败：按第 4.3 节执行 `tools/prepare_models.py`，确认 `models/insightface/` 下有 manifest 与 ONNX 文件；
- CUDA / cuDNN 加载失败：检查 NVIDIA 驱动是否兼容 CUDA 13，或设 `INSIGHTFACE_DEVICE=cpu` 先用 CPU 排查；
- 可选（启用 ArcFace 时）：`未配置 APPID / SDKKEY`、`SDK 激活失败：无效的 APPID`、`无法连接激活服务器`（首次激活需联网）、`SDK 有效期已过`（到控制台续期）。

**Q2：摄像头打不开**
- 必须通过 `http://127.0.0.1:8000` 或 `https://` 访问；
- 检查浏览器地址栏的摄像头权限；
- 关闭占用摄像头的会议软件。

**Q3：一直提示「未检测到人脸」**
靠近镜头、正脸、增加光照；人脸在画面中不要太小；确认摄像头画面不是黑白/红外。

**Q4：注册失败「检测到多张人脸」**
注册要求画面中仅一人，请让其他人离开画面或改用单人照片。

**Q5：端口被占用**
```bat
netstat -ano | findstr :8000
```
换端口：修改 `.env` 的 `APP_PORT` 后重启（`run.bat` 与 Docker 均生效）。

**Q6：想先看界面但没有可用模型或凭据**
InsightFace 需先按第 4.3 节准备模型；启用 ArcFace 时也可把 `.env` 中 `ARCFACE_MOCK=1`，重启后为虹软模拟模式（会显示醒目的「模拟模式」标记）。

**Q7：提示 `uv` 不是内部或外部命令**
重新打开终端；若仍找不到，确认 `%USERPROFILE%\.local\bin` 在 PATH 中，或改用 `python -m pip install uv` 安装。

**Q8：`uv sync` 很慢或失败**
首次需要联网下载依赖。公司网络可配置镜像后再执行：

```bat
set UV_DEFAULT_INDEX=https://pypi.tuna.tsinghua.edu.cn/simple
uv sync --frozen --extra insightface-gpu
```

已经同步过环境时可用 `uv sync --frozen --extra insightface-gpu --offline` 跳过网络检查。

**Q9：开始比对后一直提示「比对未通过」**
- 确认左侧选中的是本人；
- 保持正脸、人脸占画面 1/3 以上、光线均匀，避免逆光和大幅侧脸；
- 相似度长期接近阈值时，可把 `.env` 里的 `INSIGHTFACE_THRESHOLD` 适当调低（启用 ArcFace 时为 `ARCFACE_THRESHOLD`）后重启；
- 注册照片质量差时使用原人员的补录入口重新采集，无需删除或重复创建人员。

**Q10：Docker Compose 部署异常**
- 容器不断重启：`docker compose logs app` 看报错；常见为 `.env` 缺失、`./models` 下没有 manifest/ONNX；
- `libGL.so.1` 找不到：镜像已内置 `libgl1`/`libglib2.0-0`，若自制镜像请补上；
- GPU 不可用：确认宿主安装 `nvidia-container-toolkit` 并使用 `-f compose.gpu.yaml` 启动，`docker run --rm --gpus all nvidia/cuda:13.0-base nvidia-smi` 可验证；
- 构建很慢：可配置镜像源 `UV_DEFAULT_INDEX`；首次拉取 `onnxruntime-gpu` 的 nvidia-* 包体积较大；
- 端口冲突：修改 `.env` 中 `APP_PORT`；容器名冲突：修改 `APP_CONTAINER_NAME`。

---

## 11. 安全与合规

- 人脸特征与照片均为**敏感个人信息**：本项目默认全部保存在本机 `data/` 目录，不会上传第三方。
- 本项目未内置登录/鉴权，**请勿直接部署到公网**；生产环境至少需要：登录鉴权、HTTPS、访问控制、操作审计、数据加密与保留期限管理。
- 采集人脸前应获得本人授权，并遵守《个人信息保护法》及虹软开放平台服务协议。
- 此版本用于本地研究；保留模型来源、版本与校验值保证可复现，不包含商用评估、1:N、训练或分数融合。

---

## 12. 后续可扩展

- 1:N 识别（遍历库中特征取最大相似度，需引入向量索引）；
- 基于真实样本持续校准独立阈值与活体效果；
- 注册质量分（清晰度、角度、遮挡）与多张照片融合；
- 后端登录鉴权、操作员与设备管理；
- 记录分页、按日期/人员统计、导出 Excel；
- 批量导入人员（Excel + 照片文件夹）。

---

## 13. 自检

```bat
uv run --frozen --extra insightface-gpu pytest -q
node --test tests/frontend.test.cjs
```

Linux（路径用正斜杠）：

```bash
uv run --frozen --extra insightface-gpu pytest -q
node --test tests/frontend.test.cjs
uv run python -c "from app import config; from app.engines.registry import Registry; print(config.settings.engines, config.settings.default_engine, list(Registry().engines))"
```

最后一条应输出 `('insightface',) insightface ['insightface']`，确认默认只构建 InsightFace；设置 `FACE_ENGINES=arcsoft,insightface` 后才会出现 `arcsoft`。

受控双引擎页面验收（fake 夹具显式注入两个引擎，不受 `FACE_ENGINES` 默认值影响，用于验证可选双引擎能力）：先在一个终端启动专用 fake 服务，另一个终端运行测试脚本：

```bat
uv run --frozen --extra insightface-gpu python tests\serve_fixture.py
node tools\ui_smoke_test.mjs http://127.0.0.1:8124/ --fixture
```

专用服务只写 `.tmp`；脚本使用独立无头 Chrome profile、假摄像头参数，并核验 `fake_device_0` 标签。覆盖一次注册双特征、ArcFace → InsightFace → ArcFace、三帧与单记录、原人员补录、部分不可用及文本换行。页面标题断言为「人脸比对台」，不再包含 ArcFace。结束后用 Ctrl+C 停止测试服务；不要将其用于真实比对。此页面验收与真人/打印/屏幕翻拍效果验收分开，后者需要自愿采集样本。

自动测试在导入应用前配置临时数据目录，使用 fake 引擎与临时 SQLite，不触碰现有 data，不把模拟活体视为真实验收。运行环境自检可使用 `uv run --extra insightface-gpu python tools\check_insightface.py`，只使用人工张量、不读取人脸照片，输出实际 GPU/CPU 会话与耗时。

```bat
uv run --extra insightface-gpu python tools\check_sdk.py
uv run python tools\check_sdk.py 图片A.jpg 图片B.jpg
```

第一条检查动态库与激活状态；第二条额外执行检测、特征提取和两图比对，输出相似度，便于在接入前端前确认 SDK 正常工作。

接口冒烟测试（模拟模式、阈值保持默认 0.80，脚本会生成合成图片）：

```bat
uv run --extra insightface-gpu python tools\api_smoke_test.py --base-url http://127.0.0.1:8000
```

浏览器端到端测试（需要 Chrome、Node.js 18+；会以假摄像头启动无头浏览器，自动注册、进入实时比对并截图到 `.tmp/`）。为了让人工假摄像头也能尽快匹配成功，测试服务建议用低阈值启动：

```bat
set ARCFACE_MOCK=1
set ARCFACE_THRESHOLD=0.05
set ARCFACE_REQUIRE_LIVENESS=true
set FACE_QUALITY_ENABLED=false
uv run --extra insightface-gpu uvicorn app.main:app --host 127.0.0.1 --port 8123 --workers 1

node tools\ui_smoke_test.mjs http://127.0.0.1:8123/
```

Docker Compose 静态校验（无需 daemon；`--quiet` 避免把 `.env` 内容打印到终端）：

```bash
docker compose --env-file .env.example config --quiet
docker compose -f compose.yaml -f compose.gpu.yaml --env-file .env.example config --quiet
docker compose up -d --build
curl http://127.0.0.1:8000/api/health
```
