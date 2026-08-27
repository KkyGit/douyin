"""pyautogui 操作封装

职责：
- 封装所有屏幕自动化操作（点击/滚动/输入/按键）
- 通过 dry_run 标志控制是否真实执行：
    - dry_run=True  : 仅记录日志 + time.sleep，不调用 pyautogui 真实操作
    - dry_run=False : 真实调用 pyautogui 操作屏幕

对应方案第十二节「点击沟通/滚动翻页」环节。
"""
from __future__ import annotations

import ctypes
import time
from typing import Optional

import pyautogui

from app.utils.logger import get_logger, get_trace_logger

logger = get_logger(__name__)
# 鼠标操作埋点（独立 action_trace.log，排查坐标计算 bug 用）
trace = get_trace_logger("action-trace")


def _cursor_pos() -> tuple[int, int] | None:
    """读取当前真实鼠标位置（埋点用：验证点击是否落在目标坐标上）"""
    import ctypes.wintypes
    pt = ctypes.wintypes.POINT()
    if _user32.GetCursorPos(ctypes.byref(pt)):
        return pt.x, pt.y
    return None


def _trace_op(op: str, target: tuple[int, int] | None = None,
              desc: str = "", **extra: object) -> None:
    """写一条操作埋点：操作 + 目标坐标 + 实际鼠标位置 + 偏差

    actual/delta 是排查坐标 bug 的关键：点击后真实鼠标位置与目标
    的偏差 >2px 说明有别的东西抢了鼠标或 SetCursorPos 失败
    （历史案例：点击落空/漂移的唯一直接证据）
    """
    actual = _cursor_pos()
    parts = [op]
    if target is not None:
        parts.append(f"target=({target[0]},{target[1]})")
    parts.append(f"actual=({actual[0]},{actual[1]})" if actual else "actual=NA")
    if target is not None and actual is not None:
        parts.append(f"delta=({actual[0]-target[0]},{actual[1]-target[1]})")
    if extra:
        parts.append(" ".join(f"{k}={v}" for k, v in extra.items()))
    if desc:
        parts.append(f"desc={desc}")
    trace.info(" ".join(parts))

# pyautogui 安全设置：关闭 FAILSAFE（多屏环境下角落会误触发），降低 PAUSE
pyautogui.FAILSAFE = False
pyautogui.PAUSE = 0.1

# Win32 mouse_event 常量
_MOUSEEVENTF_MOVE = 0x0001
_MOUSEEVENTF_LEFTDOWN = 0x0002
_MOUSEEVENTF_LEFTUP = 0x0004
_MOUSEEVENTF_RIGHTDOWN = 0x0008
_MOUSEEVENTF_RIGHTUP = 0x0010
_MOUSEEVENTF_MIDDLEDOWN = 0x0020
_MOUSEEVENTF_MIDDLEUP = 0x0040
_MOUSEEVENTF_WHEEL = 0x0800

_user32 = ctypes.windll.user32


def _win32_click(x: int, y: int, button: str = "left", clicks: int = 1,
                 interval: float = 0.1) -> None:
    """多屏兼容的点击：用 SetCursorPos + mouse_event 绕过 pyautogui 坐标转换

    瞬移到目标后等 0.2s 再按下：让页面 hover 状态稳定、上层弹窗
    关闭动画完成，避免点击被未就绪的浮层吞掉（实测投递后弹窗残留
    1 秒内点击下一卡片会落空 → 误点上一职位「继续沟通」→ 跳 chat）

    按下前守卫：0.2s 等待期间鼠标若被用户/其他程序拖离目标
    （历史案例：用户点停止后手在鼠标上，点击被拖走 delta 175px
    → 假投递），SetCursorPos 拉回后再按下。
    """
    _user32.SetCursorPos(int(x), int(y))
    time.sleep(0.2)
    # 按下前守卫：等待期间鼠标被拖走则拉回（拉回到按下之间无 sleep，窗口极小）
    pos = _cursor_pos()
    if pos and (abs(pos[0] - int(x)) > 5 or abs(pos[1] - int(y)) > 5):
        _user32.SetCursorPos(int(x), int(y))

    if button == "left":
        down, up = _MOUSEEVENTF_LEFTDOWN, _MOUSEEVENTF_LEFTUP
    elif button == "right":
        down, up = _MOUSEEVENTF_RIGHTDOWN, _MOUSEEVENTF_RIGHTUP
    else:
        down, up = _MOUSEEVENTF_MIDDLEDOWN, _MOUSEEVENTF_MIDDLEUP

    for i in range(clicks):
        _user32.mouse_event(down, 0, 0, 0, 0)
        _user32.mouse_event(up, 0, 0, 0, 0)
        if i < clicks - 1:
            time.sleep(interval)


def _win32_move_to(x: int, y: int) -> None:
    """多屏兼容的鼠标移动：SetCursorPos 瞬移（无动画轨迹）

    瞬移一次 SetCursorPos 不产生中间轨迹坐标，鼠标不会"经过"沿途元素，
    也就不会触发沿途下拉菜单等组件的 hover 悬停；
    之前的动画插值移动会被浏览器逐点识别为经过，触发悬停下拉导致误点。
    """
    _user32.SetCursorPos(int(x), int(y))

# dry_run 模式下模拟操作耗时（秒）
_DRY_RUN_OP_DELAY = 0.5
# dry_run 模式下输入文本的模拟耗时（秒/10字符）
_DRY_RUN_TYPE_DELAY = 0.3


class ActionExecutor:
    """pyautogui 操作执行器（支持 dry_run）"""

    def __init__(self, dry_run: bool = False) -> None:
        self.dry_run: bool = bool(dry_run)
        # 操作计数（用于审计）
        self.click_count: int = 0
        self.scroll_count: int = 0
        self.type_count: int = 0
        self.key_count: int = 0

    # ----------------- 点击 -----------------

    def click(self, x: int, y: int, button: str = "left", clicks: int = 1,
              interval: float = 0.1, description: str = "") -> bool:
        """在 (x, y) 点击

        Args:
            x, y: 屏幕坐标
            button: left / right / middle
            clicks: 点击次数（1=单击, 2=双击）
            interval: 多次点击之间的间隔
            description: 操作描述（便于日志审计）

        Returns:
            True 表示操作已"执行"（dry_run 也算执行）
        """
        desc = description or f"click({x},{y},{button},x{clicks})"
        if self.dry_run:
            logger.info("[DRY-RUN] 点击: %s", desc)
            _trace_op("CLICK_DRYRUN", (int(x), int(y)), desc, button=button, clicks=clicks)
            time.sleep(_DRY_RUN_OP_DELAY)
            self.click_count += clicks
            return True

        try:
            _win32_click(x, y, button=button, clicks=clicks, interval=interval)
            # 落点校验：点击后被拖走（用户手在鼠标上/其他程序抢）
            # delta>30px 判定点击无效，自动重试一次
            final_pos = _cursor_pos()
            drifted = final_pos and (
                abs(final_pos[0] - int(x)) > 30 or abs(final_pos[1] - int(y)) > 30
            )
            if drifted:
                logger.warning(
                    "点击落点漂移 %s: 目标(%d,%d) 实际(%d,%d)，重试",
                    desc, int(x), int(y), final_pos[0], final_pos[1],
                )
                _trace_op("CLICK_DRIFT", (int(x), int(y)), desc,
                          actual_pos=final_pos, button=button, clicks=clicks)
                _win32_click(x, y, button=button, clicks=clicks, interval=interval)
                final_pos = _cursor_pos()
                drifted = final_pos and (
                    abs(final_pos[0] - int(x)) > 30 or abs(final_pos[1] - int(y)) > 30
                )
                if drifted:
                    logger.error("点击重试后仍漂移 %s: 实际(%d,%d)，判定失败",
                                 desc, final_pos[0], final_pos[1])
                    _trace_op("CLICK_FAIL", (int(x), int(y)), desc,
                              actual_pos=final_pos, reason="drift_after_retry")
                    return False
            logger.info("点击: %s", desc)
            _trace_op("CLICK", (int(x), int(y)), desc, button=button, clicks=clicks)
            self.click_count += clicks
            return True
        except Exception as e:
            logger.error("点击失败 %s: %s", desc, e)
            _trace_op("CLICK_FAIL", (int(x), int(y)), desc, error=e)
            return False

    def double_click(self, x: int, y: int, description: str = "") -> bool:
        """双击"""
        return self.click(x, y, clicks=2, description=description or "double_click")

    def right_click(self, x: int, y: int, description: str = "") -> bool:
        """右键点击"""
        return self.click(x, y, button="right", description=description or "right_click")

    # ----------------- 移动 -----------------

    def move_to(self, x: int, y: int, description: str = "") -> bool:
        """移动鼠标到 (x, y)（瞬移，无动画，不触发沿途元素悬停）"""
        desc = description or f"move_to({x},{y})"
        if self.dry_run:
            logger.info("[DRY-RUN] 移动: %s", desc)
            _trace_op("MOVE_DRYRUN", (int(x), int(y)), desc)
            time.sleep(_DRY_RUN_OP_DELAY)
            return True
        try:
            _win32_move_to(x, y)
            logger.info("移动: %s", desc)
            _trace_op("MOVE", (int(x), int(y)), desc)
            return True
        except Exception as e:
            logger.error("移动失败 %s: %s", desc, e)
            _trace_op("MOVE_FAIL", (int(x), int(y)), desc, error=e)
            return False

    # ----------------- 滚动 -----------------

    def scroll(self, clicks: int, x: Optional[int] = None, y: Optional[int] = None,
               description: str = "") -> bool:
        """滚动鼠标滚轮

        Args:
            clicks: 正数向上滚动，负数向下滚动
            x, y: 滚动位置（None 则在当前位置）
            description: 操作描述

        Returns:
            True 表示操作已"执行"
        """
        desc = description or f"scroll({clicks},x={x},y={y})"
        if self.dry_run:
            logger.info("[DRY-RUN] 滚动: %s", desc)
            _trace_op("SCROLL_DRYRUN", None, desc, clicks=clicks)
            time.sleep(_DRY_RUN_OP_DELAY)
            self.scroll_count += abs(clicks)
            return True

        try:
            # 多屏兼容：先移动到目标位置，再用 win32 mouse_event 滚动
            if x is not None and y is not None:
                _win32_move_to(int(x), int(y))
                time.sleep(0.05)
            # mouse_event 的 dwData: 正=向上, 负=向下, WHEEL_DELTA=120
            wheel_delta = int(clicks) * 120
            _user32.mouse_event(_MOUSEEVENTF_WHEEL, 0, 0, wheel_delta, 0)
            logger.info("滚动: %s", desc)
            _trace_op(
                "SCROLL", (int(x), int(y)) if x is not None and y is not None else None,
                desc, clicks=clicks,
            )
            self.scroll_count += abs(clicks)
            return True
        except Exception as e:
            logger.error("滚动失败 %s: %s", desc, e)
            _trace_op("SCROLL_FAIL", None, desc, clicks=clicks, error=e)
            return False

    def scroll_down(self, clicks: int = 3, description: str = "") -> bool:
        """向下滚动（clicks 为正数，自动取负）"""
        return self.scroll(-abs(clicks), description=description or "scroll_down")

    def scroll_up(self, clicks: int = 3, description: str = "") -> bool:
        """向上滚动"""
        return self.scroll(abs(clicks), description=description or "scroll_up")

    # ----------------- 输入文本 -----------------

    def type_text(self, text: str, interval: float = 0.05,
                  description: str = "") -> bool:
        """输入文本（typing）

        Args:
            text: 要输入的文本
            interval: 每个字符间隔
            description: 操作描述

        Returns:
            True 表示操作已"执行"
        """
        if not text:
            return True
        desc = description or f"type({text[:20]}{'...' if len(text) > 20 else ''})"
        if self.dry_run:
            logger.info("[DRY-RUN] 输入: %s", desc)
            # 模拟输入耗时（每 10 字符 0.3 秒）
            time.sleep(_DRY_RUN_TYPE_DELAY * max(1, len(text) // 10))
            self.type_count += len(text)
            return True

        try:
            pyautogui.typewrite(text, interval=interval)
            logger.info("输入: %s", desc)
            self.type_count += len(text)
            return True
        except Exception as e:
            logger.error("输入失败 %s: %s", desc, e)
            return False

    def type_chinese(self, text: str, description: str = "") -> bool:
        """输入中文文本（使用剪贴板粘贴，因 pyautogui.typewrite 不支持中文）

        依赖 pyperclip 库；dry_run 模式下不实际写剪贴板。
        """
        if not text:
            return True
        desc = description or f"type_chinese({text[:20]}{'...' if len(text) > 20 else ''})"
        if self.dry_run:
            logger.info("[DRY-RUN] 中文输入: %s", desc)
            time.sleep(_DRY_RUN_TYPE_DELAY * max(1, len(text) // 10))
            self.type_count += len(text)
            return True

        try:
            import pyperclip
            pyperclip.copy(text)
            # Ctrl+V 粘贴
            pyautogui.hotkey("ctrl", "v")
            logger.info("中文输入: %s", desc)
            self.type_count += len(text)
            return True
        except Exception as e:
            logger.error("中文输入失败 %s: %s", desc, e)
            return False

    # ----------------- 按键 -----------------

    def press_key(self, key: str, presses: int = 1, interval: float = 0.1,
                  description: str = "") -> bool:
        """按下并释放按键

        Args:
            key: 按键名（如 'enter', 'esc', 'space', 'tab', 'f5'）
            presses: 按几次
            interval: 多次按之间的间隔
            description: 操作描述
        """
        desc = description or f"press({key},x{presses})"
        if self.dry_run:
            logger.info("[DRY-RUN] 按键: %s", desc)
            time.sleep(_DRY_RUN_OP_DELAY)
            self.key_count += presses
            return True

        try:
            pyautogui.press(key, presses=presses, interval=interval)
            logger.info("按键: %s", desc)
            self.key_count += presses
            return True
        except Exception as e:
            logger.error("按键失败 %s: %s", desc, e)
            return False

    def hotkey(self, *keys: str, description: str = "") -> bool:
        """组合键（如 hotkey('ctrl', 'c')）"""
        desc = description or f"hotkey({'+'.join(keys)})"
        if self.dry_run:
            logger.info("[DRY-RUN] 组合键: %s", desc)
            time.sleep(_DRY_RUN_OP_DELAY)
            self.key_count += len(keys)
            return True

        try:
            pyautogui.hotkey(*keys)
            logger.info("组合键: %s", desc)
            self.key_count += len(keys)
            return True
        except Exception as e:
            logger.error("组合键失败 %s: %s", desc, e)
            return False

    # ----------------- 等待 -----------------

    def wait(self, seconds: float, description: str = "") -> None:
        """等待指定秒数（dry_run 也真实等待，但缩短为 1/3）"""
        actual = seconds if not self.dry_run else max(0.1, seconds / 3)
        desc = description or f"wait({seconds}s)"
        logger.info(("[DRY-RUN] " if self.dry_run else "") + f"等待: {desc} (实际 {actual:.2f}s)")
        time.sleep(actual)

    # ----------------- 统计 -----------------

    def stats(self) -> dict:
        """返回操作统计"""
        return {
            "dry_run": self.dry_run,
            "click_count": self.click_count,
            "scroll_count": self.scroll_count,
            "type_count": self.type_count,
            "key_count": self.key_count,
        }


# ----------------- 全局单例工厂 -----------------

_default_action: Optional[ActionExecutor] = None
_default_action_dry_run: bool = False


def get_default_action() -> ActionExecutor:
    """获取全局默认 ActionExecutor 单例"""
    global _default_action
    if _default_action is None:
        _default_action = ActionExecutor(dry_run=_default_action_dry_run)
    return _default_action


def set_default_action_dry_run(dry_run: bool) -> None:
    """设置全局 dry_run 标志并重置单例"""
    global _default_action, _default_action_dry_run
    _default_action_dry_run = bool(dry_run)
    _default_action = None


def reset_default_action() -> None:
    """重置全局单例"""
    global _default_action
    _default_action = None
