"""浏览器控制

职责：
- 查找 Boss 直聘浏览器窗口（Edge / Chrome）
- 将窗口前置并最大化
- 截取窗口区域或全屏截图，保存到 data/ 目录

依赖：pywin32 (win32gui/win32con/win32process) + pyautogui + Pillow
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Optional

import pyautogui
from PIL import ImageGrab

from app.utils.logger import get_logger
from app.utils.paths import get_data_dir

logger = get_logger(__name__)

# Boss 直聘窗口标题关键词（窗口标题通常包含 "Boss直聘" 或 "zhipin"）
# 注意：不使用单独的 "Boss"，否则会误匹配 IDE 窗口标题中的 "boss_auto"
_BOSS_TITLE_KEYWORDS = ("Boss直聘", "zhipin", "直聘")

# 主流浏览器进程名（小写匹配）
_BROWSER_PROCESSES = ("msedge", "chrome", "firefox", "edge")


class BrowserController:
    """Boss 直聘浏览器窗口控制器"""

    def __init__(self) -> None:
        self._cached_hwnd: Optional[int] = None
        # 缓存的坐标缩放因子（任务开始时动态计算，适配不同电脑/DPI）
        # scale = 截图尺寸 / 窗口矩形尺寸
        # scale ≈ 1.0 表示 DPI-aware，截图坐标直接用
        # scale > 1.0 表示非 DPI-aware，截图坐标需除以 scale
        self._calibrated_scale: Optional[float] = None
        # 缓存的按钮屏幕绝对坐标（校准一次，后续直接用 + 随机偏移点击）
        # 避免每次投递都调用 OCR/VLM 定位按钮
        self._cached_communicate_btn: Optional[tuple[int, int]] = None  # 「立即沟通」
        self._cached_stay_btn: Optional[tuple[int, int]] = None          # 「留在此页」
        self._cached_card_start: Optional[tuple[int, int]] = None        # 职位卡片起点
        self._cached_card_height: Optional[int] = None                   # 卡片高度（像素）
        self._cached_scroll_x: Optional[int] = None                      # 滚动时鼠标 X 坐标（左侧列表区域）
        self._cached_source_switch_btn: Optional[tuple[int, int]] = None # 「求职意向」Tab（职位来源切换）

    # ----------------- 窗口查找 -----------------

    @staticmethod
    def _is_browser_window(hwnd: int) -> bool:
        """检查窗口是否属于浏览器进程（防止误匹配 IDE 等窗口）"""
        try:
            import win32process
            import psutil
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            name = psutil.Process(pid).name().lower()
            return any(b in name for b in _BROWSER_PROCESSES)
        except Exception:
            return True  # 无法检测时放行（兜底）

    def find_boss_window(self) -> Optional[int]:
        """查找 Boss 直聘窗口句柄

        优先复用已缓存的 hwnd（只要窗口仍可见），
        否则枚举所有可见顶层窗口，匹配标题关键词 "直聘"，
        并校验窗口所属进程是否为浏览器。
        """
        try:
            import win32gui
        except ImportError:
            logger.warning("win32gui 不可用，无法查找窗口")
            return None

        # 1. 先尝试复用缓存的 hwnd
        if self._cached_hwnd:
            try:
                if win32gui.IsWindow(self._cached_hwnd) and win32gui.IsWindowVisible(self._cached_hwnd):
                    return self._cached_hwnd
            except Exception:
                pass
            self._cached_hwnd = None

        # 2. 枚举所有窗口，只匹配 "直聘" 关键词
        matched: list[int] = []

        def _enum_handler(hwnd: int, _):
            if not win32gui.IsWindowVisible(hwnd):
                return
            title = win32gui.GetWindowText(hwnd)
            if not title:
                return
            if "直聘" in title.lower():
                if self._is_browser_window(hwnd):
                    matched.append(hwnd)

        try:
            win32gui.EnumWindows(_enum_handler, None)
        except Exception as e:
            logger.error("EnumWindows 失败: %s", e)
            return None

        if not matched:
            # 3. 兜底：找任意浏览器窗口
            browser_only: list[int] = []

            def _enum_browser(hwnd: int, _):
                if not win32gui.IsWindowVisible(hwnd):
                    return
                title = win32gui.GetWindowText(hwnd)
                if title and self._is_browser_window(hwnd):
                    browser_only.append(hwnd)

            try:
                win32gui.EnumWindows(_enum_browser, None)
            except Exception:
                pass
            if browser_only:
                matched = browser_only
                logger.warning("标题未匹配「直聘」，兜底使用浏览器窗口: %s",
                               win32gui.GetWindowText(matched[0]))

        if not matched:
            return None

        self._cached_hwnd = matched[0]
        return matched[0]

    def get_window_title(self) -> Optional[str]:
        """获取当前 Boss 窗口标题"""
        hwnd = self.find_boss_window()
        if not hwnd:
            return None
        try:
            import win32gui
            return win32gui.GetWindowText(hwnd)
        except Exception:
            return None

    # ----------------- 窗口控制 -----------------

    def bring_to_front(self) -> bool:
        """将 Boss 窗口前置并最大化

        Windows 限制 SetForegroundWindow 只能由当前前台窗口的线程调用，
        因此先发送 Alt 键解锁前台限制，再用 AttachThreadInput 兜底。
        """
        hwnd = self.find_boss_window()
        if not hwnd:
            logger.warning("未找到 Boss 窗口，无法前置")
            return False

        try:
            import win32gui
            import win32con
            import ctypes

            # 恢复窗口（如果最小化）
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)

            # 技巧1：发送 Alt 键解锁前台窗口限制
            _user32 = ctypes.windll.user32
            _user32.keybd_event(0x12, 0, 0, 0)       # Alt down
            _user32.keybd_event(0x12, 0, 0x0002, 0)  # Alt up
            try:
                win32gui.SetForegroundWindow(hwnd)
            except Exception:
                # 技巧2：AttachThreadInput 绕过前台限制
                try:
                    import win32process
                    fg = win32gui.GetForegroundWindow()
                    tid_fg = win32process.GetWindowThreadProcessId(fg)[0]
                    tid_target = win32process.GetWindowThreadProcessId(hwnd)[0]
                    if tid_fg != tid_target:
                        win32process.AttachThreadInput(tid_fg, tid_target, True)
                        win32gui.SetForegroundWindow(hwnd)
                        win32process.AttachThreadInput(tid_fg, tid_target, False)
                except Exception as e2:
                    logger.warning("AttachThreadInput 前置失败: %s", e2)

            # 最大化
            win32gui.ShowWindow(hwnd, win32con.SW_MAXIMIZE)
            time.sleep(0.5)  # 等待窗口动画完成

            # 校准坐标缩放因子（任务开始时动态计算，适配不同电脑/DPI）
            # 必须在窗口最大化后校准，确保截图尺寸与窗口矩形一致
            self.calibrate_scale()

            # 校验是否成功前置
            if win32gui.GetForegroundWindow() == hwnd:
                logger.info("Boss 窗口已前置并最大化")
                return True
            logger.warning("Boss 窗口前置校验失败（可能被系统拦截），继续尝试")
            return True  # 仍返回 True，让后续流程继续（截图可能仍可用）
        except Exception as e:
            logger.error("前置 Boss 窗口失败: %s", e)
            return False

    def navigate_to_jobs(self) -> bool:
        """导航到 Boss 直聘「职位」推荐页（用 webbrowser.open，可能开新标签）"""
        import webbrowser

        url = "https://www.zhipin.com/web/geek/jobs"
        try:
            ok = webbrowser.open(url)
            if not ok:
                logger.error("打开职位页失败：webbrowser.open 返回 False")
                return False
            time.sleep(3)  # 等待页面加载
            logger.info("已导航到 Boss 直聘职位推荐页")
            return True
        except Exception as e:
            logger.error("导航到职位页失败: %s", e)
            return False

    def ensure_on_jobs_page(self, vlm, action, max_retries: int = 3) -> bool:
        """确保当前在职位推荐页（页面主体显示职位列表）

        流程（用户要求：进 Boss 直聘第一件事检查在哪个页面）：
        1. 截图 → VLM detect_nav_state 检测当前页面
        2. has_job_list=True → 已在职位页，返回 True
        3. 否则点击导航栏「职位」tab → 等待 SPA 路由切换 → 重新检测
        4. 点击 tab 多次失败 → 用 Ctrl+L + URL + Enter 在当前标签页导航（不开新标签）
        5. 最后再检测一次确认

        注意：不依赖 nav_jobs_active 判断（VLM 对绿色选中状态判断不准），
        以 has_job_list（页面主体有职位卡片）作为到达职位页的唯一标准。

        Args:
            vlm: VLMEngine 实例（用于页面检测）
            action: ActionExecutor 实例（用于点击）
            max_retries: 点击导航栏 tab 的最大重试次数

        Returns:
            True 表示已确认在职位推荐页（has_job_list=True）
        """
        for attempt in range(1, max_retries + 1):
            logger.info("确认职位页面 (第 %d/%d 次)", attempt, max_retries)
            shot = self.take_window_screenshot(filename=f"nav_check_{attempt}.png")
            if not shot:
                logger.warning("截图失败，等待后重试")
                time.sleep(1)
                continue

            state = vlm.detect_nav_state(shot)
            if "error" in state:
                logger.warning("VLM 检测导航状态失败: %s", state.get("error"))
                time.sleep(1)
                continue

            page = state.get("current_page", "unknown")
            active = state.get("nav_jobs_active")
            has_list = state.get("has_job_list")
            logger.info(
                "页面状态: page=%s, nav_jobs_active=%s, has_job_list=%s",
                page, active, has_list,
            )

            # 以 has_job_list 为唯一标准（VLM 对 nav_jobs_active 判断不准）
            if has_list:
                logger.info("已在职位推荐页（页面主体有职位列表）")
                return True

            # 不在职位页 → 点击导航栏「职位」tab
            nav_btn = state.get("nav_jobs_button")
            clicked = False
            if nav_btn and isinstance(nav_btn, list) and len(nav_btn) == 2:
                sx, sy = int(nav_btn[0]), int(nav_btn[1])
                x, y = self.screenshot_to_screen(sx, sy)
                logger.info(
                    "点击导航栏「职位」tab: shot=(%d,%d) -> screen=(%d,%d)",
                    sx, sy, x, y,
                )
                action.click(x, y, description="点击导航栏职位tab")
                clicked = True
                time.sleep(2.5)
                continue

            # 兜底：find_button 找「职位」
            logger.warning("detect_nav_state 未返回 nav_jobs_button，用 find_button 兜底")
            btn = vlm.find_button(shot, "职位")
            if btn.get("found") and btn.get("button_center"):
                sx, sy = int(btn["button_center"][0]), int(btn["button_center"][1])
                x, y = self.screenshot_to_screen(sx, sy)
                action.click(x, y, description="find_button兜底点击职位tab")
                clicked = True
                time.sleep(2.5)
                continue

            if not clicked:
                logger.warning("未找到导航栏「职位」tab")
                time.sleep(1)

        # 点击 tab 多次失败 → 用 Ctrl+L + URL + Enter 在当前标签页导航（不开新标签）
        logger.warning("点击导航栏 %d 次未成功，改用地址栏导航（当前标签页）", max_retries)
        if self._navigate_via_address_bar(action):
            time.sleep(3)
            # 导航后再次检测确认
            shot = self.take_window_screenshot(filename="nav_check_final.png")
            if shot:
                state = vlm.detect_nav_state(shot)
                has_list = state.get("has_job_list")
                logger.info("地址栏导航后: page=%s, has_job_list=%s",
                            state.get("current_page"), has_list)
                if has_list:
                    logger.info("地址栏导航成功，已在职位推荐页")
                    return True

        logger.error("经过多次尝试仍未到达职位推荐页")
        return False

    def _navigate_via_address_bar(self, action, url: str = "https://www.zhipin.com/web/geek/jobs") -> bool:
        """用 Ctrl+L + 剪贴板粘贴 URL + Enter 在当前标签页导航（不开新标签）

        关键：必须用剪贴板粘贴而不是 typewrite 逐字符输入——
        中文输入法激活时，逐字符输入的字母会被拦截进 IME 组合框，
        此时回车只是"提交输入法组合"而非跳转，导致输入了地址但页面不变。
        剪贴板粘贴不经过 IME，回车可正常触发跳转。
        回车后读取地址栏 URL 校验是否真的跳转，未跳转则补按回车重试。
        """
        try:
            action.hotkey("ctrl", "l", description="聚焦地址栏")
            time.sleep(0.4)
            # 先按 Esc 取消 IME 组合态/搜索建议下拉（防止粘贴或回车被吞）
            action.press_key("esc", description="取消IME组合/搜索建议")
            time.sleep(0.1)
            action.hotkey("ctrl", "a", description="全选地址栏")
            time.sleep(0.1)
            # 剪贴板粘贴 URL（规避中文输入法拦截逐字符输入）
            try:
                import pyperclip
                pyperclip.copy(url)
                action.hotkey("ctrl", "v", description="粘贴职位页URL")
            except Exception as paste_err:
                logger.warning("剪贴板粘贴失败(%s)，降级逐字符输入", paste_err)
                action.type_text(url, description="输入职位页URL")
            time.sleep(0.3)
            action.press_key("enter", description="导航到职位页")
            time.sleep(1.5)

            # 校验是否真的跳转：回车可能被 IME 残留组合态吞掉，补按一次
            current = self.get_browser_url()
            if current and url not in current:
                logger.warning(
                    "首次回车未跳转（当前URL=%s），补按回车重试", current[:80],
                )
                action.press_key("enter", description="补按回车（首次未跳转）")
                time.sleep(1.5)

            logger.info(
                "已通过地址栏导航到职位推荐页: %s (当前URL=%s)",
                url, (self.get_browser_url() or "(读取失败)")[:80],
            )
            return True
        except Exception as e:
            logger.error("地址栏导航失败: %s", e)
            return False

    def get_window_rect(self) -> Optional[tuple[int, int, int, int]]:
        """获取 Boss 窗口的 (left, top, right, bottom)"""
        hwnd = self.find_boss_window()
        if not hwnd:
            return None
        try:
            import win32gui
            return win32gui.GetWindowRect(hwnd)
        except Exception:
            return None

    def get_browser_url(self) -> str:
        """通过 UIAutomation 读取浏览器地址栏 URL（PowerShell 调用 .NET）

        比 VLM 截图检测快很多（约 0.5 秒 vs 5-6 秒），且准确。
        用于检测点击「立即沟通」后是否跳转到 chat 页面。

        Returns:
            地址栏 URL 字符串，失败返回空字符串
        """
        hwnd = self._cached_hwnd or self.find_boss_window()
        if not hwnd:
            logger.warning("读取 URL 失败：未找到浏览器窗口")
            return ""
        try:
            import subprocess
            # PowerShell 调用 .NET UIAutomation 读取地址栏 Edit 控件的 Value
            # 用 ValuePattern.Current.Value 而非 GetCurrentPropertyValue（后者在 Value 为 null 时抛异常）
            ps_script = (
                "Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes;"
                f"$ae=[System.Windows.Automation.AutomationElement]::FromHandle([IntPtr]{hwnd});"
                "$cond=New-Object System.Windows.Automation.PropertyCondition("
                "[System.Windows.Automation.AutomationElement]::ControlTypeProperty,"
                "[System.Windows.Automation.ControlType]::Edit);"
                "$edit=$ae.FindFirst("
                "[System.Windows.Automation.TreeScope]::Descendants,$cond);"
                "if($edit){$p=$null;"
                "if($edit.TryGetCurrentPattern("
                "[System.Windows.Automation.ValuePattern]::Pattern,[ref]$p))"
                "{$p.Current.Value}else{''}}else{''}"
            )
            result = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
                capture_output=True, text=True, timeout=3,
                creationflags=0x08000000,  # CREATE_NO_WINDOW，避免弹出黑框
            )
            url = result.stdout.strip()
            if url:
                logger.info("浏览器 URL: %s", url)
            return url
        except Exception as e:
            logger.warning("读取浏览器 URL 失败: %s", e)
            return ""

    def is_on_chat_page(self) -> bool:
        """检测当前是否在 chat 页面（通过 URL 判断，不依赖 VLM）

        Boss 直聘点击「立即沟通」后：
        - 新职位 → 弹出「留在此页」弹窗，URL 不变（仍为 /web/geek/jobs）
        - 已沟通过职位 → 直接跳转 chat 页面，URL 变为 /web/geek/chat 或类似
        """
        url = self.get_browser_url()
        if not url:
            return False
        # chat 页面的 URL 包含 /chat 或 /web/geek/recommend
        return "/chat" in url or "/web/geek/recommend" in url

    def calibrate_scale(self) -> float:
        """动态计算坐标缩放因子并缓存（任务开始时调用一次）

        原理：对比「截图实际尺寸」与「GetWindowRect 窗口尺寸」
        - 截取窗口截图，得到截图尺寸 (sw, sh)
        - GetWindowRect 得到窗口尺寸 (rw, rh) = (right-left, bottom-top)
        - scale = sw / rw（截图像素 / 窗口矩形像素）
        - scale ≈ 1.0 → 进程 DPI-aware，截图和窗口矩形都是物理像素，无需校正
        - scale > 1.0 → 进程非 DPI-aware，窗口矩形是逻辑坐标，截图是物理像素
          截图坐标需除以 scale 转为逻辑坐标，才能与 SetCursorPos 配合

        这种方式不依赖系统 DPI 设置，通过实际截图校准，适配不同电脑。
        """
        if self._calibrated_scale is not None:
            return self._calibrated_scale

        try:
            rect = self.get_window_rect()
            if not rect:
                logger.warning("校准失败：未找到窗口矩形，scale 默认 1.0")
                self._calibrated_scale = 1.0
                return 1.0

            rw = rect[2] - rect[0]
            rh = rect[3] - rect[1]

            # 截取窗口截图获取实际像素尺寸
            import win32api
            import win32con
            vs_left = win32api.GetSystemMetrics(win32con.SM_XVIRTUALSCREEN)
            vs_top = win32api.GetSystemMetrics(win32con.SM_YVIRTUALSCREEN)
            full = ImageGrab.grab(all_screens=True)
            cropped = full.crop((rect[0] - vs_left, rect[1] - vs_top,
                                 rect[2] - vs_left, rect[3] - vs_top))
            sw, sh = cropped.size

            # 计算缩放因子（取 x/y 平均值，通常一致）
            scale_x = sw / rw if rw > 0 else 1.0
            scale_y = sh / rh if rh > 0 else 1.0
            scale = (scale_x + scale_y) / 2.0

            logger.info(
                "坐标校准: 窗口矩形 %dx%d, 截图 %dx%d -> scale=%.3f (x=%.3f, y=%.3f)",
                rw, rh, sw, sh, scale, scale_x, scale_y,
            )

            # 容差 0.02，接近 1.0 就当 1.0
            if abs(scale - 1.0) < 0.02:
                scale = 1.0
                logger.info("scale ≈ 1.0，进程 DPI-aware，坐标直接用")
            else:
                logger.warning(
                    "scale=%.3f ≠ 1.0，截图坐标需除以 scale 校正", scale
                )

            self._calibrated_scale = scale
            return scale
        except Exception as e:
            logger.warning("校准异常，scale 默认 1.0: %s", e)
            self._calibrated_scale = 1.0
            return 1.0

    def screenshot_to_screen(self, sx: int, sy: int) -> tuple[int, int]:
        """将截图内坐标转为屏幕坐标（使用校准的缩放因子）

        使用 calibrate_scale() 在任务开始时动态计算的缩放因子，
        适配不同电脑的 DPI 设置。
        """
        rect = self.get_window_rect()
        if not rect:
            return sx, sy

        # 使用缓存的校准缩放因子（任务开始时计算）
        scale = self._calibrated_scale or 1.0
        if abs(scale - 1.0) > 0.02:
            adj_sx = int(sx / scale)
            adj_sy = int(sy / scale)
        else:
            adj_sx, adj_sy = sx, sy
        screen_x = rect[0] + adj_sx
        screen_y = rect[1] + adj_sy
        logger.info(
            "坐标转换: shot=(%d,%d) -> screen=(%d,%d) | rect=%s | scale=%.3f | adj=(%d,%d)",
            sx, sy, screen_x, screen_y, rect, scale, adj_sx, adj_sy,
        )
        return screen_x, screen_y

    def calibrate_buttons(self, vlm, ocr, action) -> dict:
        """校准「立即沟通」和「留在此页」按钮的屏幕绝对坐标并缓存

        用户方案：任务开始时校准一次，后续直接用缓存坐标 + 5像素随机偏移点击，
        避免每次投递都调用 OCR/VLM。

        流程：
        1. 导航到职位列表页（地址栏输入 URL）
        2. VLM 识别第一个职位卡片 → 点击进入详情页
        3. 截图，四分屏幕右上角找「立即沟通」→ 转屏幕坐标 → 缓存
        4. 点击「立即沟通」→ 弹出卡片
        5. 截图，中心区域找「留在此页」→ 转屏幕坐标 → 缓存
        6. 点击「留在此页」关闭弹窗

        Args:
            vlm: VLMEngine 实例
            ocr: OCREngine 实例
            action: ActionExecutor 实例

        Returns:
            {"communicate_btn": (x, y), "stay_btn": (x, y), "success": bool}
        """
        import random

        logger.info("===== 开始校准按钮坐标 =====")

        # 1. 导航到职位列表页
        logger.info("导航到职位列表页")
        if not self._navigate_via_address_bar(action, url="https://www.zhipin.com/web/geek/jobs"):
            logger.error("导航失败，无法校准按钮")
            return {"success": False, "error": "导航失败"}
        time.sleep(3)  # 等待页面加载

        # 2. VLM 识别第一个职位卡片
        shot = self.take_window_screenshot(filename="calibrate_jobs.png")
        if not shot:
            logger.error("校准截图失败")
            return {"success": False, "error": "截图失败"}

        jobs_result = vlm.recognize_jobs(shot)
        jobs = jobs_result.get("jobs", [])
        if not jobs:
            logger.error("未识别到职位卡片，无法校准")
            return {"success": False, "error": "未识别到职位卡片"}

        # 点击第一个职位卡片进入详情页
        first_job = jobs[0]
        card_center = first_job.get("card_center")
        if not card_center or len(card_center) != 2:
            logger.error("职位卡片无 card_center: %s", first_job)
            return {"success": False, "error": "卡片坐标缺失"}

        card_sx, card_sy = int(card_center[0]), int(card_center[1])
        card_x, card_y = self.screenshot_to_screen(card_sx, card_sy)
        logger.info(
            "点击第一个职位卡片: %s/%s shot=(%d,%d) -> screen=(%d,%d)",
            first_job.get("company", "?"), first_job.get("title", "?"),
            card_sx, card_sy, card_x, card_y,
        )
        action.click(card_x, card_y, description="校准-点击职位卡片")
        time.sleep(1.5)  # 等待详情页加载

        # 3. 四分屏幕右上角找「立即沟通」
        detail_shot = self.take_window_screenshot(filename="calibrate_detail.png")
        if not detail_shot:
            logger.error("详情页截图失败")
            return {"success": False, "error": "详情页截图失败"}

        # 右上角四分之一区域: (0.5, 0, 1.0, 0.5)
        comm_result = vlm.find_button_accurate(
            detail_shot, "立即沟通",
            ocr_engine=ocr,
            crop_ratio=(0.5, 0.0, 1.0, 0.5),
            fallback_to_center=False,
        )
        if not comm_result.get("found") or not comm_result.get("button_center"):
            logger.error("未在右上角找到「立即沟通」按钮")
            return {"success": False, "error": "未找到立即沟通按钮"}

        comm_sx = int(comm_result["button_center"][0])
        comm_sy = int(comm_result["button_center"][1])
        comm_x, comm_y = self.screenshot_to_screen(comm_sx, comm_sy)
        self._cached_communicate_btn = (comm_x, comm_y)
        logger.info(
            "✓ 「立即沟通」坐标已缓存: shot=(%d,%d) -> screen=(%d,%d) source=%s",
            comm_sx, comm_sy, comm_x, comm_y, comm_result.get("source"),
        )

        # 4. 点击「立即沟通」→ 弹出卡片
        action.click(comm_x, comm_y, description="校准-点击立即沟通")
        time.sleep(1.5)  # 等待弹窗加载

        # 5. 中心区域找「留在此页」
        popup_shot = self.take_window_screenshot(filename="calibrate_popup.png")
        if not popup_shot:
            logger.error("弹窗截图失败")
            return {"success": False, "error": "弹窗截图失败"}

        # 中心区域: (0.2, 0.3, 0.8, 0.8) 覆盖弹窗按钮可能的位置
        stay_result = vlm.find_button_accurate(
            popup_shot, "留在此页",
            ocr_engine=ocr,
            crop_ratio=(0.2, 0.3, 0.8, 0.8),
            fallback_to_center=False,
        )
        if not stay_result.get("found") or not stay_result.get("button_center"):
            logger.error("未在中心区域找到「留在此页」按钮")
            return {"success": False, "error": "未找到留在此页按钮"}

        stay_sx = int(stay_result["button_center"][0])
        stay_sy = int(stay_result["button_center"][1])
        stay_x, stay_y = self.screenshot_to_screen(stay_sx, stay_sy)
        self._cached_stay_btn = (stay_x, stay_y)
        logger.info(
            "✓ 「留在此页」坐标已缓存: shot=(%d,%d) -> screen=(%d,%d) source=%s",
            stay_sx, stay_sy, stay_x, stay_y, stay_result.get("source"),
        )

        # 6. 点击「留在此页」关闭弹窗
        action.click(stay_x, stay_y, description="校准-点击留在此页")
        time.sleep(0.8)

        logger.info(
            "===== 按钮坐标校准完成: 立即沟通=(%d,%d), 留在此页=(%d,%d) =====",
            comm_x, comm_y, stay_x, stay_y,
        )
        return {
            "success": True,
            "communicate_btn": (comm_x, comm_y),
            "stay_btn": (stay_x, stay_y),
        }

    def click_cached_button(self, action, button_type: str, description: str = "") -> bool:
        """用缓存的坐标点击按钮（+5像素随机偏移），避免 OCR/VLM 调用

        Args:
            action: ActionExecutor 实例
            button_type: "communicate" 或 "stay"
            description: 日志描述

        Returns:
            True 表示点击成功，False 表示无缓存坐标
        """
        import random

        if button_type == "communicate":
            cached = self._cached_communicate_btn
        elif button_type == "stay":
            cached = self._cached_stay_btn
        else:
            logger.error("未知按钮类型: %s", button_type)
            return False

        if not cached:
            logger.warning("无缓存坐标: %s", button_type)
            return False

        # 随机偏移模拟人工点击：左右±5（按钮横向宽），上下±2（按钮纵向窄，避免出界）
        x = cached[0] + random.randint(-5, 5)
        y = cached[1] + random.randint(-2, 2)
        action.click(x, y, description=description or f"缓存点击-{button_type}")
        return True

    def load_button_coords(self) -> dict:
        """从 config/button_coords.yaml 加载手动校准的按钮坐标

        用户第一次运行 calibrate.py 手动点击三个位置，坐标保存到配置文件。
        后续投递自动加载，无需 OCR/VLM 定位按钮。

        Returns:
            {"success": bool, "communicate_btn": (x,y), "stay_btn": (x,y), "card_start": (x,y)}
        """
        try:
            import yaml
            from app.utils.paths import get_config_dir

            config_path = Path(get_config_dir()) / "button_coords.yaml"
            if not config_path.exists():
                logger.info("未找到 button_coords.yaml，需运行 calibrate.py 手动校准")
                return {"success": False, "reason": "no_config"}

            with open(config_path, "r", encoding="utf-8") as f:
                config = yaml.safe_load(f)

            comm = config.get("communicate_btn")
            stay = config.get("stay_btn")
            card = config.get("card_start")

            if comm and len(comm) == 2:
                self._cached_communicate_btn = (int(comm[0]), int(comm[1]))
                logger.info("已加载「立即沟通」坐标: %s", self._cached_communicate_btn)
            if stay and len(stay) == 2:
                self._cached_stay_btn = (int(stay[0]), int(stay[1]))
                logger.info("已加载「留在此页」坐标: %s", self._cached_stay_btn)
            if card and len(card) == 2:
                self._cached_card_start = (int(card[0]), int(card[1]))
                logger.info("已加载「职位卡片起点」坐标: %s", self._cached_card_start)

            height = config.get("card_height")
            if height and isinstance(height, int) and height > 0:
                self._cached_card_height = int(height)
                logger.info("已加载「卡片高度」: %d 像素", self._cached_card_height)

            scroll_x = config.get("scroll_x")
            if scroll_x and isinstance(scroll_x, int) and scroll_x > 0:
                self._cached_scroll_x = int(scroll_x)
                logger.info("已加载「滚动位置 X」: %d", self._cached_scroll_x)

            source_btn = config.get("source_switch_btn")
            if source_btn and len(source_btn) == 2:
                self._cached_source_switch_btn = (int(source_btn[0]), int(source_btn[1]))
                logger.info("已加载「职位来源切换」坐标: %s", self._cached_source_switch_btn)

            has_both = self._cached_communicate_btn and self._cached_stay_btn
            return {
                "success": bool(has_both),
                "communicate_btn": self._cached_communicate_btn,
                "stay_btn": self._cached_stay_btn,
                "card_start": self._cached_card_start,
                "card_height": self._cached_card_height,
                "scroll_x": self._cached_scroll_x,
                "source_switch_btn": self._cached_source_switch_btn,
            }
        except Exception as e:
            logger.warning("加载 button_coords.yaml 失败: %s", e)
            return {"success": False, "reason": str(e)}

    @staticmethod
    def _get_dpi_scale() -> float:
        """获取系统 DPI 缩放因子（96 DPI = 1.0）。仅用于参考，实际用 calibrate_scale。

        .. deprecated:: 改用 calibrate_scale() 动态校准
        """
        try:
            import win32api

            hdc = win32api.GetDC(0)
            dpi = win32api.GetDeviceCaps(hdc, 88)  # LOGPIXELSX
            win32api.ReleaseDC(0, hdc)
            return dpi / 96.0 if dpi else 1.0
        except Exception:
            return 1.0

    # ----------------- 截图 -----------------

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

        # ImageGrab 支持多屏，pyautogui.screenshot() 只截主屏
        img = ImageGrab.grab(all_screens=True)
        img.save(str(shot_path))
        logger.info("截图已保存: %s", shot_path)
        return str(shot_path)

    def take_window_screenshot(self, filename: Optional[str] = None) -> Optional[str]:
        """仅截取 Boss 窗口区域（支持多屏，若找不到窗口则降级为全屏）"""
        rect = self.get_window_rect()
        if not rect:
            logger.warning("未找到窗口区域，降级为全屏截图")
            return self.take_screenshot(filename)

        if filename is None:
            filename = f"screenshot_{int(time.time())}.png"
        shot_dir = get_data_dir() / "screenshots"
        shot_dir.mkdir(parents=True, exist_ok=True)
        shot_path = shot_dir / filename

        left, top, right, bottom = rect
        # 多屏环境下窗口可能在副屏（坐标为负或超出主屏范围）
        # ImageGrab.grab(all_screens=True) 截取整个虚拟屏幕，再用虚拟屏偏移裁剪
        try:
            import win32api
            import win32con
            vs_left = win32api.GetSystemMetrics(win32con.SM_XVIRTUALSCREEN)
            vs_top = win32api.GetSystemMetrics(win32con.SM_YVIRTUALSCREEN)
        except Exception:
            vs_left, vs_top = 0, 0

        full = ImageGrab.grab(all_screens=True)
        cropped = full.crop((left - vs_left, top - vs_top, right - vs_left, bottom - vs_top))
        cropped.save(str(shot_path))
        logger.info("窗口截图已保存: %s (%dx%d)", shot_path, right - left, bottom - top)
        return str(shot_path)

    def take_list_screenshot(
        self,
        filename: Optional[str] = None,
        list_ratio: tuple[float, float, float, float] = (0.0, 0.07, 0.5, 1.0),
    ) -> Optional[str]:
        """截取左侧职位列表区域（用于轻量识别，减少 VLM 输入量）

        Boss 直聘网页布局：左侧为职位卡片列表（约占宽度 50%），右侧为详情。
        只截取左侧列表区域 + 跳过顶部导航栏，可显著减小图片体积，提升 VLM 识别速度。

        Args:
            filename: 保存文件名（None 自动生成）
            list_ratio: 裁剪比例 (left, top, right, bottom)，相对窗口截图
                        默认 (0, 0.07, 0.5, 1.0) = 左侧 50%，顶部 7% 以下（跳过导航栏）

        Returns:
            裁剪后的图片路径，失败返回 None
        """
        # 先取窗口截图
        full_path = self.take_window_screenshot(filename)
        if not full_path:
            return None

        if filename is None:
            filename = f"screenshot_{int(time.time())}.png"
        list_filename = filename.replace(".png", "_list.png")
        list_path = get_data_dir() / "screenshots" / list_filename

        try:
            from PIL import Image
            img = Image.open(full_path)
            w, h = img.size
            crop_box = (
                int(w * list_ratio[0]),
                int(h * list_ratio[1]),
                int(w * list_ratio[2]),
                int(h * list_ratio[3]),
            )
            cropped = img.crop(crop_box)
            cropped.save(str(list_path))
            logger.info(
                "列表区域截图: 原图 %dx%d -> 裁剪 %s (%dx%d)",
                w, h, crop_box, crop_box[2] - crop_box[0], crop_box[3] - crop_box[1],
            )
            return str(list_path)
        except Exception as e:
            logger.warning("列表区域裁剪失败，降级全图: %s", e)
            return full_path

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

    重置后下次 get_default_browser() 会创建新实例，
    calibrate_scale() 会重新计算缩放因子。
    """
    global _default_browser
    _default_browser = None
