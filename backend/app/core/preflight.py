"""投递前置检测引擎

启动投递任务前执行，验证：
1. 浏览器进程是否运行
2. Boss 直聘窗口是否打开
3. （VLM 启用时）页面登录状态 / 简历上传 / 投递方向

对应方案第九节。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.core.browser import BrowserController
from app.core.vlm import VLMEngine
from app.utils.logger import get_logger

logger = get_logger(__name__)


class PreflightChecker:
    """投递前置检测引擎"""

    def __init__(self, vlm: VLMEngine, browser: BrowserController):
        self.vlm = vlm
        self.browser = browser

    # ----------------- 主入口 -----------------

    def run_all(self) -> dict[str, Any]:
        """执行全部前置检测，返回结果字典

        无论通过与否，都会返回完整结构，由调用方根据 errors 长度判定。
        """
        results: dict[str, Any] = {
            "passed": False,
            "checked_at": datetime.now().isoformat(timespec="seconds"),
            "vlm_mode": self.vlm.mode,
            "browser_running": False,
            "on_boss_page": False,
            "logged_in": None,
            "resume_uploaded": None,
            "resume_completeness": "unknown",
            "has_direction": None,
            "window_title": None,
            "screenshot_path": None,
            "errors": [],
            "warnings": [],
        }

        # Step 1: 浏览器进程检测
        results["browser_running"] = self.browser.is_browser_running()
        if not results["browser_running"]:
            results["errors"].append("未检测到浏览器进程（Edge/Chrome），请先打开浏览器")
            results["passed"] = False
            self._log_to_db(results)
            return results

        # Step 2: Boss 直聘窗口检测
        hwnd = self.browser.find_boss_window()
        results["on_boss_page"] = hwnd is not None
        if not results["on_boss_page"]:
            results["errors"].append("未找到 Boss 直聘页面，请先打开 https://www.zhipin.com")
            results["passed"] = False
            self._log_to_db(results)
            return results

        results["window_title"] = self.browser.get_window_title()

        # 前置窗口（确保截图是 Boss 页面而非其他窗口）
        self.browser.bring_to_front()

        # Step 3: 截图
        try:
            shot_path = self.browser.take_window_screenshot()
            results["screenshot_path"] = shot_path
        except Exception as e:
            results["errors"].append(f"截图失败: {e}")
            results["passed"] = False
            self._log_to_db(results)
            return results

        # Step 4: VLM 分析页面状态（disabled 模式跳过）
        if self.vlm.mode == "disabled":
            results["warnings"].append("VLM 已禁用，无法自动检测登录/简历/方向，请手动确认")
            results["logged_in"] = None
            results["resume_uploaded"] = None
            results["has_direction"] = None
            # 禁用模式下只检查浏览器和窗口，通过即可启动
            results["passed"] = True
            self._log_to_db(results)
            return results

        analysis = self.vlm.check_preflight(shot_path)
        if "error" in analysis:
            results["warnings"].append(f"VLM 分析失败: {analysis['error']}，建议检查模型配置")
            # VLM 失败时不阻塞，只警告
            results["passed"] = True
            self._log_to_db(results)
            return results

        results["logged_in"] = analysis.get("logged_in")
        results["resume_uploaded"] = analysis.get("resume_uploaded")
        results["resume_completeness"] = analysis.get("resume_completeness", "unknown")
        results["has_direction"] = analysis.get("has_search_direction")

        if results["logged_in"] is False:
            # 降级为警告：VLM 对登录状态的识别不够准确
            results["warnings"].append("VLM 未检测到登录状态，请确认已登录 Boss 直聘")
        if results["resume_uploaded"] is False:
            # 降级为警告：VLM 从职位页截图无法可靠识别简历状态
            results["warnings"].append("未检测到简历上传，请确认已在「我的简历」上传简历")
        if results["has_direction"] is False:
            # 降级为警告：worker 启动时会自动 navigate_to_jobs()
            results["warnings"].append("未检测到投递方向，启动后将自动导航到职位推荐页")

        results["passed"] = len(results["errors"]) == 0
        self._log_to_db(results)
        return results

    # ----------------- 持久化 -----------------

    def _log_to_db(self, results: dict) -> None:
        """将检测结果写入 preflight_log 表（容错，失败不影响主流程）"""
        try:
            import json
            from app.models.database import execute

            execute(
                """
                INSERT INTO preflight_log
                    (browser_running, on_boss_page, logged_in, resume_uploaded,
                     resume_completeness, has_direction, screenshot_path, errors)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    bool(results.get("browser_running")),
                    bool(results.get("on_boss_page")),
                    results.get("logged_in"),
                    results.get("resume_uploaded"),
                    results.get("resume_completeness"),
                    results.get("has_direction"),
                    results.get("screenshot_path"),
                    json.dumps(results.get("errors", []), ensure_ascii=False),
                ),
            )
        except Exception as e:
            logger.warning("写入 preflight_log 失败（不影响主流程）: %s", e)


# ----------------- 全局单例工厂 -----------------


def run_preflight() -> dict:
    """便捷入口：使用默认 VLM 和 Browser 实例执行前置检测"""
    from app.core.vlm import get_default_engine
    from app.core.browser import get_default_browser

    checker = PreflightChecker(get_default_engine(), get_default_browser())
    return checker.run_all()
