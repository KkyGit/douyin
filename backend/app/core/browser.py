"""抖音窗口控制器

职责：
- 查找抖音电脑版窗口（桌面客户端 / 网页版）
- 将窗口前置（尊重用户当前窗口尺寸）
- 截取窗口区域或全屏截图，保存到 data/ 目录

依赖：app.core.platform（跨平台窗口/截图/坐标统一层）+ Pillow
Windows 底层用 pywin32/Win32，macOS 底层用 Quartz/AppleScript，对上层透明。
"""
from __future__ import annotations

import time
from typing import Optional

from app.core import platform as plat
from app.utils.logger import get_logger
from app.utils.paths import get_data_dir

logger = get_logger(__name__)

# 像素检测阈值按 3024 宽度标定：不同分辨率/缩放的机器统一等比归一化到该宽度，
# 使头像、展开横线、红色感叹号等像素特征在各机型上保持同一尺度；
# _calibrated_scale 用归一化后的截图宽 ÷ 实际窗口宽，点击坐标仍能准确映射回屏幕。
_CANONICAL_WIDTH = 3024

# 抖音窗口标题必须是「抖音」本身或抖音网页版标题，不能只做子串匹配：
# 否则「抖音截流文档.md」这类 Typora/编辑器文档窗会抢先命中，截图/点击全落到文档上。
_DOUYIN_PROC_KEYS = ("douyin", "抖音")

# 主流浏览器进程名（小写匹配）
_BROWSER_PROCESSES = ("msedge", "chrome", "firefox", "edge", "safari", "douyin")


def _is_douyin_title(title: str) -> bool:
    """严格判断是否为抖音客户端/网页版标题（排除标题里恰好含「抖音」的文档窗）"""
    t = (title or "").strip().lower()
    if not t:
        return False
    t = t.replace("–", "-").replace("—", "-").replace("－", "-")
    return (
        t in ("抖音", "douyin", "抖音网页版")
        or t.startswith(("抖音 -", "抖音-", "抖音 |", "抖音网页版 -"))
        or t.startswith(("douyin -", "douyin.com"))
    )


class BrowserController:
    """抖音窗口控制器"""

    def __init__(self) -> None:
        self._cached_hwnd: Optional[int] = None
        # 缓存的坐标缩放因子（任务开始时动态计算，适配不同电脑/DPI）
        # scale = 截图尺寸 / 窗口矩形尺寸
        # scale ≈ 1.0 表示 DPI-aware，截图坐标直接用
        # scale > 1.0 表示非 DPI-aware，截图坐标需除以 scale
        self._calibrated_scale: Optional[float] = None
        # 抖音窗口前置节流：激活失败在本环境是常态（≈2.4s osascript 超时），
        # 但失败时点击仍能落到窗口。用指数退避：连续失败后逐步拉长重试间隔，
        # 避免每个点击都白等一次激活超时。
        self._last_bring_ts: float = 0.0
        self._last_bring_failed: bool = False
        self._bring_fail_count: int = 0

    # ----------------- 窗口查找 -----------------

    def find_douyin_window(self) -> Optional[int]:
        """查找抖音电脑版窗口句柄（桌面客户端或浏览器网页版）

        优先复用已缓存 hwnd，否则枚举可见窗口匹配「抖音」/「douyin」标题，
        标题匹配不到时兜底按进程名 douyin 查找。
        """
        if self._cached_hwnd and plat.is_window(self._cached_hwnd):
            return self._cached_hwnd
        self._cached_hwnd = None

        # 抖音窗口常在后台/其它 Space，必须用 list_all_windows（OptionAll），
        # 普通 OnScreenOnly 列表会漏掉它。
        windows = plat.list_all_windows()
        # 进程名关键词：英文 douyin + 中文「抖音」（macOS 客户端进程名是中文）
        proc_keys = _DOUYIN_PROC_KEYS

        def is_douyin_proc(proc: Optional[str]) -> bool:
            return bool(proc) and any(k in proc.lower() for k in proc_keys)

        def is_browser_proc(proc: Optional[str]) -> bool:
            return bool(proc) and any(k in proc.lower() for k in _BROWSER_PROCESSES)

        # 1. 抖音客户端进程 + 严格标题（如 macOS 客户端「抖音」），最可信
        for wid, title, proc in windows:
            if is_douyin_proc(proc) and _is_douyin_title(title):
                self._cached_hwnd = wid
                logger.info("找到抖音窗口 id=%s title=%s", wid, title)
                return wid
        # 2. 浏览器进程 + 抖音网页版标题
        for wid, title, proc in windows:
            if is_browser_proc(proc) and _is_douyin_title(title):
                self._cached_hwnd = wid
                logger.info("找到抖音窗口 id=%s title=%s", wid, title)
                return wid
        # 3. 其他进程的严格抖音标题（兜底，仍拒绝「抖音xxx.md」这类子串命中）
        for wid, title, _proc in windows:
            if _is_douyin_title(title):
                self._cached_hwnd = wid
                logger.info("找到抖音窗口 id=%s title=%s", wid, title)
                return wid
        # 4. 进程名匹配（桌面客户端进程名可能是中文「抖音」或英文 douyin）
        #    抖音会开多个无标题的小辅助窗（1512x33 菜单栏占位等），按进程名遍历时
        #    它们可能排在真窗口前面，导致缓存错误 hwnd → 截图全黑/点击错位。
        #    真窗口有标题「抖音」，辅助窗无标题，因此优先选有标题的候选。
        proc_candidates = [
            (wid, title, proc) for wid, title, proc in windows
            if is_douyin_proc(proc)
        ]
        if proc_candidates:
            titled = [c for c in proc_candidates if (c[1] or "").strip()]
            wid, title, _proc = (titled or proc_candidates)[0]
            self._cached_hwnd = wid
            logger.info("按进程名找到抖音窗口 id=%s title=%s (%d 个候选)", wid, title, len(proc_candidates))
            return wid
        return None

    def get_douyin_window_rect(self) -> Optional[tuple[int, int, int, int]]:
        """获取抖音窗口 (left, top, right, bottom)"""
        hwnd = self.find_douyin_window()
        if not hwnd:
            return None
        try:
            return plat.get_window_rect(hwnd)
        except Exception:
            return None

    # ----------------- 坐标换算 -----------------

    def calibrate_scale_for_rect(self, rect: tuple[int, int, int, int]) -> float:
        """按指定窗口矩形校准缩放因子（抖音窗口尺寸可能与普通窗口不同）"""
        rw, rh = rect[2] - rect[0], rect[3] - rect[1]
        if rw <= 0 or rh <= 0:
            return self._calibrated_scale or 1.0
        full, vs_left, vs_top = plat.grab_screen_all()
        cropped = full.crop((rect[0] - vs_left, rect[1] - vs_top,
                             rect[2] - vs_left, rect[3] - vs_top))
        sw, sh = cropped.size
        scale = ((sw / rw) + (sh / rh)) / 2.0
        if abs(scale - 1.0) < 0.02:
            scale = 1.0
        self._calibrated_scale = scale
        logger.info("抖音窗口坐标校准: rect=%dx%d 截图=%dx%d scale=%.3f",
                    rw, rh, sw, sh, scale)
        return scale

    def douyin_screenshot_to_screen(self, sx: int, sy: int) -> tuple[int, int]:
        """抖音截图坐标 → 屏幕坐标（缩放因子由截图时校准并缓存，换算本身无额外开销）"""
        rect = self.get_douyin_window_rect()
        if not rect:
            return sx, sy
        if self._calibrated_scale is None:
            # 仅在尚未截图校准过时兜底校准一次
            try:
                self.calibrate_scale_for_rect(rect)
            except Exception:
                pass
        scale = self._calibrated_scale or 1.0
        if abs(scale - 1.0) > 0.02:
            sx, sy = int(sx / scale), int(sy / scale)
        return rect[0] + sx, rect[1] + sy

    # ----------------- 窗口控制 -----------------

    def bring_douyin_to_front(self, throttle: float = 0.0) -> bool:
        """将抖音窗口前置（不强制最大化，尊重用户当前窗口尺寸）

        - 已是前台应用时直接返回（NSWorkspace 查询约 1ms，不触发激活/AppleScript）
        - 激活失败在本环境是常态（osascript 超时 ≈2.4s），但失败时点击仍能落到
          窗口。因此连续失败后按 throttle * 2^fail_count 指数退避（封顶 15s），
          避免每个点击都白等一次激活超时——这是之前每步慢 3s 的根因。
        """
        hwnd = self.find_douyin_window()
        if not hwnd:
            logger.warning("未找到抖音窗口，无法前置")
            return False
        try:
            if plat.is_frontmost(hwnd):
                rect = self.get_douyin_window_rect()
                # 前台但只剩标题栏/小窗（典型于最小化或窗口被拖小）也要走一次还原最大化
                if rect and (rect[2] - rect[0]) >= 1000 and (rect[3] - rect[1]) >= 600:
                    self._last_bring_failed = False
                    self._bring_fail_count = 0
                    return True
                logger.warning("抖音窗口已在前台但尺寸过小(%s)，尝试还原/最大化", rect)
            now = time.monotonic()
            # 起点至少 8s：激活失败一次后，一个完整私信循环（≈6 步）内都不再重试
            backoff = (min(max(throttle, 8.0) * (2 ** self._bring_fail_count), 60.0)
                       if throttle > 0 else 0.0)
            if (throttle > 0 and self._last_bring_failed
                    and (now - self._last_bring_ts) < backoff):
                return False
            self._last_bring_ts = now
            ok = plat.bring_to_front(hwnd)
            self._last_bring_failed = not ok
            if not ok:
                self._bring_fail_count += 1
                logger.warning("抖音窗口前置失败（退避 %.1fs 后重试）", backoff)
                return False
            self._bring_fail_count = 0
            # 缩放因子已在 take_douyin_screenshot 中按「截图尺寸/窗口矩形」校准，此处不再抓全屏
            logger.info("抖音窗口已前置")
            return True
        except Exception as e:
            logger.error("前置抖音窗口失败: %s", e)
            return False

    # ----------------- 截图 -----------------

    def take_douyin_screenshot(
        self, filename: Optional[str] = None, quiet: bool = False,
    ) -> Optional[str]:
        """截取抖音窗口区域（复用窗口截图逻辑，仅窗口来源改为抖音）

        quiet=True 时不写信息级日志（等待界面切换时高频轮询截图用）。
        """
        hwnd = self.find_douyin_window()
        if not hwnd:
            logger.warning("未找到抖音窗口，降级为全屏截图")
            return self.take_screenshot(filename)
        if filename is None:
            filename = f"douyin_{int(time.time())}.png"
        shot_dir = get_data_dir() / "screenshots"
        shot_dir.mkdir(parents=True, exist_ok=True)
        shot_path = shot_dir / filename
        # 抖音窗口可能在后台/其它 Space：按窗口 ID 直接截取窗口的真实内容，
        # 而非截屏幕再裁剪（否则会截到挡在前面的 IDE/浏览器窗口）。
        img = plat.grab_window_direct(hwnd, str(shot_path))
        raw_w, raw_h = img.width, img.height
        if raw_h < 200:
            logger.warning("抖音窗口截图高度仅 %dpx（%dx%d），窗口可能被最小化，请先还原并最大化",
                           raw_h, raw_w, raw_h)
        # 等比缩放到标定基准宽度（如 1920 宽屏 → 3024），让像素检测跨分辨率通用
        if raw_w > 0 and abs(raw_w - _CANONICAL_WIDTH) > 20:
            from PIL import Image
            ratio = _CANONICAL_WIDTH / raw_w
            target = (_CANONICAL_WIDTH, max(1, int(round(raw_h * ratio))))
            orig = img
            img = orig.resize(target, Image.Resampling.LANCZOS)
            orig.close()
            img.save(str(shot_path))
            logger.info("屏幕尺度自适应: 原截图 %dx%d → 归一化 %dx%d (×%.3f)",
                        raw_w, raw_h, img.width, img.height, ratio)
        # 用「归一化截图尺寸 / 窗口矩形尺寸」得到归一化坐标→屏幕坐标的缩放因子，
        # 避免每次坐标换算都再抓一次全屏（grab_screen_all）做校准。
        try:
            rect = self.get_douyin_window_rect()
            if rect:
                rw, rh = rect[2] - rect[0], rect[3] - rect[1]
                if rw > 0 and rh > 0:
                    scale = ((img.width / rw) + (img.height / rh)) / 2.0
                    self._calibrated_scale = 1.0 if abs(scale - 1.0) < 0.02 else scale
        except Exception:
            pass
        if quiet:
            logger.debug("抖音窗口截图已保存: %s (%dx%d)", shot_path, img.width, img.height)
        else:
            logger.info("抖音窗口截图已保存: %s (%dx%d)", shot_path, img.width, img.height)
        return str(shot_path)

    def take_screenshot(self, filename: Optional[str] = None) -> str:
        """截取整个屏幕（含所有显示器），保存为 PNG，返回文件路径

        Args:
            filename: 自定义文件名；None 则用时间戳

        Returns:
            截图文件的绝对路径
        """
        if filename is None:
            filename = f"screenshot_{int(time.time())}.png"

        shot_dir = get_data_dir() / "screenshots"
        shot_dir.mkdir(parents=True, exist_ok=True)
        shot_path = shot_dir / filename

        # 平台统一截图（Win: all_screens / Mac: 逐屏拼接）
        img, _ox, _oy = plat.grab_screen_all()
        img.save(str(shot_path))
        logger.info("截图已保存: %s", shot_path)
        return str(shot_path)

    # ----------------- 浏览器进程检测 -----------------

    @staticmethod
    def is_browser_running() -> bool:
        """检测是否有主流浏览器进程在运行"""
        try:
            import psutil
        except ImportError:
            return True  # 兜底：无法检测时假设运行中

        for proc in psutil.process_iter(["name"]):
            try:
                name = (proc.info.get("name") or "").lower()
                if any(b in name for b in _BROWSER_PROCESSES):
                    return True
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        return False


# ----------------- 全局单例 -----------------

_default_browser: Optional[BrowserController] = None


def get_default_browser() -> BrowserController:
    """获取全局默认 BrowserController 单例"""
    global _default_browser
    if _default_browser is None:
        _default_browser = BrowserController()
    return _default_browser


def reset_default_browser() -> None:
    """重置全局 BrowserController 单例（配置变更或重新校准时调用）

    重置后下次 get_default_browser() 会创建新实例，缩放因子重新校准。
    """
    global _default_browser
    _default_browser = None
