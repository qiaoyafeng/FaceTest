# ArcFace 人脸比对台

基于 **虹软 ArcFace 3.0（Windows x64）SDK** + **FastAPI** + 原生前端的人脸注册与 **1:1 人脸比对** 系统。

浏览器端完成「填写姓名等信息 → 采集人脸 → 选中人员 → 摄像头比对 → 展示结果并生成比对记录」的完整闭环；后端通过 `ctypes` 直接调用虹软 C 接口，无需 OpenCV、无需编译 C++。

---

## 1. 功能

| 模块 | 能力 |
| --- | --- |
| 人脸注册 | 姓名（必填）、工号、部门、备注；摄像头拍照或上传图片；服务端检测人脸（要求画面中仅一人）并提取特征；保存人脸小图 |
| 人脸比对 | 选择比对对象后点击“开始比对”，持续抓拍、检测并逐帧比对；实时提示「未检测到人脸 / 多张人脸 / 相似度不足」；匹配成功自动停止并展示成功结果与抓拍图 |
| 比对记录 | 实时比对成功时自动生成一条记录（相似度、活体、抓拍图）；支持全部/仅成功筛选、快照灯箱、CSV 导出、统计 |
| 实时检测 | 预览画面叠加人脸框；比对过程中逐帧返回人脸位置、相似度与状态提示 |
| SDK 状态 | 版本、激活状态、到期时间、比对模型；未激活或缺少凭据时页面顶部给出明确提示 |
| 主题切换 | 默认**明亮蓝 + 扁平化**主题；右上角一键切换深色主题，选择自动记忆（localStorage） |
| 模拟模式 | 无激活凭据时可预览完整界面流程（记录带「模拟」标记，不参与真实业务） |

---

## 2. 目录结构

```text
ArcFaceTest/
├─ app/
│  ├─ config.py            # 配置（.env / 环境变量）
│  ├─ arcface.py           # 虹软 SDK ctypes 封装（检测 / 特征提取 / 比对 / 活体）
│  ├─ db.py                # SQLite：人员表、比对记录表
│  ├─ main.py              # FastAPI 接口与静态资源
│  └─ static/              # 前端（index.html / styles.css / app.js）
├─ native/                 # SDK 动态库 + VC++ 2013 运行库（见 native/README.txt）
├─ tools/
│  ├─ check_sdk.py         # SDK 自检：激活状态、检测、特征提取、两图比对
│  ├─ api_smoke_test.py    # 接口冒烟测试（注册 → 比对 → 记录，建议模拟模式）
│  ├─ ui_smoke_test.mjs    # 浏览器端到端测试（实时比对流程，无头 Chrome + 假摄像头）
│  └─ carve_vcredist.py    # 从微软 vcredist 提取 VC++ 2013 运行库（记录来源）
├─ data/                   # 运行期生成：arcface.db、faces/、snapshots/
├─ .env                    # APPID / SDKKEY 与参数（需要填写）
├─ pyproject.toml          # 依赖声明（PEP 621）
├─ uv.lock                 # uv 锁定的依赖版本
├─ .python-version         # 指定 Python 3.14
├─ run.bat                 # 一键启动（uv sync + uv run）
├─ .venv/                  # uv 管理的虚拟环境（自动生成，勿提交）
└─ README.md
```

> `tools/` 中除 `check_sdk.py` 外的脚本是开发/排障辅助工具，可按需保留或删除。

---

## 3. 环境要求

- Windows 10 / 11 x64
- **64 位** Python 3.10+（推荐 3.14；uv 会自动选择 `.python-version` 指定的版本）
- [uv](https://docs.astral.sh/uv/)（Python 版本与依赖管理）
- Chrome / Edge 等支持 `getUserMedia` 的浏览器
- 摄像头
- 虹软 ArcFace 3.0 Windows x64 SDK 的 **APPID / SDKKEY**（虹软开放平台控制台获取）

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
uv sync
```

`uv sync` 会根据 `pyproject.toml` + `uv.lock` 创建/更新 `.venv` 并安装依赖；本机已经执行过，直接运行即可。

常用命令：

```bat
uv add requests          # 新增依赖（自动更新 pyproject.toml 与 uv.lock）
uv remove requests       # 移除依赖
uv lock --upgrade        # 升级依赖版本
uv sync                  # 按锁文件同步环境
uv run python -V         # 在项目环境中执行命令
```

### 4.2 填写激活凭据

编辑项目根目录 `.env`：

```ini
APPID=你的APPID
SDKKEY=你的SDKKEY
```

其他可调参数见第 8 节。

### 4.3 启动

双击 `run.bat`（内部执行 `uv sync --frozen` + `uv run uvicorn`），或：

```bat
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
```

浏览器打开 <http://127.0.0.1:8000>。

首次激活需要联网。激活成功后，虹软 SDK 会在**启动时的工作目录**（即项目根目录）生成 `asf_install.dat`、`fr_sdk_*.dat` 等激活文件，请勿删除；之后离线也能使用到有效期结束（以控制台显示为准）。若删除激活文件或更换设备，需要重新联网激活。

---

## 5. SDK 与 VC++ 运行库说明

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
POST /api/compare/live { user_id, image }
        │
        ▼
FastAPI ── base64 解码 ── Pillow 解码为 RGB ── 转 BGR24（宽度 4 字节对齐）
        │
        ▼
ArcFace (ctypes)
        ├─ ASFDetectFacesEx          人脸检测（IMAGE 模式，scale=32）
        ├─ ASFFaceFeatureExtractEx   最大人脸特征提取
        ├─ ASFProcessEx / ASFGet*    活体、年龄、性别（可选）
        └─ ASFFaceFeatureCompare     与目标人员特征比对 → 相似度
        │
        ├─ 未检测到人脸 / 多张人脸 / 相似度不足 → 返回状态，前端继续抓拍并提示
        └─ 相似度 ≥ 阈值 → 保存快照 + 写一条成功记录 → 前端停止并展示成功
```

- 实时比对循环在浏览器端：前端串行发帧（约 2 帧/秒），服务端只处理单帧并返回状态；只有成功帧才落库，避免失败帧刷屏。
- 连续比对时暂停预览用的人脸检测轮询，直接复用每帧比对返回的人脸框绘制跟踪框。
- 用户可以随时点击“停止比对”；切换页签、切换比对人员、关闭摄像头也会自动停止。
- 引擎以 `ASF_DETECT_MODE_IMAGE` 初始化，`combinedMask = 人脸检测 | 人脸特征 | 年龄 | 性别 | 3D 角度 | RGB 活体`。
- SDK 不是线程安全的，所有调用在 `FaceEngine` 内部通过一把可重入锁串行化；FastAPI 的同步路由跑在线程池中，天然并发安全。
- 注册时要求画面中**恰好一张人脸**；单次比对取面积最大的人脸；实时比对遇到多张人脸时提示用户并跳过该帧，不落库。
- 人脸特征以 `BLOB` 存储（3.0 版本实测约 1KB / 1,032 字节，以 SDK 实际返回为准），不存 JSON / 字符串。照片另存为小图，便于列表展示。
- 比对阈值取值：生活照模型 0.80、证件照模型 0.82（SDK 官方推荐）。相似度 ≥ 阈值判定为同一人。

### 6.2 数据库

`data/arcface.db`（SQLite，WAL）：

```sql
users(id, name, employee_no UNIQUE, department, note,
      feature BLOB, feature_size, sdk_version, photo, created_at)

records(id, user_id, user_name, matched, confidence, threshold,
        liveness, age, gender, faces_detected, snapshot,
        client_ip, mode, created_at)
```

- 工号非空时唯一。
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
| GET | `/api/health` | SDK 状态、版本、到期时间、阈值、统计 |
| GET | `/api/users?search=` | 人员列表 |
| POST | `/api/users` | 注册人员 |
| DELETE | `/api/users/{id}` | 删除人员 |
| POST | `/api/detect` | 人脸检测（实时框选） |
| POST | `/api/compare` | 单次比对（成功/失败都写记录，供接口调用） |
| POST | `/api/compare/live` | 实时比对：单帧返回状态，仅成功时写记录 |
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
{ "user_id": 1, "image": "data:image/jpeg;base64,...", "check_liveness": false }

{
  "record_id": 12,
  "user": { "id": 1, "name": "张三", "photo_url": "/media/faces/face_....jpg" },
  "matched": true,
  "success": true,
  "similarity": 0.9321,
  "threshold": 0.8,
  "liveness": null,
  "age": null,
  "gender": null,
  "faces": 1,
  "mode": "real",
  "snapshot_url": "/media/snapshots/snap_....jpg",
  "created_at": "2026-12-12 18:20:31"
}
```

实时比对（前端每帧调用，只有成功才落库）：

```json
POST /api/compare/live
{ "user_id": 1, "image": "data:image/jpeg;base64,...", "check_liveness": false }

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
  "message": "相似度 0.61 低于阈值 0.80，请调整角度或光线，系统会自动继续比对"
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
| `liveness_failed` | 活体未通过（开启活体时） | 提示真人实时拍摄，继续 |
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

---

## 8. 配置项（.env）

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `APPID` | 空 | 虹软应用 APPID |
| `SDKKEY` | 空 | 虹软应用 SDKKEY |
| `ARCFACE_THRESHOLD` | `0.80` | 比对通过阈值 |
| `ARCFACE_COMPARE_MODEL` | `1` | `1` 生活照模型，`2` 证件照模型 |
| `ARCFACE_REQUIRE_LIVENESS` | `false` | 为 `true` 时活体不通过即判定失败 |
| `ARCFACE_MOCK` | `0` | `1` 启用模拟模式（界面联调） |
| `ARCFACE_HOST` / `ARCFACE_PORT` | `127.0.0.1` / `8000` | 监听地址（`run.bat` 固定 8000） |
| `ARCFACE_DATA_DIR` | `data` | 数据目录 |
| `ARCFACE_MAX_IMAGE_SIDE` | `1600` | 送入算法前的长边上限 |

> 修改 `.env` 后需重启服务。

---

## 9. 阈值与效果

- `ASFFaceFeatureCompare` 返回 0~1 的相似度；数值越高越像。
- 官方推荐：生活照 vs 生活照 `0.80`；证件照或证件照 vs 生活照 `0.82`。
- 阈值越低越容易通过（误识率上升），越高越严格（拒识率上升）。生产环境建议用真实样本统计后微调。
- 影响效果的因素：光照、遮挡、人脸大小（建议人脸宽度 ≥ 128px）、大角度侧脸、模糊。
- 更换 SDK 版本（如 2.x → 3.x）后特征不兼容，需要重新注册；页面会在比对失败时给出「特征版本不一致」的错误提示。

---

## 10. 常见问题

**Q1：页面顶部提示「人脸引擎未就绪」**
看提示里的原因：
- `未配置 APPID / SDKKEY`：填写 `.env` 后重启；
- `SDK 激活失败：无效的 APPID`：检查控制台应用与下载的 SDK 版本（x64 Free）是否匹配；
- `无法连接激活服务器`：首次激活需联网，检查代理/防火墙；
- `SDK 有效期已过`：到控制台续期后重新下载。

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
换端口启动：`--port 8010`，同时修改 `run.bat`。

**Q6：想先看界面但还没有 APPID/SDKKEY**
把 `.env` 中 `ARCFACE_MOCK=1`，重启后即为模拟模式（会显示醒目的「模拟模式」标记）。

**Q7：提示 `uv` 不是内部或外部命令**
重新打开终端；若仍找不到，确认 `%USERPROFILE%\.local\bin` 在 PATH 中，或改用 `python -m pip install uv` 安装。

**Q8：`uv sync` 很慢或失败**
首次需要联网下载依赖。公司网络可配置镜像后再执行：

```bat
set UV_DEFAULT_INDEX=https://pypi.tuna.tsinghua.edu.cn/simple
uv sync
```

已经同步过环境时可用 `uv sync --offline` 跳过网络检查。

**Q9：开始比对后一直提示「比对未通过」**
- 确认左侧选中的是本人；
- 保持正脸、人脸占画面 1/3 以上、光线均匀，避免逆光和大幅侧脸；
- 相似度长期接近阈值时，可把 `.env` 里的 `ARCFACE_THRESHOLD` 适当调低（如 0.75）后重启；
- 注册照片质量差时建议删除后重新注册。

---

## 11. 安全与合规

- 人脸特征与照片均为**敏感个人信息**：本项目默认全部保存在本机 `data/` 目录，不会上传第三方。
- 本项目未内置登录/鉴权，**请勿直接部署到公网**；生产环境至少需要：登录鉴权、HTTPS、访问控制、操作审计、数据加密与保留期限管理。
- 采集人脸前应获得本人授权，并遵守《个人信息保护法》及虹软开放平台服务协议。
- 虹软 SDK 免费版有激活有效期与设备绑定限制，商用前请确认授权范围。

---

## 12. 后续可扩展

- 1:N 识别（遍历库中特征取最大相似度，需引入向量索引）；
- 强制活体 + 活体阈值调优，防照片/翻拍攻击；
- 注册质量分（清晰度、角度、遮挡）与多张照片融合；
- 后端登录鉴权、操作员与设备管理；
- 记录分页、按日期/人员统计、导出 Excel；
- 批量导入人员（Excel + 照片文件夹）。

---

## 13. 自检

```bat
uv run python tools\check_sdk.py
uv run python tools\check_sdk.py 图片A.jpg 图片B.jpg
```

第一条检查动态库与激活状态；第二条额外执行检测、特征提取和两图比对，输出相似度，便于在接入前端前确认 SDK 正常工作。

接口冒烟测试（模拟模式、阈值保持默认 0.80，脚本会生成合成图片）：

```bat
uv run python tools\api_smoke_test.py --base-url http://127.0.0.1:8000
```

浏览器端到端测试（需要 Chrome、Node.js 18+；会以假摄像头启动无头浏览器，自动注册、进入实时比对并截图到 `.tmp/`）。为了让人工假摄像头也能尽快匹配成功，测试服务建议用低阈值启动：

```bat
set ARCFACE_MOCK=1
set ARCFACE_THRESHOLD=0.05
uv run uvicorn app.main:app --host 127.0.0.1 --port 8123

node tools\ui_smoke_test.mjs http://127.0.0.1:8123/
```
