"""PyWebView 桌面应用入口

启动流程：
  1. 后台线程启动 FastAPI 服务（端口 8088/8089）
  2. 主线程创建 PyWebView 窗口加载前端页面
  3. 窗口关闭时自动退出应用

用法：
  python app_main.py           # 开发环境
  PyInstaller 打包后双击 exe   # 生产环境（无控制台黑框）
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

import os
import socket
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

# ===== 修复：PyInstaller console=False 时 sys.stdout/stderr 为 None，
#       uvicorn 日志格式化器调用 isatty() 会崩溃，需提前重定向 =====
if getattr(sys, "frozen", False):
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")

# 确保能导入项目模块
sys.path.insert(0, str(Path(__file__).parent))

# 确保能找到用户目录安装的包（pywebview 等）
import site
for p in site.getusersitepackages():
    if p not in sys.path:
        sys.path.insert(0, p)


# ===== 错误日志文件（无控制台时捕获后端启动错误）=====
def _get_log_file() -> Path:
    """启动日志文件路径

    与 app/utils/paths.py 使用同一个跨平台可写目录：
      Windows : %APPDATA%/DouyinCommentDM/
      macOS   : ~/Library/Application Support/DouyinCommentDM/
      Linux   : $XDG_DATA_HOME/DouyinCommentDM/ 或 ~/.local/share/DouyinCommentDM/
    开发环境仍写在 backend/ 下。
    """
    try:
        from app.utils.paths import _get_writable_root

        return _get_writable_root() / "startup.log"
    except Exception:
        # 兜底：paths 模块尚未可导入时，按平台选择可写目录
        if getattr(sys, "frozen", False):
            if sys.platform == "darwin":
                base = Path.home() / "Library" / "Application Support" / "DouyinCommentDM"
            elif sys.platform == "win32":
                base = Path(os.environ.get("APPDATA", Path.home())) / "DouyinCommentDM"
            else:
                base = Path(
                    os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")
                ) / "DouyinCommentDM"
            base.mkdir(parents=True, exist_ok=True)
        else:
            base = Path(__file__).parent
        return base / "startup.log"


def _write_log(msg: str) -> None:
    """写入启动日志"""
    try:
        log_path = _get_log_file()
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except Exception:
        pass


# 记录启动
_write_log("=" * 50)
_write_log("应用启动")

# 后端线程异常捕获
_backend_error: list[str] = []


def find_port(default: int = 8088, fallback: int = 8089) -> int:
    """查找可用端口"""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind(("0.0.0.0", default))
        _write_log(f"端口 {default} 可用")
        return default
    except OSError:
        _write_log(f"端口 {default} 被占用，尝试 {fallback}")
        return fallback
    finally:
        s.close()


def wait_for_server(port: int, timeout: int = 30) -> bool:
    """等待后端服务就绪"""
    start = time.time()
    while time.time() - start < timeout:
        # 检查后端线程是否已崩溃
        if _backend_error:
            _write_log(f"后端线程异常: {_backend_error[0]}")
            return False
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                _write_log(f"后端服务就绪 (端口 {port})")
                return True
        except OSError:
            time.sleep(0.3)
    _write_log(f"等待后端超时 ({timeout}s)")
    return False


def start_backend(port: int) -> None:
    """后台线程启动 FastAPI 服务"""
    try:
        _write_log("开始导入后端模块...")
        import uvicorn
        from app.main import app

        _write_log("后端模块导入成功，启动 uvicorn...")
        uvicorn.run(
            app,
            host="0.0.0.0",
            port=port,
            log_level="warning",
            # 传空配置 dict 而非 None（None 会用 uvicorn 默认 dictConfig 覆盖我们的 file handler）
            log_config={"version": 1, "disable_existing_loggers": False},
        )
    except Exception as e:
        err_msg = f"{type(e).__name__}: {e}\n{traceback.format_exc()}"
        _write_log(f"后端启动异常:\n{err_msg}")
        _backend_error.append(err_msg)


def main() -> None:
    port = find_port()
    _write_log(f"使用端口: {port}")

    # 后台线程启动后端
    server_thread = threading.Thread(target=start_backend, args=(port,), daemon=True)
    server_thread.start()
    _write_log("后端线程已启动")

    # 等待后端就绪
    if not wait_for_server(port, timeout=30):
        # 获取错误信息
        error_detail = _backend_error[0] if _backend_error else "后端服务在30秒内未就绪，可能端口被占用或依赖缺失。"
        log_path = _get_log_file()
        full_msg = (
            f"后端服务启动失败。\n\n"
            f"错误信息:\n{error_detail[:500]}\n\n"
            f"详细日志: {log_path}"
        )
        _write_log(f"启动失败，显示错误")
        if sys.platform == "win32":
            try:
                ctypes.windll.user32.MessageBoxW(
                    0, full_msg, "抖音评论私信自动化 - 启动错误", 0x10
                )
            except Exception:
                pass
        else:
            # macOS/Linux：打印到控制台 + AppleScript 弹窗（不阻塞）
            print(full_msg, file=sys.stderr)
            if sys.platform == "darwin":
                try:
                    safe = full_msg.replace('"', '\\"').replace("\n", "\\n")
                    subprocess.run(
                        ["osascript", "-e",
                         f'display dialog "{safe}" with title "抖音评论私信自动化 - 启动错误" buttons {{"确定"}} with icon stop'],
                        capture_output=True, timeout=10,
                    )
                except Exception:
                    pass
        return

    _write_log("后端就绪，打开桌面窗口...")
    import webview

    # 设置 AppUserModelID（让任务栏显示自定义图标而非默认 Python 图标）
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("DouyinCommentDM.App")
    except Exception:
        pass

    # 获取图标路径
    if getattr(sys, "frozen", False):
        icon_path = str(Path(sys._MEIPASS) / "icon.ico")
    else:
        icon_path = str(Path(__file__).parent.parent / "build" / "icon.ico")

    # 后台线程：等待窗口创建后设置窗口图标
    def _set_window_icon() -> None:
        if sys.platform != "win32":
            return  # macOS/Linux 的窗口图标由 webview/AppKit 处理
        WM_SETICON = 0x0080
        ICON_BIG = 1
        ICON_SMALL = 0
        user32 = ctypes.windll.user32
        for _ in range(50):  # 最多等待 10 秒
            time.sleep(0.2)
            hwnd = user32.FindWindowW(None, "抖音评论私信自动化")
            if hwnd:
                try:
                    hicon = user32.LoadImageW(0, icon_path, 1, 0, 0, 0x10)  # LR_LOADFROMFILE
                    if hicon:
                        user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, hicon)
                        user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, hicon)
                        _write_log("窗口图标设置成功")
                except Exception as e:
                    _write_log(f"窗口图标设置失败: {e}")
                break

    icon_thread = threading.Thread(target=_set_window_icon, daemon=True)
    icon_thread.start()

    # 创建桌面窗口
    webview.create_window(
        title="抖音评论私信自动化",
        url=f"http://127.0.0.1:{port}",
        width=1280,
        height=860,
        min_size=(1024, 700),
        text_select=False,
    )

    # 启动 WebView（阻塞，窗口关闭后返回）
    try:
        webview.start()
    finally:
        _write_log("窗口已关闭，退出应用")
        # daemon 线程会自动随主线程退出


if __name__ == "__main__":
    main()
