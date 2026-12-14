本目录是 ArcFace 3.0 (Windows x64) 运行所需的本地动态库：

  libarcsoft_face.dll          虹软人脸算法库（下载自 ArcSoft ArcFace 3.0 Windows x64 SDK 的 lib/X64）
  libarcsoft_face_engine.dll   虹软人脸引擎库（下载自 ArcSoft ArcFace 3.0 Windows x64 SDK 的 lib/X64）
  msvcp120.dll                 Visual C++ 2013 x64 运行库，从微软官方 vcredist_x64 2013 安装包中提取
  msvcr120.dll                 Visual C++ 2013 x64 运行库，从微软官方 vcredist_x64 2013 安装包中提取

说明：
  * 虹软 SDK 的 libarcsoft_face_engine.dll 依赖 VC++ 2013 运行库（MSVCP120 / MSVCR120），
    官方 demo 说明也要求安装 vcredist_x64_vs2013.exe。这里把两个运行库与引擎放在同一目录，
    Python 通过 os.add_dll_directory 加载，因此无需在系统上安装 VC++ 2013。
  * 若已全局安装 vcredist 2013，删除这两个 DLL 也能正常运行。
  * 虹软 SDK 的使用受《虹软视觉开放平台服务协议》约束，请勿把本目录内容单独分发。
    激活凭据（APPID / SDKKEY）请填写在项目根目录 .env 中，不会写入本目录。
