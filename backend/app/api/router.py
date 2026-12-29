"""API 路由聚合

所有子路由通过此模块聚合后由 main.py 挂载到 /api 前缀。
"""
import ctypes
import os

from fastapi import APIRouter

from app.core.platform import IS_WINDOWS
from app.utils.paths import get_app_root

from app.api.calibration import router as calibration_router
from app.api.config import config_router
from app.api.logs import router as logs_router
from app.api.model import router as model_router
from app.api.sync import router as sync_router
from app.api.stats import router as stats_router
from app.api.task import router as task_router
from app.utils.logger import get_logger

logger = get_logger(__name__)

_APP_WINDOW_TITLE = "抖音评论私信自动化"

api_router = APIRouter()


def get_machine_role() -> str:
    """机器角色：主电脑 .env.local 设 ROLE=host，其余默认 slave（仅控制展示，不写库）"""
    role = os.environ.get("ROLE", "").strip().lower()
    if not role:
        env_file = get_app_root() / ".env.local"
        if env_file.exists():
            for line in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.strip().startswith("ROLE="):
                    role = line.split("=", 1)[1].strip().strip('"').strip("'").lower()
                    break
    return "host" if role in ("host", "main", "master") else "slave"


@api_router.get("/health", tags=["system"])
async def health() -> dict:
    """健康检查（role 用于前端区分主机全账号汇总 / 从机本机账号视图）"""
    from app.main import app
    return {
        "status": "ok",
        "service": "douyin_comment_dm",
        "version": app.version,
        "role": get_machine_role(),
    }


@api_router.get("/diagnostics", tags=["system"])
async def diagnostics() -> dict:
    """一键排障：角色、中心库连通性、抖音窗口尺寸与最近日志（供从机直接发回分析）"""
    from app.api.logs import _read_tail
    from app.core.browser import BrowserController, _is_douyin_title
    from app.core.platform import get_window_rect, list_windows
    from app.main import app
    from app.models.database import get_database_url, query_one, use_remote_db
    from app.utils.paths import get_log_dir

    db_ok, db_err = True, ""
    try:
        query_one("SELECT 1 AS ok")
    except Exception as e:
        db_ok, db_err = False, str(e)[:200]

    browser = BrowserController()
    hwnd = browser.find_douyin_window()
    rect = browser.get_douyin_window_rect() if hwnd else None
    rect_w = rect[2] - rect[0] if rect else 0
    rect_h = rect[3] - rect[1] if rect else 0
    healthy = rect_w >= 1000 and rect_h >= 600
    url = get_database_url()
    db_target = url.split("@")[-1] if "@" in url else ("本机 SQLite" if not use_remote_db() else "已配置")

    candidates = []
    try:
        for wid, title, _proc in list_windows(include_all=True):
            if _is_douyin_title(title) or "抖音" in str(title):
                r = get_window_rect(wid)
                candidates.append({
                    "hwnd": wid,
                    "title": str(title)[:80],
                    "rect": list(r) if r else None,
                    "size": [r[2] - r[0], r[3] - r[1]] if r else None,
                })
    except Exception as e:
        candidates = [{"error": str(e)[:150]}]

    log_path = get_log_dir() / "douyin_dm.log"
    lines, _ = _read_tail(log_path, 80) if log_path.exists() else ([], 0)
    return {
        "role": get_machine_role(),
        "version": app.version,
        "db": {"remote": use_remote_db(), "target": db_target, "ok": db_ok, "error": db_err},
        "window": {
            "found": bool(hwnd),
            "rect": list(rect) if rect else None,
            "size": [rect_w, rect_h],
            "healthy": healthy,
            "hint": "" if healthy else "未找到抖音窗口或高度过小（可能最小化）：点任务栏图标还原并最大化",
            "candidates": candidates,
        },
        "recent_logs": lines[-60:],
    }


@api_router.post("/window/focus", tags=["system"])
async def focus_window() -> dict:
    """将应用窗口置于前台（任务完成时调用）"""
    if not IS_WINDOWS:
        # macOS：PyWebView 窗口由 AppKit 管理，前端自行聚焦即可
        return {"success": True, "platform": "macos"}
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, _APP_WINDOW_TITLE)
        if hwnd:
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
            return {"success": True}
        return {"success": False, "error": "未找到窗口"}
    except Exception as e:
        return {"success": False, "error": str(e)}


# ----------------- 悬浮窗模式（仅终端浮窗） -----------------

_FLOAT_W = 400
_FLOAT_H = 280
_FULL_W = 1280
_FULL_H = 860

_GWL_EXSTYLE = -20
_WS_EX_TOPMOST = 0x00000008
_WS_EX_NOACTIVATE = 0x08000000   # 不抢焦点，抖音窗口前置/点击时悬浮窗 Z 序不受影响
_WS_EX_TOOLWINDOW = 0x00000080   # 不在任务栏/Alt+Tab 显示
_FLOAT_EX_MASK = _WS_EX_TOPMOST | _WS_EX_NOACTIVATE | _WS_EX_TOOLWINDOW


def _clamp_to_virtual_screen(x: int, y: int, w: int, h: int) -> tuple[int, int]:
    """将坐标钳制到虚拟屏幕可见区域内（支持多屏）"""
    user32 = ctypes.windll.user32
    vx = user32.GetSystemMetrics(76)   # SM_XVIRTUALSCREEN
    vy = user32.GetSystemMetrics(77)   # SM_YVIRTUALSCREEN
    vw = user32.GetSystemMetrics(78)   # SM_CXVIRTUALSCREEN
    vh = user32.GetSystemMetrics(79)   # SM_CYVIRTUALSCREEN
    cx = max(vx, min(x, vx + vw - w))
    cy = max(vy, min(y, vy + vh - h))
    if cx != x or cy != y:
        logger.info("[float] 坐标钳制: (%d,%d) -> (%d,%d) [虚拟屏 (%d,%d,%d,%d)]",
                    x, y, cx, cy, vx, vy, vw, vh)
    return cx, cy


@api_router.post("/window/float", tags=["system"])
async def float_window() -> dict:
    """悬浮窗模式：缩小 app 为终端尺寸，定位到主屏右上角并置顶（不操作其他窗口）"""
    if not IS_WINDOWS:
        # macOS：PyWebView 窗口样式/置顶由前端 CSS 与 webview 处理，
        # 这里返回 success 让前端进入悬浮 UI 状态，不操作原生窗口。
        return {
            "success": True, "platform": "macos",
            "x": 0, "y": 0, "w": _FLOAT_W, "h": _FLOAT_H,
        }
    try:
        import win32gui
        import win32con

        hwnd = ctypes.windll.user32.FindWindowW(None, _APP_WINDOW_TITLE)
        if not hwnd:
            logger.error("[float] FindWindowW 未找到 '%s' 窗口", _APP_WINDOW_TITLE)
            return {"success": False, "error": "未找到窗口"}

        user32 = ctypes.windll.user32
        margin = 10
        sw = user32.GetSystemMetrics(0)   # SM_CXSCREEN
        sh = user32.GetSystemMetrics(1)   # SM_CYSCREEN
        x = sw - _FLOAT_W - margin
        y = margin
        logger.info("[float] 主屏 %dx%d -> 右上角 x=%d y=%d", sw, sh, x, y)
        x, y = _clamp_to_virtual_screen(x, y, _FLOAT_W, _FLOAT_H)

        # 移除标题栏（最小化/最大化/关闭按钮）
        style = win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE)
        style = (style & ~win32con.WS_OVERLAPPEDWINDOW) | win32con.WS_POPUP
        win32gui.SetWindowLong(hwnd, win32con.GWL_STYLE, style)

        # 持久置顶 + 不抢焦点 + 不在任务栏显示
        ex_style = win32gui.GetWindowLong(hwnd, _GWL_EXSTYLE)
        ex_style |= _FLOAT_EX_MASK
        win32gui.SetWindowLong(hwnd, _GWL_EXSTYLE, ex_style)

        win32gui.SetWindowPos(
            hwnd, win32con.HWND_TOPMOST, x, y, _FLOAT_W, _FLOAT_H,
            win32con.SWP_SHOWWINDOW | win32con.SWP_FRAMECHANGED | win32con.SWP_NOACTIVATE,
        )
        logger.info("[float] SetWindowPos 完成: x=%d y=%d w=%d h=%d TOPMOST+NOACTIVATE",
                    x, y, _FLOAT_W, _FLOAT_H)
        return {"success": True, "x": x, "y": y, "w": _FLOAT_W, "h": _FLOAT_H}
    except Exception as e:
        logger.exception("[float] float_window 异常: %s", e)
        return {"success": False, "error": str(e)}


@api_router.post("/window/restore", tags=["system"])
async def restore_window() -> dict:
    """恢复窗口为完整尺寸，恢复标题栏，取消置顶，置于前台"""
    if not IS_WINDOWS:
        return {"success": True, "platform": "macos", "w": _FULL_W, "h": _FULL_H}
    try:
        import win32gui
        import win32con

        hwnd = ctypes.windll.user32.FindWindowW(None, _APP_WINDOW_TITLE)
        if not hwnd:
            logger.error("[restore] FindWindowW 未找到窗口")
            return {"success": False, "error": "未找到窗口"}

        # 恢复标题栏
        style = win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE)
        style = (style & ~win32con.WS_POPUP) | win32con.WS_OVERLAPPEDWINDOW
        win32gui.SetWindowLong(hwnd, win32con.GWL_STYLE, style)

        # 取消置顶/不抢焦点/不在任务栏样式
        ex_style = win32gui.GetWindowLong(hwnd, _GWL_EXSTYLE)
        ex_style &= ~_FLOAT_EX_MASK
        win32gui.SetWindowLong(hwnd, _GWL_EXSTYLE, ex_style)

        # 主屏居中恢复
        sw = ctypes.windll.user32.GetSystemMetrics(0)
        sh = ctypes.windll.user32.GetSystemMetrics(1)
        x = max(0, (sw - _FULL_W) // 2)
        y = max(0, (sh - _FULL_H) // 2)

        win32gui.SetWindowPos(
            hwnd, win32con.HWND_NOTOPMOST, x, y, _FULL_W, _FULL_H,
            win32con.SWP_SHOWWINDOW | win32con.SWP_FRAMECHANGED,
        )
        ctypes.windll.user32.SetForegroundWindow(hwnd)
        logger.info("[restore] SetWindowPos 完成: x=%d y=%d w=%d h=%d NOTOPMOST",
                    x, y, _FULL_W, _FULL_H)
        return {"success": True, "w": _FULL_W, "h": _FULL_H}
    except Exception as e:
        logger.exception("[restore] restore_window 异常: %s", e)
        return {"success": False, "error": str(e)}


# 注册业务路由
api_router.include_router(config_router)
api_router.include_router(task_router)
api_router.include_router(stats_router)
api_router.include_router(model_router)
api_router.include_router(logs_router)
api_router.include_router(sync_router)
api_router.include_router(calibration_router)
