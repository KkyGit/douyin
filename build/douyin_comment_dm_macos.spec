# -*- mode: python ; coding: utf-8 -*-
# PyInstaller 打包配置 - 抖音评论私信自动化 macOS .app
#
# 用法（在 macOS 上执行）：
#   python3 -m PyInstaller build/douyin_comment_dm_macos.spec \
#       --distpath dist --workpath build/temp_macos --clean --noconfirm
# 或先生成图标再直接运行 build/build_macos.sh。
#
# 注意：需使用与目标架构一致的 Python（Apple Silicon 用 arm64，Intel 用 x86_64）。

from pathlib import Path

import PyInstaller  # noqa: F401  确保用当前解释器自带的 PyInstaller

SPECDIR = Path(SPECPATH)  # noqa: F821  PyInstaller 注入的 spec 所在目录
ROOT = SPECDIR.parent
BACKEND = ROOT / "backend"
FRONTEND_DIST = ROOT / "frontend" / "dist"
ICON = SPECDIR / "icon.icns"

if not ICON.exists():
    raise SystemExit(
        f"缺少 macOS 图标 {ICON}，请先运行：\n"
        f"  bash {SPECDIR / 'build_macos.sh'}"
    )

block_cipher = None

a = Analysis(
    [str(BACKEND / "app_main.py")],
    pathex=[str(BACKEND)],
    binaries=[],
    datas=[
        # 前端构建产物（app/main.py 从 _MEIPASS/frontend_dist 读取）
        (str(FRONTEND_DIST), "frontend_dist"),
        # 默认配置：首次运行由 app/utils/paths.py 复制到用户可写目录
        (str(BACKEND / "config" / "default.yaml"), "config"),
        (str(BACKEND / "config" / "model_config.yaml"), "config"),
        # 模板图片（只读资源）
        (str(BACKEND / "data" / "templates"), "data/templates"),
    ],
    hiddenimports=[
        # uvicorn 动态导入
        "uvicorn.logging",
        "uvicorn.loops",
        "uvicorn.loops.auto",
        "uvicorn.protocols",
        "uvicorn.protocols.http",
        "uvicorn.protocols.http.auto",
        "uvicorn.protocols.websockets",
        "uvicorn.protocols.websockets.auto",
        "uvicorn.lifespan",
        "uvicorn.lifespan.on",
        "yaml",
        # PyWebView 的 macOS(Cocoa/WKWebView) 后端
        "webview",
        "webview.platforms.cocoa",
        "objc",
        "AppKit",
        "Foundation",
        "WebKit",
        "Quartz",
    ],
    # conda 环境常同时装有多套 Qt bindings，PyInstaller 不允许打包多套；
    # macOS 用 Cocoa 后端，其余 GUI/webview 后端一律排除。
    excludes=[
        "PyQt5",
        "PyQt6",
        "PySide2",
        "PySide6",
        "webview.platforms.qt",
        "webview.platforms.gtk",
        "webview.platforms.winforms",
        "webview.platforms.mshtml",
        "webview.platforms.edgechromium",
        "webview.platforms.android",
    ],
    hookspath=[],
    runtime_hooks=[],
    cipher=block_cipher,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="DouyinCommentDM",
    console=False,  # 双击 .app 不弹控制台
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    name="DouyinCommentDM",
)

app = BUNDLE(
    coll,
    name="DouyinCommentDM.app",
    icon=str(ICON),
    bundle_identifier="com.douyincommentdm.desktop",
    info_plist={
        "CFBundleName": "DouyinCommentDM",
        "CFBundleDisplayName": "抖音评论私信自动化",
        "NSHighResolutionCapable": True,
        "LSMinimumSystemVersion": "10.15",
    },
)
