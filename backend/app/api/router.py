"""API 路由聚合

所有子路由通过此模块聚合后由 main.py 挂载到 /api 前缀。
"""
import ctypes

from fastapi import APIRouter

from app.api.calibrate import router as calibrate_router
from app.api.config import config_router, score_router
from app.api.model import router as model_router
from app.api.preflight import router as preflight_router
from app.api.stats import router as stats_router
from app.api.task import router as task_router
from app.utils.logger import get_logger

logger = get_logger(__name__)

api_router = APIRouter()


@api_router.get("/health", tags=["system"])
async def health() -> dict:
    """健康检查"""
    from app.main import app
    return {"status": "ok", "service": "boss_auto", "version": app.version}


@api_router.post("/window/focus", tags=["system"])
async def focus_window() -> dict:
    """将应用窗口置于前台（任务完成时调用）"""
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, "Boss直聘自动投递")
        if hwnd:
            # 恢复窗口（如果最小化）
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            # 置于前台
            user32.SetForegroundWindow(hwnd)
            return {"success": True}
        return {"success": False, "error": "未找到窗口"}
    except Exception as e:
        return {"success": False, "error": str(e)}


# ----------------- 悬浮窗模式（仅终端浮窗） -----------------

# 悬浮窗尺寸（仅显示苹果风终端组件）
_FLOAT_W = 400
_FLOAT_H = 280
# 完整窗口尺寸
_FULL_W = 1280
_FULL_H = 860

# 扩展样式常量（让悬浮窗真正持久置顶，不抢焦点，不在任务栏显示）
_GWL_EXSTYLE = -20
_WS_EX_TOPMOST = 0x00000008
_WS_EX_NOACTIVATE = 0x08000000   # 关键：窗口不抢焦点，Boss 前置/点击时悬浮窗 Z 序不受影响
_WS_EX_TOOLWINDOW = 0x00000080  # 不在任务栏/Alt+Tab 显示
_FLOAT_EX_MASK = _WS_EX_TOPMOST | _WS_EX_NOACTIVATE | _WS_EX_TOOLWINDOW


def _find_boss_hwnd(app_hwnd: int) -> int | None:
    """查找 Boss 浏览器窗口 hwnd"""
    try:
        import win32gui

        found = [None]
        candidates = []

        def _find(h, _):
            if not win32gui.IsWindowVisible(h) or h == app_hwnd:
                return
            title = win32gui.GetWindowText(h)
            if title and "直聘" in title and title != "Boss直聘自动投递":
                candidates.append((h, title))
                found[0] = h

        win32gui.EnumWindows(_find, None)
        if candidates:
            logger.info("[float] 找到 Boss 窗口: %s", candidates)
        else:
            logger.warning("[float] 未找到任何含'直聘'标题的窗口")
        return found[0]
    except Exception as e:
        logger.exception("[float] _find_boss_hwnd 异常: %s", e)
        return None


def _get_communicate_btn_x() -> int | None:
    """从 button_coords.yaml 读取校准「立即沟通」按钮 X（悬浮窗定位锚点）"""
    try:
        import yaml
        from app.utils.paths import get_config_dir
        coords_path = get_config_dir() / "button_coords.yaml"
        if coords_path.exists():
            with open(coords_path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f)
            btn = (data or {}).get("communicate_btn")
            if btn and len(btn) >= 1:
                logger.info("[float] communicate_btn_x=%s (from %s)", btn[0], coords_path)
                return int(btn[0])
            else:
                logger.warning("[float] button_coords.yaml 中无 communicate_btn, data=%s", data)
        else:
            logger.warning("[float] button_coords.yaml 不存在: %s", coords_path)
    except Exception as e:
        logger.exception("[float] _get_communicate_btn_x 异常: %s", e)
    return None


def _get_card_start_y() -> int | None:
    """从 button_coords.yaml 读取缓存的 card_start Y"""
    try:
        import yaml
        from app.utils.paths import get_config_dir
        coords_path = get_config_dir() / "button_coords.yaml"
        if coords_path.exists():
            with open(coords_path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f)
            cs = (data or {}).get("card_start")
            if cs and len(cs) >= 2:
                logger.info("[float] card_start_y=%s (from %s)", cs[1], coords_path)
                return int(cs[1])
            else:
                logger.warning("[float] button_coords.yaml 中无 card_start, data=%s", data)
        else:
            logger.warning("[float] button_coords.yaml 不存在: %s", coords_path)
    except Exception as e:
        logger.exception("[float] _get_card_start_y 异常: %s", e)
    return None


def _is_valid_window_rect(rect: tuple[int, int, int, int]) -> bool:
    """检测窗口 rect 是否有效（非最小化/隐藏）。

    Windows 最小化窗口的 GetWindowRect 返回 (-32000, -32000, ...) 附近的坐标，
    会导致基于该 rect 计算的悬浮窗坐标变成负数（移到屏幕外不可见）。
    """
    left, top, right, bottom = rect
    if left < -10000 or top < -10000:
        return False
    if right <= left or bottom <= top:
        return False
    return True


def _clamp_to_virtual_screen(x: int, y: int, w: int, h: int) -> tuple[int, int]:
    """将坐标钳制到虚拟屏幕可见区域内（支持多屏）。

    虚拟屏幕是所有显示器的合并区域。确保悬浮窗完整出现在某个屏幕上，
    不会因为坐标越界而跑到屏幕外。
    """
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
    """悬浮窗模式：缩小 app 为终端尺寸，定位到 Boss 右上角并置顶（只操作 app 窗口，不碰浏览器）"""
    try:
        import win32gui
        import win32con

        hwnd = ctypes.windll.user32.FindWindowW(None, "Boss直聘自动投递")
        if not hwnd:
            logger.error("[float] FindWindowW 未找到 'Boss直聘自动投递' 窗口")
            return {"success": False, "error": "未找到窗口"}
        logger.info("[float] app hwnd=%s", hwnd)

        margin = 10
        card_start_y = _get_card_start_y()
        user32 = ctypes.windll.user32

        # 用 Boss 窗口位置计算悬浮窗坐标（只读 rect，不操作 Boss 窗口）
        # 关键：Boss 窗口最小化时 GetWindowRect 返回 (-32000,...)，会导致坐标为负
        boss_hwnd = _find_boss_hwnd(hwnd)
        boss_rect_valid = False
        if boss_hwnd:
            boss_rect = win32gui.GetWindowRect(boss_hwnd)
            boss_rect_valid = _is_valid_window_rect(boss_rect)
            if boss_rect_valid:
                boss_left, boss_top, boss_right, boss_bottom = boss_rect
                # 悬浮窗放在「立即沟通」按钮右侧 100px（用户指定）。
                # 按钮右侧是详情面板右部（无操作按钮），比左侧内容区安全。
                # 仅做边界保护：不超出 Boss 所在显示器工作区；校准坐标无效则回退旧逻辑
                anchored = False
                btn_x = _get_communicate_btn_x()
                if btn_x is not None:
                    try:
                        import win32api
                        # MONITOR_DEFAULTTONEAREST=1：取 Boss 窗口所在显示器工作区
                        hmon = user32.MonitorFromWindow(boss_hwnd, 1)
                        mi = win32api.GetMonitorInfo(hmon)
                        wa_left, _wa_top, wa_right, _wa_bottom = mi["Work"]
                        if wa_left <= btn_x <= wa_right:
                            x = min(btn_x + 100, wa_right - _FLOAT_W)
                            anchored = True
                            logger.info(
                                "[float] 锚点定位: communicate_btn_x=%d -> x=%d（按钮右侧100px，工作区=%d..%d）",
                                btn_x, x, wa_left, wa_right,
                            )
                        else:
                            logger.info(
                                "[float] communicate_btn_x=%d 不在 Boss 显示器工作区(%d..%d)内（校准过期/换屏），跳过锚点",
                                btn_x, wa_left, wa_right,
                            )
                    except Exception as e:
                        logger.warning("[float] 锚点定位失败: %s", e)
                if not anchored:
                    x = boss_right - _FLOAT_W - margin
                # card_start_y 是校准时的绝对屏幕坐标缓存，Boss 窗口移动/换屏/
                # 分辨率变化后会失效。仅当它落在当前 Boss 窗口 Y 范围内才使用，
                # 否则用 boss_top + margin 兜底，保证悬浮窗始终贴 Boss 右上角
                if card_start_y and boss_top < card_start_y < boss_bottom:
                    y = card_start_y
                else:
                    y = boss_top + margin
                    if card_start_y:
                        logger.info(
                            "[float] card_start_y=%d 不在 Boss 窗口 Y 范围(%d~%d)内，改用 boss_top+margin=%d",
                            card_start_y, boss_top, boss_bottom, y,
                        )
                logger.info("[float] Boss rect=(%d,%d,%d,%d) -> 定位 x=%d y=%d (anchored=%s)",
                            boss_left, boss_top, boss_right, boss_bottom, x, y, anchored)
            else:
                logger.warning("[float] Boss 窗口最小化/隐藏 rect=%s，用主屏兜底", boss_rect)

        if not boss_rect_valid:
            # Boss 窗口不可用（最小化/隐藏/找不到）：主屏右上角兜底
            sw = user32.GetSystemMetrics(0)  # SM_CXSCREEN
            sh = user32.GetSystemMetrics(1)  # SM_CYSCREEN
            x = sw - _FLOAT_W - margin
            # card_start_y 可能属于其他屏幕（Boss 在副屏最小化时），
            # 仅当它在主屏可见范围内（含悬浮窗高度）才使用，否则贴主屏顶部
            y = card_start_y if (card_start_y and 0 < card_start_y < sh - _FLOAT_H) else margin
            logger.info("[float] 主屏兜底 %dx%d -> x=%d y=%d", sw, sh, x, y)

        # 坐标钳制：确保悬浮窗完整出现在虚拟屏幕内（防止任何情况下越界）
        x, y = _clamp_to_virtual_screen(x, y, _FLOAT_W, _FLOAT_H)

        # 移除标题栏（最小化/最大化/关闭按钮）
        style = win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE)
        logger.info("[float] 原 style=0x%08x", style)
        style = (style & ~win32con.WS_OVERLAPPEDWINDOW) | win32con.WS_POPUP
        win32gui.SetWindowLong(hwnd, win32con.GWL_STYLE, style)
        logger.info("[float] 新 style=0x%08x", style)

        # 设置持久置顶扩展样式（WS_EX_NOACTIVATE 是关键：不抢焦点，
        # 这样 Boss 被 SetForegroundWindow 前置/点击时，悬浮窗 Z 序不受影响，真正持久置顶）
        ex_style = win32gui.GetWindowLong(hwnd, _GWL_EXSTYLE)
        logger.info("[float] 原 ex_style=0x%08x", ex_style)
        ex_style |= _FLOAT_EX_MASK
        win32gui.SetWindowLong(hwnd, _GWL_EXSTYLE, ex_style)
        logger.info("[float] 新 ex_style=0x%08x", ex_style)

        # 缩小 + 定位 + 置顶（SWP_FRAMECHANGED 让样式生效，SWP_NOACTIVATE 不抢焦点）
        win32gui.SetWindowPos(
            hwnd, win32con.HWND_TOPMOST, x, y, _FLOAT_W, _FLOAT_H,
            win32con.SWP_SHOWWINDOW | win32con.SWP_FRAMECHANGED | win32con.SWP_NOACTIVATE,
        )
        logger.info("[float] SetWindowPos 完成: x=%d y=%d w=%d h=%d TOPMOST+NOACTIVATE", x, y, _FLOAT_W, _FLOAT_H)
        return {"success": True, "x": x, "y": y, "w": _FLOAT_W, "h": _FLOAT_H}
    except Exception as e:
        logger.exception("[float] float_window 异常: %s", e)
        return {"success": False, "error": str(e)}


@api_router.post("/window/restore", tags=["system"])
async def restore_window() -> dict:
    """恢复窗口为完整尺寸，恢复标题栏，取消置顶，置于前台"""
    try:
        import win32gui
        import win32con

        hwnd = ctypes.windll.user32.FindWindowW(None, "Boss直聘自动投递")
        if not hwnd:
            logger.error("[restore] FindWindowW 未找到窗口")
            return {"success": False, "error": "未找到窗口"}

        # 1. 恢复标题栏
        style = win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE)
        logger.info("[restore] 原 style=0x%08x", style)
        style = (style & ~win32con.WS_POPUP) | win32con.WS_OVERLAPPEDWINDOW
        win32gui.SetWindowLong(hwnd, win32con.GWL_STYLE, style)
        logger.info("[restore] 新 style=0x%08x", style)

        # 2. 恢复扩展样式（去掉 TOPMOST/NOACTIVATE/TOOLWINDOW）
        ex_style = win32gui.GetWindowLong(hwnd, _GWL_EXSTYLE)
        logger.info("[restore] 原 ex_style=0x%08x", ex_style)
        ex_style &= ~_FLOAT_EX_MASK
        win32gui.SetWindowLong(hwnd, _GWL_EXSTYLE, ex_style)
        logger.info("[restore] 新 ex_style=0x%08x", ex_style)

        # 3. 主屏居中恢复（不依赖 Boss 窗口位置，避免在副屏找不到）
        sw = ctypes.windll.user32.GetSystemMetrics(0)
        sh = ctypes.windll.user32.GetSystemMetrics(1)
        x = max(0, (sw - _FULL_W) // 2)
        y = max(0, (sh - _FULL_H) // 2)
        logger.info("[restore] 主屏 %dx%d -> 居中 x=%d y=%d", sw, sh, x, y)

        # 4. 恢复尺寸 + 取消置顶（SWP_FRAMECHANGED 让样式生效）
        win32gui.SetWindowPos(
            hwnd, win32con.HWND_NOTOPMOST, x, y, _FULL_W, _FULL_H,
            win32con.SWP_SHOWWINDOW | win32con.SWP_FRAMECHANGED,
        )
        # 置于前台
        ctypes.windll.user32.SetForegroundWindow(hwnd)
        logger.info("[restore] SetWindowPos 完成: x=%d y=%d w=%d h=%d NOTOPMOST", x, y, _FULL_W, _FULL_H)
        return {"success": True, "w": _FULL_W, "h": _FULL_H}
    except Exception as e:
        logger.exception("[restore] restore_window 异常: %s", e)
        return {"success": False, "error": str(e)}


# 注册业务路由
api_router.include_router(preflight_router)
api_router.include_router(config_router)
api_router.include_router(score_router)
api_router.include_router(task_router)
api_router.include_router(stats_router)
api_router.include_router(model_router)
api_router.include_router(calibrate_router)

