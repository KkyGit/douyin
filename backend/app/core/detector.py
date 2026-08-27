"""页面状态检测器

职责：
- 通过截图 + VLM 识别页面状态
- 检测以下异常情况（**不点击**，只识别）：
    - 上限弹窗（今日沟通次数已达上限）
    - 验证码弹窗（人机验证）
    - 异常状态（登录失效 / 页面错误等）
- 同时复用 VLM 的职位识别结果中的 page_state 字段

依赖：VLMEngine + BrowserController

对应方案第十二节「页面状态检测」分支。
"""
from __future__ import annotations

from typing import Any

from app.core.browser import BrowserController
from app.core.vlm import VLMEngine
from app.utils.logger import get_logger

logger = get_logger(__name__)


# 页面状态枚举
PAGE_STATE_NORMAL = "normal"
PAGE_STATE_LIMIT = "limit_popup"  # 上限弹窗
PAGE_STATE_CAPTCHA = "captcha"    # 验证码
PAGE_STATE_LOGIN_EXPIRED = "login_expired"  # 登录失效
PAGE_STATE_UNKNOWN = "unknown"


class StateDetector:
    """页面状态检测器（不点击）"""

    def __init__(self, vlm: VLMEngine, browser: BrowserController):
        self.vlm = vlm
        self.browser = browser

    # ----------------- 主入口 -----------------

    def detect(self, screenshot_path: str | None = None) -> dict[str, Any]:
        """检测当前页面状态

        Args:
            screenshot_path: 已有截图路径；None 则自动截图

        Returns:
            {
              "page_state": "normal|limit_popup|captcha|login_expired|unknown",
              "has_limit_popup": bool,
              "has_captcha": bool,
              "has_anomaly": bool,           # 任一异常
              "should_stop": bool,           # 是否应停止投递
              "stop_reason": str | None,     # 停止原因
              "screenshot_path": str | None,
              "vlm_mode": str,
              "error": str | None,           # VLM 调用失败时的错误
            }
        """
        result: dict[str, Any] = {
            "page_state": PAGE_STATE_UNKNOWN,
            "has_limit_popup": False,
            "has_captcha": False,
            "has_anomaly": False,
            "should_stop": False,
            "stop_reason": None,
            "screenshot_path": None,
            "vlm_mode": self.vlm.mode,
            "error": None,
        }

        # Step 1: 截图（若未提供）
        if screenshot_path is None:
            try:
                screenshot_path = self.browser.take_screenshot()
            except Exception as e:
                result["error"] = f"截图失败: {e}"
                result["has_anomaly"] = True
                result["should_stop"] = True
                result["stop_reason"] = "screenshot_failed"
                logger.error("状态检测截图失败: %s", e)
                return result
        result["screenshot_path"] = screenshot_path

        # Step 2: VLM 禁用模式 → 无法检测，返回 unknown
        if self.vlm.mode == "disabled":
            result["page_state"] = PAGE_STATE_UNKNOWN
            result["error"] = "VLM disabled"
            logger.debug("VLM 已禁用，无法检测页面状态")
            return result

        # Step 3: 调用 VLM 识别
        try:
            vlm_result = self.vlm.recognize_jobs(screenshot_path)
        except Exception as e:
            result["error"] = f"VLM 调用异常: {e}"
            result["has_anomaly"] = True
            logger.error("状态检测 VLM 异常: %s", e)
            return result

        if "error" in vlm_result:
            result["error"] = vlm_result["error"]
            logger.warning("状态检测 VLM 失败: %s", vlm_result["error"])
            return result

        # Step 4: 解析结果
        page_state = vlm_result.get("page_state", PAGE_STATE_UNKNOWN)
        result["page_state"] = page_state
        result["has_limit_popup"] = bool(vlm_result.get("has_limit_popup", False))
        result["has_captcha"] = bool(vlm_result.get("has_captcha", False))

        # 显式判定 page_state → 标志位
        if page_state == PAGE_STATE_LIMIT:
            result["has_limit_popup"] = True
        elif page_state == PAGE_STATE_CAPTCHA:
            result["has_captcha"] = True
        elif page_state == PAGE_STATE_LOGIN_EXPIRED:
            result["has_anomaly"] = True

        # 综合判断异常
        result["has_anomaly"] = (
            result["has_anomaly"]
            or result["has_limit_popup"]
            or result["has_captcha"]
        )

        # 判断是否应停止
        if result["has_limit_popup"]:
            result["should_stop"] = True
            result["stop_reason"] = "daily_limit_reached"
        elif result["has_captcha"]:
            result["should_stop"] = True
            result["stop_reason"] = "captcha_required"
        elif page_state == PAGE_STATE_LOGIN_EXPIRED:
            result["should_stop"] = True
            result["stop_reason"] = "login_expired"

        logger.info(
            "状态检测: page_state=%s, limit=%s, captcha=%s, stop=%s(%s)",
            page_state, result["has_limit_popup"], result["has_captcha"],
            result["should_stop"], result["stop_reason"],
        )
        return result

    # ----------------- 便捷 -----------------

    def quick_check(self) -> tuple[bool, str | None]:
        """快速检测：返回 (should_stop, stop_reason)

        用于主循环中作为「是否继续」的快捷判断。
        """
        result = self.detect()
        return result["should_stop"], result["stop_reason"]


# ----------------- 全局工厂 -----------------

_default_detector: StateDetector | None = None


def get_default_detector() -> StateDetector:
    """全局单例（基于默认 VLM + Browser）"""
    global _default_detector
    if _default_detector is None:
        from app.core.browser import get_default_browser
        from app.core.vlm import get_default_engine
        _default_detector = StateDetector(get_default_engine(), get_default_browser())
    return _default_detector


def reset_default_detector() -> None:
    """重置单例（配置变更后调用）"""
    global _default_detector
    _default_detector = None
