# -*- mode: python ; coding: utf-8 -*-
# PyInstaller 打包配置 - Boss 直聘自动投递 v3.1
# 使用 PyWebView 桌面应用入口，无控制台黑框
# 兼容 PyInstaller 6.x + Python 3.10

import sys
from pathlib import Path

block_cipher = None

a = Analysis(
    ['../backend/app_main.py'],
    pathex=[
        '../backend',
        # 包含用户目录安装的包（pywebview 等）
        str(Path.home() / 'AppData' / 'Roaming' / 'Python' / 'Python310' / 'site-packages'),
    ],
    binaries=[],
    datas=[
        # 前端构建产物
        ('../frontend/dist', 'frontend_dist'),
        # 默认配置
        ('../backend/config/default.yaml', 'config'),
        ('../backend/config/model_config.yaml', 'config'),
        ('../backend/config/blacklist.yaml', 'config'),
        # 模板图片
        ('../backend/data/templates', 'data/templates'),
        # 应用图标（运行时设置窗口图标用）
        ('icon.ico', '.'),
    ],
    hiddenimports=[
        'uvicorn.logging',
        'uvicorn.loops',
        'uvicorn.loops.auto',
        'uvicorn.protocols',
        'uvicorn.protocols.http',
        'uvicorn.protocols.http.auto',
        'uvicorn.protocols.websockets',
        'uvicorn.protocols.websockets.auto',
        'uvicorn.lifespan',
        'uvicorn.lifespan.on',
        # calibrate.py 依赖
        'calibrate',
        'yaml',
        # PyWebView 依赖
        'webview',
        'webview.platforms.edgechromium',
        'clr_loader',
        'pythonnet',
    ],
    hookspath=['hooks'],
    cipher=block_cipher,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='BossAuto',
    console=False,           # 无控制台窗口（PyWebView 桌面应用）
    icon='../build/icon.ico',  # 应用图标
    upx=True,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    name='BossAuto',
)
