"""启动脚本：先校准按钮坐标，再启动后端服务

每次启动前校准，避免多屏幕/分辨率变化导致坐标偏移。
用法：python start.py
"""
# ===== DPI Awareness（必须在导入任何 GUI / 截图库之前设置）=====
try:
    import ctypes

    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
except Exception:
    pass

import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

# 1. 手动校准按钮坐标（每次启动必做，避免多屏幕问题）
print("\n" + "=" * 60)
print("  按钮坐标校准（每次启动前必须完成）")
print("=" * 60)
print()
print("  请先打开 Boss 直聘并导航到职位列表页：")
print("  https://www.zhipin.com/web/geek/jobs")
print()
input("  准备好后按回车键开始校准...")

from calibrate import calibrate

calibrate()

# 2. 启动后端服务
print("\n" + "=" * 60)
print("  校准完成，启动后端服务...")
print("=" * 60 + "\n")


def find_port(default: int = 8088, fallback: int = 8089) -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind(("0.0.0.0", default))
        return default
    except OSError:
        return fallback
    finally:
        s.close()


if __name__ == "__main__":
    import uvicorn

    port = find_port()
    print(f"[start.py] 使用端口: {port}")
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=port,
        reload=False,          # EXE 模式不支持 reload
        log_level="info",
    )
