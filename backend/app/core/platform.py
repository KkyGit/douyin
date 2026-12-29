"""跨平台窗口/截图平台能力（Windows / macOS）

把平台相关的 Win32 / Quartz 调用收敛到本模块，业务层（browser/action/
douyin_worker/router）只依赖这里的统一接口：

- 窗口：list_windows / list_all_windows / bring_to_front / get_window_rect /
         window_title / is_frontmost / get_virtual_screen_origin / get_window_scale
- 鼠标：cursor_pos / set_cursor_pos / click / scroll / mouse_button_state
- 截图：grab_screen / grab_screen_all / grab_window / grab_window_direct
- 地址栏：read_browser_url（Win: UIAutomation / Mac: AppleScript）
- 校准：wait_for_click（阻塞等待一次左键点击）

坐标统一约定（关键）：
    所有对外 API 一律使用「全局物理像素坐标」，原点在虚拟屏左上角。
    - Windows：DPI-aware 后 GetWindowRect / SetCursorPos / ImageGrab 本就是物理像素
    - macOS：Quartz 用逻辑点 + Retina 缩放 2x，本模块内部除以/乘以 scale，
              保证 cursor_pos / get_window_rect / 截图 三者单位一致（物理像素）
    多屏时溢出屏坐标可能是负数，这是正常的。

macOS 权限：需在「系统设置 → 隐私与安全性」给运行终端/Python 授予
「辅助功能」(Accessibility) 与「屏幕录制」(Screen Recording) 权限。
macOS 依赖：pyobjc-framework-Quartz / pyobjc-framework-Cocoa。
"""
from __future__ import annotations

import subprocess
import sys
import time
from typing import Optional

from app.utils.logger import get_logger

logger = get_logger(__name__)

IS_WINDOWS = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"

# ====================================================================
# Windows 后端（保持原有 Win32 行为）
# ====================================================================

class _Win32Backend:
    name = "win32"

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes
        self.ctypes = ctypes
        self.wintypes = wintypes
        self.user32 = ctypes.windll.user32

    # ---------- 鼠标 ----------
    def cursor_pos(self) -> Optional[tuple[int, int]]:
        pt = self.wintypes.POINT()
        if self.user32.GetCursorPos(self.ctypes.byref(pt)):
            return pt.x, pt.y
        return None

    def set_cursor_pos(self, x: int, y: int) -> None:
        self.user32.SetCursorPos(int(x), int(y))

    def click(self, x: int, y: int, button: str = "left", clicks: int = 1,
              interval: float = 0.1) -> None:
        down, up = {
            "left": (0x0002, 0x0004),
            "right": (0x0008, 0x0010),
            "middle": (0x0020, 0x0040),
        }.get(button, (0x0002, 0x0004))
        self.set_cursor_pos(x, y)
        for i in range(clicks):
            self.user32.mouse_event(down, 0, 0, 0, 0)
            self.user32.mouse_event(up, 0, 0, 0, 0)
            if i < clicks - 1:
                time.sleep(interval)

    def scroll(self, clicks: int, x: Optional[int] = None,
               y: Optional[int] = None) -> None:
        if x is not None and y is not None:
            self.set_cursor_pos(x, y)
            time.sleep(0.05)
        self.user32.mouse_event(0x0800, 0, 0, int(clicks) * 120, 0)

    def mouse_button_state(self, button: str = "left") -> bool:
        vk = {"left": 0x01, "right": 0x02, "middle": 0x04}.get(button, 0x01)
        return bool(self.user32.GetAsyncKeyState(vk) & 0x8000)

    # ---------- 窗口 ----------
    def list_windows(self) -> list[tuple[int, str, Optional[str]]]:
        import win32gui
        import win32process
        import psutil
        result: list[tuple[int, str, Optional[str]]] = []
        hwnds: list[int] = []
        win32gui.EnumWindows(lambda h, _: hwnds.append(h), None)
        for hwnd in hwnds:
            if not win32gui.IsWindowVisible(hwnd):
                continue
            title = win32gui.GetWindowText(hwnd) or ""
            proc = None
            try:
                _, pid = win32process.GetWindowThreadProcessId(hwnd)
                proc = psutil.Process(pid).name()
            except Exception:
                pass
            result.append((hwnd, title, proc))
        return result

    def window_title(self, wid: int) -> str:
        import win32gui
        return win32gui.GetWindowText(wid)

    def is_window(self, wid: int) -> bool:
        import win32gui
        return bool(win32gui.IsWindow(wid) and win32gui.IsWindowVisible(wid))

    def is_frontmost(self, wid: int) -> bool:
        import win32gui
        try:
            # 最小化窗口即使 id 仍是前台也不算可用，交给 bring_to_front 执行 SW_RESTORE
            if win32gui.IsIconic(wid):
                return False
            return win32gui.GetForegroundWindow() == wid
        except Exception:
            return False

    def bring_to_front(self, wid: int) -> bool:
        import win32gui
        import win32con
        import win32process
        if self.is_frontmost(wid):
            return True
        win32gui.ShowWindow(wid, win32con.SW_RESTORE)
        try:
            self.user32.keybd_event(0x12, 0, 0, 0)
            self.user32.keybd_event(0x12, 0, 2, 0)
        except Exception:
            pass
        win32gui.SetForegroundWindow(wid)
        if win32gui.GetForegroundWindow() != wid:
            try:
                fg = win32gui.GetForegroundWindow()
                tid_fg = win32process.GetWindowThreadProcessId(fg)[0]
                tid_t = win32process.GetWindowThreadProcessId(wid)[0]
                win32process.AttachThreadInput(tid_fg, tid_t, True)
                win32gui.SetForegroundWindow(wid)
                win32process.AttachThreadInput(tid_fg, tid_t, False)
            except Exception:
                pass
        win32gui.ShowWindow(wid, win32con.SW_MAXIMIZE)
        time.sleep(0.5)
        return win32gui.GetForegroundWindow() == wid

    def get_window_rect(self, wid: int) -> tuple[int, int, int, int]:
        import win32gui
        return win32gui.GetWindowRect(wid)

    def get_foreground_window(self) -> int:
        import win32gui
        return win32gui.GetForegroundWindow()

    def find_window_by_title(self, title: str) -> Optional[int]:
        return self.user32.FindWindowW(None, title) or None

    def get_virtual_screen_origin(self) -> tuple[int, int]:
        import win32api
        import win32con
        return (
            win32api.GetSystemMetrics(win32con.SM_XVIRTUALSCREEN),
            win32api.GetSystemMetrics(win32con.SM_YVIRTUALSCREEN),
        )

    def get_window_scale(self, wid: int) -> float:
        # DPI-aware 进程坐标已是物理像素，无需缩放
        return 1.0

    def screen_size(self) -> tuple[int, int]:
        return self.user32.GetSystemMetrics(0), self.user32.GetSystemMetrics(1)

    def set_dpi_awareness(self) -> None:
        try:
            self.user32.SetProcessDpiAwarenessContext(self.ctypes.c_void_p(-4))
        except Exception:
            try:
                self.ctypes.windll.shcore.SetProcessDpiAwareness(2)
            except Exception:
                try:
                    self.user32.SetProcessDPIAware()
                except Exception:
                    pass

    # ---------- 地址栏 ----------
    def read_browser_url(self, wid: int) -> str:
        ps_script = r"""
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
$root = [System.Windows.Automation.AutomationElement]::FromHandle([IntPtr]%d)
$cond = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
    [System.Windows.Automation.ControlType]::Edit)
$edit = $root.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $cond)
if ($edit) {
    $vp = $null
    if ($edit.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$vp)) {
        Write-Output $vp.Current.Value
    }
}
""" % wid
        try:
            out = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
                capture_output=True, text=True, timeout=3,
                creationflags=0x08000000,
            )
            return (out.stdout or "").strip()
        except Exception:
            return ""

    # ---------- 截图 ----------
    def grab_screen(self, path: Optional[str] = None):
        from PIL import ImageGrab
        img = ImageGrab.grab(all_screens=True)
        if path:
            img.save(path)
        return img

    def grab_window(self, wid: int, path: Optional[str] = None):
        from PIL import ImageGrab
        l, t, r, b = self.get_window_rect(wid)
        vx, vy = self.get_virtual_screen_origin()
        img = ImageGrab.grab(bbox=(l - vx, t - vy, r - vx, b - vy), all_screens=True)
        if path:
            img.save(path)
        return img


# ====================================================================
# macOS 后端（Quartz + AppleScript + Pillow）
# ====================================================================

class _MacBackend:
    name = "macos"

    def __init__(self) -> None:
        import Quartz  # pyobjc-framework-Quartz
        self.Q = Quartz
        self._scale: Optional[float] = None
        self._scale_sig = None
        # CGWindowListCreateImage 在当前权限环境下会卡约 30s 再失败，失败后直接走 screencapture 兜底
        self._direct_capture_failed = False
        # 窗口 id → 所属进程 pid 缓存（前台判断用，避免每次枚举全部窗口）
        self._wid_pid_cache: dict[int, int] = {}

    # ---------- Retina 缩放 ----------
    def _display_signature(self):
        """当前显示器配置指纹（主屏 id + 逻辑尺寸/原点）。

        显示器一变（插拔外接屏、改缩放、合盖切换主屏），坐标系就整体变化，
        缓存的 scale 必须失效重算，否则点击坐标按旧比例换算 → 全部点偏。
        """
        try:
            main = self.Q.CGMainDisplayID()
            r = self.Q.CGDisplayBounds(main)
            return (int(main), round(r.size.width, 1), round(r.size.height, 1),
                    round(r.origin.x, 1), round(r.origin.y, 1))
        except Exception:
            return None

    def refresh_scale(self) -> float:
        """强制重算物理像素/逻辑点比例（显示器配置变化时调用）。"""
        self._scale = None
        return self.get_window_scale(0)

    def get_window_scale(self, wid: int) -> float:
        """返回物理像素 / 逻辑点的比例（Retina=2，普通屏=1）。

        用一个已知矩形对比 Quartz 的逻辑尺寸与 Pillow 截图的物理尺寸来推算，
        避免依赖 AppKit 的 backingScaleFactor（多屏时更稳）。
        带显示器配置指纹校验：配置变化自动重算，不会沿用旧比例。
        """
        sig = self._display_signature()
        if self._scale is not None and sig == self._scale_sig:
            return self._scale
        try:
            from PIL import ImageGrab
            main = self.Q.CGMainDisplayID()
            rect = self.Q.CGDisplayBounds(main)
            logical_w = int(rect.size.width)
            phys_w = ImageGrab.grab().width
            self._scale = round(phys_w / logical_w, 2) if logical_w else 1.0
        except Exception:
            self._scale = 1.0
        if self._scale <= 0:
            self._scale = 1.0
        self._scale_sig = sig
        return self._scale

    def _to_points(self, x: float, y: float) -> tuple[float, float]:
        s = self.get_window_scale(0)
        return x / s, y / s

    def _to_pixels(self, x: float, y: float) -> tuple[int, int]:
        s = self.get_window_scale(0)
        return int(round(x * s)), int(round(y * s))

    # ---------- 鼠标 ----------
    def cursor_pos(self) -> Optional[tuple[int, int]]:
        ev = self.Q.CGEventCreate(None)
        p = self.Q.CGEventGetLocation(ev)  # 逻辑点
        return self._to_pixels(p.x, p.y)

    def set_cursor_pos(self, x: int, y: int) -> None:
        px, py = self._to_points(x, y)
        self.Q.CGWarpMouseCursorPosition(self.Q.CGPointMake(px, py))

    def click(self, x: int, y: int, button: str = "left", clicks: int = 1,
              interval: float = 0.1) -> None:
        Q = self.Q
        px, py = self._to_points(x, y)
        down_map = {
            "left": Q.kCGEventLeftMouseDown,
            "right": Q.kCGEventRightMouseDown,
            "middle": Q.kCGEventOtherMouseDown,
        }
        up_map = {
            "left": Q.kCGEventLeftMouseUp,
            "right": Q.kCGEventRightMouseUp,
            "middle": Q.kCGEventOtherMouseUp,
        }
        btn_map = {
            "left": Q.kCGMouseButtonLeft,
            "right": Q.kCGMouseButtonRight,
            "middle": Q.kCGMouseButtonCenter,
        }
        down = down_map.get(button, Q.kCGEventLeftMouseDown)
        up = up_map.get(button, Q.kCGEventLeftMouseUp)
        btn = btn_map.get(button, Q.kCGMouseButtonLeft)
        self.set_cursor_pos(x, y)
        for i in range(clicks):
            Q.CGEventPost(Q.kCGHIDEventTap,
                          Q.CGEventCreateMouseEvent(None, down, (px, py), btn))
            Q.CGEventPost(Q.kCGHIDEventTap,
                          Q.CGEventCreateMouseEvent(None, up, (px, py), btn))
            if i < clicks - 1:
                time.sleep(interval)

    def scroll(self, clicks: int, x: Optional[int] = None,
               y: Optional[int] = None) -> None:
        Q = self.Q
        if x is not None and y is not None:
            self.set_cursor_pos(x, y)
            time.sleep(0.05)
        # 业务层按 Windows 语义计算：1 click = 120px（WHEEL_DELTA），
        # 这里的 120 指物理像素（截图/坐标空间的像素）。
        # kCGScrollEventUnitLine 的 1 line 在浏览器里只有约 16px，
        # 会导致 scroll_clicks=11 实际只滚过少量评论（用户反馈的问题），故用 pixel 单位。
        # 注意：CGEvent 的 pixel 单位是「逻辑点」，Retina 下 1 点 = 2 物理像素，
        # 因此必须除以 scale，否则滚动距离会翻倍（每轮跳过一整屏评论）。
        # 方向：正=向上，负=向下（业务层 scroll_down 传负数），语义一致。
        s = self.get_window_scale(0)
        target_px = int(clicks) * 120
        pixels = int(round(target_px / s)) if s and s > 1.0 else target_px
        ev = Q.CGEventCreateScrollWheelEvent(
            None, Q.kCGScrollEventUnitPixel, 1, pixels
        )
        Q.CGEventPost(Q.kCGHIDEventTap, ev)

    def mouse_button_state(self, button: str = "left") -> bool:
        Q = self.Q
        btn = {"left": Q.kCGMouseButtonLeft,
               "right": Q.kCGMouseButtonRight,
               "middle": Q.kCGMouseButtonCenter}.get(button, Q.kCGMouseButtonLeft)
        return bool(Q.CGEventSourceButtonState(
            Q.kCGEventSourceStateCombinedSessionState, btn
        ))

    # ---------- 窗口 ----------
    def _all_windows(self, include_all: bool = False) -> list[dict]:
        """枚举窗口。

        include_all=False（默认）：OnScreenOnly，仅当前 Space 可见窗口。
        include_all=True：OptionAll，包含其它 Space / 被遮挡 / 后台的窗口。

        抖音客户端窗口常处于后台或另一个 Space，用 OnScreenOnly 会漏掉，
        导致 find_douyin_window 误报「未找到窗口」，故抖音检测走 include_all。
        """
        Q = self.Q
        if include_all:
            opts = Q.kCGWindowListOptionAll
        else:
            opts = Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements
        info = Q.CGWindowListCopyWindowInfo(opts, Q.kCGNullWindowID)
        return list(info or [])

    def list_windows(self, include_all: bool = False) -> list[tuple[int, str, Optional[str]]]:
        result: list[tuple[int, str, Optional[str]]] = []
        for w in self._all_windows(include_all=include_all):
            owner = w.get("kCGWindowOwnerName") or ""
            title = w.get("kCGWindowName") or ""
            wid = int(w.get("kCGWindowNumber", 0))
            layer = int(w.get("kCGWindowLayer", 0))
            # 抖音桌面端窗口可能处于置顶/全屏层（layer=101），不能只认 layer==0，
            # 否则真窗口被过滤、只剩菜单栏占位等辅助窗 → 选中错误 hwnd。
            # 只排除系统级层（负数/极大值），保留常规应用层窗口。
            if not wid or layer < 0 or layer > 200:
                continue
            # OptionAll 会带出大量零尺寸/系统辅助窗口，过滤掉避免误匹配
            if include_all:
                b = w.get("kCGWindowBounds") or {}
                if float(b.get("Width", 0)) <= 1 or float(b.get("Height", 0)) <= 1:
                    continue
            result.append((wid, title, owner))
        return result

    def window_title(self, wid: int) -> str:
        for w_id, title, _ in self.list_windows():
            if w_id == wid:
                return title
        return ""

    def is_window(self, wid: int) -> bool:
        return any(w_id == wid for w_id, _, _ in self.list_windows())

    def is_frontmost(self, wid: int) -> bool:
        """目标窗口所属应用是否已是当前前台应用（NSWorkspace 查询，约 1ms，不走 osascript）。"""
        try:
            pid = self._wid_pid_cache.get(wid)
            if not pid:
                for include_all in (True, False):
                    for w in self._all_windows(include_all=include_all):
                        if int(w.get("kCGWindowNumber", 0)) == wid:
                            pid = int(w.get("kCGWindowOwnerPID", 0) or 0)
                            break
                    if pid:
                        break
                if not pid:
                    return False
                self._wid_pid_cache[wid] = pid
            from AppKit import NSWorkspace
            front = NSWorkspace.sharedWorkspace().frontmostApplication()
            return front is not None and int(front.processIdentifier()) == pid
        except Exception:
            return False

    def bring_to_front(self, wid: int) -> bool:
        if self.is_frontmost(wid):
            return True
        owner = ""
        pid = 0
        for include_all in (False, True):
            for w in self._all_windows(include_all=include_all):
                if int(w.get("kCGWindowNumber", 0)) == wid:
                    owner = w.get("kCGWindowOwnerName") or ""
                    pid = int(w.get("kCGWindowOwnerPID", 0) or 0)
                    break
            if pid:
                break
        if not pid:
            return False
        try:
            from AppKit import (
                NSApplicationActivateAllWindows,
                NSApplicationActivateIgnoringOtherApps,
                NSRunningApplication,
                NSWorkspace,
            )
            app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
            if app is None:
                return False
            ws = NSWorkspace.sharedWorkspace()
            opts = NSApplicationActivateIgnoringOtherApps | NSApplicationActivateAllWindows
            bundle_id = app.bundleIdentifier()
            # NSRunningApplication.activateWithOptions_ 从后台终端调用可能被 macOS 拒绝，
            # 改用 `open -b <Bundle ID>` 触发系统激活（不依赖 AppleScript 自动化权限），
            # 再短轮询确认真正切到目标应用；仍失败才退回 osascript。
            for attempt in range(2):
                try:
                    app.unhide()
                except Exception:
                    pass
                app.activateWithOptions_(opts)
                if self._wait_frontmost(ws, pid):
                    return True
                if attempt == 0:
                    cmd = (["open", "-b", bundle_id] if bundle_id
                           else (["open", "-a", owner] if owner else None))
                    if cmd:
                        try:
                            res = subprocess.run(
                                cmd, capture_output=True, text=True, timeout=2.0
                            )
                            if res is None:
                                logger.warning(
                                    "open 激活应用无返回(%s)：可能被当前沙箱/后台运行环境拦截", cmd
                                )
                            elif res.returncode != 0:
                                logger.warning(
                                    "open 激活应用返回失败(%s): rc=%s stderr=%s",
                                    cmd, res.returncode, res.stderr.strip(),
                                )
                        except Exception as e:
                            logger.warning("open 激活应用失败(%s): %s", cmd, e)
                        if self._wait_frontmost(ws, pid):
                            return True
                    # AppleScript 优先用 Bundle ID，避免中文应用名匹配不到
                    scripts = []
                    if bundle_id:
                        scripts.append(f'tell application id "{bundle_id}" to activate')
                    if owner:
                        scripts.append(f'tell application "{owner}" to activate')
                    for script in scripts:
                        try:
                            res = subprocess.run(
                                ["osascript", "-e", script],
                                capture_output=True, text=True, timeout=1.5,
                            )
                            if res is None:
                                logger.warning("AppleScript 激活无返回：可能被运行环境拦截")
                            elif res.returncode != 0:
                                logger.warning(
                                    "AppleScript 激活失败: rc=%s stderr=%s",
                                    res.returncode, res.stderr.strip(),
                                )
                        except Exception as e:
                            logger.warning("AppleScript 激活异常: %s", e)
                        if self._wait_frontmost(ws, pid):
                            return True
                    if self._wait_frontmost(ws, pid):
                        return True
            front = ws.frontmostApplication()
            logger.warning(
                "前置窗口失败(wid=%s, pid=%s)，当前前台=%s", wid, pid,
                front.localizedName() if front else None,
            )
            return False
        except Exception as e:
            logger.warning("前置窗口失败(wid=%s): %s", wid, e)
            return False

    @staticmethod
    def _wait_frontmost(ws, pid: int, tries: int = 4) -> bool:
        for _ in range(tries):
            front = ws.frontmostApplication()
            if front is not None and int(front.processIdentifier()) == pid:
                return True
            time.sleep(0.05)
        return False

    def get_window_rect(self, wid: int) -> tuple[int, int, int, int]:
        s = self.get_window_scale(0)
        # 先在可见窗口找，找不到再用全量列表（目标窗口可能在后台/其它 Space）
        for include_all in (False, True):
            for w in self._all_windows(include_all=include_all):
                if int(w.get("kCGWindowNumber", 0)) == wid:
                    b = w.get("kCGWindowBounds") or {}
                    # Quartz 坐标原点在显示坐标系左上，Y 向下，与 Win32 一致
                    x, y = float(b.get("X", 0)), float(b.get("Y", 0))
                    w_, h_ = float(b.get("Width", 0)), float(b.get("Height", 0))
                    return (*self._to_pixels(x, y),
                            *self._to_pixels(x + w_, y + h_))
        return 0, 0, 0, 0

    def get_foreground_window(self) -> int:
        for w_id, _, proc in self.list_windows():
            try:
                out = self._osascript(
                    f'tell application "System Events" to get frontmost of process "{proc}"'
                )
                if out.strip().lower() == "true":
                    return w_id
            except Exception:
                continue
        return 0

    def find_window_by_title(self, title: str) -> Optional[int]:
        for w_id, w_title, _ in self.list_windows():
            if w_id and title in w_title:
                return w_id
        return None

    def get_virtual_screen_origin(self) -> tuple[int, int]:
        # Quartz 逻辑坐标原点即虚拟屏左上角，转成物理像素
        err, ids, count = self.Q.CGGetOnlineDisplayList(16, None, None)
        if err == 0 and ids:
            lefts = [int(self.Q.CGDisplayBounds(d).origin.x) for d in ids[:count]]
            tops = [int(self.Q.CGDisplayBounds(d).origin.y) for d in ids[:count]]
            return self._to_pixels(min(lefts), min(tops))
        return 0, 0

    def screen_size(self) -> tuple[int, int]:
        from PIL import ImageGrab
        img = ImageGrab.grab()
        return img.width, img.height

    def set_dpi_awareness(self) -> None:
        return None  # macOS 无此概念

    # ---------- 地址栏 ----------
    def read_browser_url(self, wid: int) -> str:
        owner = ""
        for w_id, _, proc in self.list_windows():
            if w_id == wid:
                owner = proc
                break
        o = owner.lower()
        if "safari" in o:
            script = 'tell application "Safari" to get URL of front document'
        elif "chrome" in o:
            script = 'tell application "Google Chrome" to get URL of active tab of front window'
        elif "edge" in o:
            script = 'tell application "Microsoft Edge" to get URL of active tab of front window'
        elif "firefox" in o:
            script = 'tell application "Firefox" to get URL of active tab of front window'
        else:
            return ""
        try:
            return self._osascript(script).strip()
        except Exception:
            return ""

    # ---------- 截图 ----------
    @staticmethod
    def _is_all_black(img) -> bool:
        """判断截图是否整张纯黑（Quartz 无屏幕录制权限时会这样）。"""
        try:
            return all(mx == 0 for _, mx in img.convert("RGB").getextrema())
        except Exception:
            return False

    @staticmethod
    def _grab_screen_cli():
        """用系统 screencapture 抓全屏；Quartz/PIL 黑屏时兜底。"""
        from pathlib import Path
        from PIL import Image

        tmp = (Path(__file__).resolve().parents[2] / "data" / "screenshots"
               / "_cli_capture_tmp.png")
        tmp.parent.mkdir(parents=True, exist_ok=True)
        try:
            subprocess.run(
                ["screencapture", "-x", str(tmp)],
                check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20,
            )
            return Image.open(tmp).convert("RGB")
        except Exception:
            return None
        finally:
            try:
                tmp.unlink()
            except Exception:
                pass

    @staticmethod
    def _grab_window_cli(wid: int):
        """用系统 screencapture -l 按窗口 ID 抓图（不受遮挡/前台窗口影响）。"""
        from pathlib import Path
        from PIL import Image

        tmp = (Path(__file__).resolve().parents[2] / "data" / "screenshots"
               / f"_cli_window_{wid}.png")
        tmp.parent.mkdir(parents=True, exist_ok=True)
        try:
            for attempt in range(2):
                try:
                    subprocess.run(
                        ["screencapture", "-o", "-l", str(wid), "-x", str(tmp)],
                        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20,
                    )
                    return Image.open(tmp).convert("RGB")
                except Exception:
                    if attempt == 1:
                        return None
                    time.sleep(0.3)
            return None
        finally:
            try:
                tmp.unlink()
            except Exception:
                pass

    def grab_screen(self, path: Optional[str] = None):
        from PIL import ImageGrab
        img = ImageGrab.grab()  # macOS 返回主屏物理像素
        if self._is_all_black(img):
            cli = self._grab_screen_cli()
            if cli is not None:
                img = cli
        if path:
            img.save(path)
        return img

    def grab_screen_all(self, path: Optional[str] = None):
        """截整个虚拟屏（多屏拼接），返回 (PIL.Image 物理像素, origin_x, origin_y)。"""
        from PIL import Image
        Q = self.Q
        err, ids, count = Q.CGGetOnlineDisplayList(16, None, None)
        if err != 0 or not ids:
            img = self.grab_screen(path)
            return img, 0, 0

        displays = [(did, Q.CGDisplayBounds(did)) for did in ids[:count]]
        left = min(self._to_pixels(int(r.origin.x), 0)[0] for _, r in displays)
        top = min(self._to_pixels(0, int(r.origin.y))[1] for _, r in displays)
        right = max(self._to_pixels(int(r.origin.x + r.size.width), 0)[0]
                    for _, r in displays)
        bottom = max(self._to_pixels(0, int(r.origin.y + r.size.height))[1]
                     for _, r in displays)

        canvas = Image.new("RGB", (right - left, bottom - top), (0, 0, 0))
        # 优先用系统 screencapture（约 0.2s）。本机 CGDisplayCreateImage 无屏幕录制权限时
        # 会阻塞约 5 秒才返回空，不能作为首选，仅在 CLI 失败时兜底。
        cli = self._grab_screen_cli()
        if cli is not None and not self._is_all_black(cli):
            if cli.size == canvas.size:
                canvas = cli
            else:
                canvas.paste(cli, (-left, -top))
        else:
            for did, rect in displays:
                cg_img = Q.CGDisplayCreateImage(did)
                if cg_img is None:
                    continue
                try:
                    import io
                    from AppKit import NSBitmapImageRep
                    rep = NSBitmapImageRep.alloc().initWithCGImage_(cg_img)
                    data = rep.representationUsingType_properties_(4, None)
                    import Foundation
                    raw = bytes(data.bytes().tobytes() if hasattr(data, "bytes") else data)
                    tile = Image.open(io.BytesIO(raw)).convert("RGB")
                    px, py = self._to_pixels(int(rect.origin.x), int(rect.origin.y))
                    canvas.paste(tile, (px - left, py - top))
                except Exception:
                    continue
        if path:
            canvas.save(path)
        return canvas, left, top

    def grab_window(self, wid: int, path: Optional[str] = None):
        l, t, r, b = self.get_window_rect(wid)
        full, vx, vy = self.grab_screen_all()
        img = full.crop((l - vx, t - vy, r - vx, b - vy))
        if path:
            img.save(path)
        return img

    def grab_window_direct(self, wid: int, path: Optional[str] = None):
        """按窗口 ID 直接截取该窗口自身内容（不受遮挡影响）。

        直接让 screencapture -l 输出到目标路径（避免再经 PIL 解码 + 重新 PNG 编码），
        失败（窗口最小化/不在当前 Space）才回退屏幕区域裁剪。
        """
        import os

        from PIL import Image

        if path:
            for attempt in range(2):
                try:
                    subprocess.run(
                        ["screencapture", "-o", "-l", str(wid), "-x", str(path)],
                        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20,
                    )
                    img = Image.open(path)
                    if not self._is_all_black(img):
                        return img
                    break
                except Exception:
                    if attempt == 0:
                        time.sleep(0.15)
            try:
                os.unlink(path)
            except Exception:
                pass
            logger.warning("screencapture -l 失败(wid=%s)，回退屏幕区域裁剪", wid)
            return self.grab_window(wid, path)
        cli = self._grab_window_cli(wid)
        if cli is not None and not self._is_all_black(cli):
            return cli
        logger.warning("screencapture -l 失败(wid=%s)，回退屏幕区域裁剪", wid)
        return self.grab_window(wid, path)

    @staticmethod
    def _osascript(script: str) -> str:
        out = subprocess.run(
            ["osascript", "-e", script], capture_output=True, text=True, timeout=10
        )
        if out.returncode != 0:
            raise RuntimeError(out.stderr.strip() or "osascript failed")
        return out.stdout.strip()


# ====================================================================
# 单例与统一接口（业务层只调用这一层）
# ====================================================================

_backend = None


def get_backend():
    global _backend
    if _backend is None:
        _backend = _Win32Backend() if IS_WINDOWS else _MacBackend()
    return _backend


def platform_name() -> str:
    return get_backend().name


# ---------- 窗口 ----------

def list_windows(include_all: bool = False) -> list[tuple[int, str, Optional[str]]]:
    return get_backend().list_windows(include_all=include_all)


def list_all_windows() -> list[tuple[int, str, Optional[str]]]:
    """列出全部窗口（含其它 Space / 后台 / 被遮挡），用于跨 Space 查找目标应用。"""
    backend = get_backend()
    if IS_WINDOWS:
        return backend.list_windows()  # Win32 EnumWindows 本就枚举所有顶层窗口
    return backend.list_windows(include_all=True)


def window_title(wid: int) -> str:
    return get_backend().window_title(wid)


def is_window(wid: int) -> bool:
    return get_backend().is_window(wid)


def bring_to_front(wid: int) -> bool:
    return get_backend().bring_to_front(wid)


def is_frontmost(wid: int) -> bool:
    """目标窗口所属应用是否已是当前前台应用（轻量查询，不触发激活）。"""
    fn = getattr(get_backend(), "is_frontmost", None)
    return bool(fn(wid)) if fn else False


def get_window_rect(wid: int) -> tuple[int, int, int, int]:
    return get_backend().get_window_rect(wid)


def get_foreground_window() -> int:
    return get_backend().get_foreground_window()


def find_window_by_title(title: str) -> Optional[int]:
    return get_backend().find_window_by_title(title)


def get_virtual_screen_origin() -> tuple[int, int]:
    return get_backend().get_virtual_screen_origin()


def get_window_scale(wid: int) -> float:
    return get_backend().get_window_scale(wid)


def refresh_scale() -> float:
    """显示器配置变化后强制重算物理像素/逻辑点比例。"""
    backend = get_backend()
    fn = getattr(backend, "refresh_scale", None)
    return fn() if fn else backend.get_window_scale(0)


def screen_size() -> tuple[int, int]:
    return get_backend().screen_size()


def set_dpi_awareness() -> None:
    get_backend().set_dpi_awareness()


# ---------- 鼠标 ----------

def cursor_pos() -> Optional[tuple[int, int]]:
    return get_backend().cursor_pos()


def set_cursor_pos(x: int, y: int) -> None:
    get_backend().set_cursor_pos(x, y)


def click(x: int, y: int, button: str = "left", clicks: int = 1,
          interval: float = 0.1) -> None:
    get_backend().click(x, y, button=button, clicks=clicks, interval=interval)


def scroll(clicks: int, x: Optional[int] = None, y: Optional[int] = None) -> None:
    get_backend().scroll(clicks, x=x, y=y)


def mouse_button_state(button: str = "left") -> bool:
    return get_backend().mouse_button_state(button)


def wait_for_click(timeout: float = 30.0) -> Optional[tuple[int, int]]:
    """阻塞等待一次左键点击，返回点击瞬间的物理像素坐标（校准用）。"""
    b = get_backend()
    deadline = time.time() + timeout
    while time.time() < deadline and b.mouse_button_state("left"):
        time.sleep(0.02)
    while time.time() < deadline:
        if b.mouse_button_state("left"):
            pos = b.cursor_pos()
            while time.time() < deadline and b.mouse_button_state("left"):
                time.sleep(0.02)
            return pos
        time.sleep(0.02)
    return None


# ---------- 地址栏 ----------

def read_browser_url(wid: int) -> str:
    return get_backend().read_browser_url(wid)


# ---------- 截图 ----------

def grab_screen(path: Optional[str] = None):
    return get_backend().grab_screen(path)


def grab_screen_all(path: Optional[str] = None):
    """返回 (全虚拟屏 PIL.Image 物理像素, origin_x, origin_y)。"""
    backend = get_backend()
    if IS_MAC:
        return backend.grab_screen_all(path)
    return backend.grab_screen(path), 0, 0


def grab_window(wid: int, path: Optional[str] = None):
    return get_backend().grab_window(wid, path)


def grab_window_direct(wid: int, path: Optional[str] = None):
    """按窗口 ID 直接截取窗口自身内容（macOS 上不受遮挡/不同 Space 影响）"""
    backend = get_backend()
    fn = getattr(backend, "grab_window_direct", None)
    if fn:
        return fn(wid, path)
    return backend.grab_window(wid, path)
