"""开发启动脚本

默认端口 8088；若被占用（如 Trae IDE 自身使用 8088）则切换到 8089。
前端 .env.development 的 VITE_API_BASE 需保持一致。
"""
# ===== DPI Awareness（必须在导入任何 GUI / 截图库之前设置）=====
# 让进程感知 DPI，使 GetWindowRect / ImageGrab / SetCursorPos 三者坐标统一为物理像素，
# 避免 DPI 缩放（如 125%/150%）导致截图坐标转屏幕坐标时错位。
try:
    import ctypes

    # 优先使用 PER_MONITOR_AWARE_V2（Win10 1703+），退回到 SYSTEM_AWARE，再退到旧 API
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PER_MONITOR_AWARE
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
except Exception:
    pass

import socket

import uvicorn


def find_port(default: int = 8088, fallback: int = 8089) -> int:
    """检测端口是否可绑定，不可用则返回 fallback"""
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
    port = find_port()
    print(f"[run.py] 使用端口: {port}")
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=port,
        reload=True,
        log_level="info",
    )
