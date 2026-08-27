"""投递主循环 Worker

职责：
- 串联 preflight → detector → filter → scorer → action 完整投递流程
- 支持 dry_run 标志：走与正常投递完全相同的流程，仅 ActionExecutor 不真实点击
- 在后台线程运行，提供 start / stop / status 控制

流程（对应方案第十二节）：
    0. 前置检测
    1. 循环（最多 max_iterations 轮）：
        a. 截图
        b. detector.detect() 检测上限/验证码/异常 → 命中则停止
        c. VLM recognize_jobs() 识别职位列表
           - 失败/disabled 时用空 jobs 列表 + 休眠模拟（不阻塞循环）
        d. 遍历每个职位：
            - filter.check()  → 黑名单/去重 → 跳过并记录
            - scorer.score()  → 评分 < 阈值 → 跳过并记录
            - 否则 action.click() 点击「立即沟通」→ 记录 application(status=applied)
        e. action.scroll_down() 滚动加载下一批
    2. 结束：更新 daily_stats，生成简易报表
"""
from __future__ import annotations

import threading
import time
from datetime import datetime
from typing import Any, Optional

from app.core.action import ActionExecutor
from app.core.browser import BrowserController
from app.core.detector import StateDetector
from app.core.filter import JobFilter
from app.core.scorer import JobScorer
from app.core.vlm import VLMEngine
from app.models.database import (
    ensure_daily_stats,
    get_today_stats,
    increment_daily_stat,
    record_application,
    set_limit_reached,
)
from app.services.config_service import get_delivery_params
from app.utils.logger import get_logger, get_trace_logger

logger = get_logger(__name__)
# 坐标计算链路埋点（与 action.py 的鼠标操作埋点同写 action_trace.log，
# 形成「计算坐标 → 实际点击 → 真实鼠标位置」完整证据链）
trace = get_trace_logger("action-trace")


# Worker 状态枚举
STATE_IDLE = "idle"
STATE_RUNNING = "running"
STATE_STOPPING = "stopping"
STATE_COMPLETED = "completed"
STATE_FAILED = "failed"


# 默认「立即沟通」按钮的占位坐标（dry_run 用；真实模式需 VLM/模板匹配定位）
_DEFAULT_COMMUNICATE_BTN_POS = (800, 600)


class DeliveryWorker:
    """投递主循环 Worker（线程安全）"""

    def __init__(
        self,
        vlm: VLMEngine,
        browser: BrowserController,
        detector: StateDetector,
        flt: JobFilter,
        scorer: JobScorer,
        dry_run: bool = False,
        max_iterations: int = 50,
    ) -> None:
        self.dry_run: bool = bool(dry_run)
        self.max_iterations: int = int(max_iterations)

        # 依赖注入
        self.vlm = vlm
        self.browser = browser
        self.detector = detector
        self.filter = flt
        self.scorer = scorer
        self.action = ActionExecutor(dry_run=self.dry_run)
        # OCR 引擎（按钮精确定位，弥补 VLM 坐标不准）
        try:
            from app.core.ocr import get_default_ocr
            self.ocr = get_default_ocr()
        except Exception:
            self.ocr = None

        # 卡片高度（从 VLM 识别的 card_center 间距估算，默认 120 像素）
        self._card_height: int = 120
        # 像素网格检测的卡片 top 列表（点击卡片用卡片几何中心）
        self._card_tops: Optional[list[int]] = None
        # 首卡是否半截（滚动后过半滚出列表顶，VLM 仍能识别但点击不可靠）
        self._first_card_partial: bool = False
        # 列表裁剪图相对全截图的 Y 偏移（VLM card_center 坐标换算用）
        self._list_crop_dy: int = 0
        # 本轮所有职位是否带 card_center（Y 坐标匹配模式开关）
        self._jobs_y_matchable: bool = False
        # 恢复页面后 Boss 可能自动选中第一张卡（面板已显示该职位），
        # 点击该卡不会产生面板变化，跳过一次指纹验证避免误跳过
        self._skip_fp_check_next: bool = False
        # ---- 地址栏监听器（后台守护线程）----
        # 每 1.5s 轮询浏览器地址栏，发现不在 jobs 页立即置 violation 并
        # 唤醒投递线程（_wake）；投递线程在所有点击前检查并执行恢复。
        # 恢复期间（_in_recovery）监听器静默，防止读到恢复导航自身的
        # 中间状态（Ctrl+L 后地址栏仍显示旧页 URL）造成双重恢复。
        self._wake: threading.Event = threading.Event()
        self._url_monitor_stop: threading.Event = threading.Event()
        self._page_violated: bool = False        # 监听器捕获的"不在jobs"事件
        self._violation_url: str = ""           # 捕获时的 URL（日志用）
        self._in_recovery: bool = False         # 恢复流程互斥（worker/监听器共用）
        self._url_monitor_thread: Optional[threading.Thread] = None
        self._monitor_interval: float = 1.5     # 轮询间隔（测试时可调小）

        # 投递参数
        params = get_delivery_params()
        self.daily_limit: int = int(params.get("daily_limit", 80))
        self.batch_size: int = int(params.get("batch_size", 20))

        # 运行状态
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._stop_requested = False
        self._state: str = STATE_IDLE
        self._started_at: Optional[str] = None
        self._ended_at: Optional[str] = None
        self._error: Optional[str] = None

        # 统计
        self._stats: dict[str, Any] = {
            "iterations": 0,
            "total_scanned": 0,
            "total_applied": 0,
            "total_skipped": 0,
            "blacklist_skipped": 0,
            "duplicate_skipped": 0,
            "low_score_skipped": 0,
            "excluded_skipped": 0,
            "salary_skipped": 0,
        }

        # 最近一轮 VLM 识别的职位（供 status 查询展示）
        self._last_jobs: list[dict] = []
        # 最近一次决策日志
        self._last_decisions: list[dict] = []
        # 当前执行步骤（前端终端进度展示）
        self._current_step: str = ""
        # 本轮拟投计划（悬浮窗列表）：[{company, title, status, reason}]
        # status: pending(待投) / applying(投递中) / applied(已投) /
        #         skipped(跳过) / failed(点击失败)
        self._current_plan: list[dict] = []

    # ----------------- 公共接口 -----------------

    def start(self) -> dict[str, Any]:
        """异步启动投递任务（后台线程执行）"""
        with self._lock:
            if self._state == STATE_RUNNING:
                return {"success": False, "message": "任务已在运行中"}
            self._reset_state()
            self._state = STATE_RUNNING
            self._started_at = datetime.now().isoformat(timespec="seconds")
            self._stop_requested = False

        # 启动后台线程
        self._thread = threading.Thread(
            target=self._run_safe, name="DeliveryWorker", daemon=True
        )
        self._thread.start()
        logger.info(
            "投递任务已启动 (dry_run=%s, max_iter=%d)",
            self.dry_run, self.max_iterations,
        )
        return {
            "success": True,
            "message": "任务已启动",
            "dry_run": self.dry_run,
            "started_at": self._started_at,
        }

    def stop(self) -> dict[str, Any]:
        """请求停止（不立即中断，等当前轮结束）"""
        with self._lock:
            if self._state != STATE_RUNNING:
                return {"success": False, "message": f"当前状态 {self._state}，无法停止"}
            self._stop_requested = True
            self._state = STATE_STOPPING
        logger.info("收到停止请求，将在当前轮结束后退出")
        return {"success": True, "message": "停止请求已提交"}

    def status(self) -> dict[str, Any]:
        """查询当前状态"""
        with self._lock:
            return {
                "state": self._state,
                "dry_run": self.dry_run,
                "started_at": self._started_at,
                "ended_at": self._ended_at,
                "error": self._error,
                "stats": dict(self._stats),
                "last_jobs_count": len(self._last_jobs),
                "last_decisions": list(self._last_decisions[-10:]),  # 最近 10 条
                "action_stats": self.action.stats(),
                "vlm_mode": self.vlm.mode,
                "stop_requested": self._stop_requested,
                "current_step": self._current_step,
                "current_plan": [dict(p) for p in self._current_plan],
            }

    # ----------------- 内部：状态管理 -----------------

    def _reset_state(self) -> None:
        self._stop_requested = False
        self._state = STATE_IDLE
        self._started_at = None
        self._ended_at = None
        self._error = None
        self._stats = {
            "iterations": 0,
            "total_scanned": 0,
            "total_applied": 0,
            "total_skipped": 0,
            "blacklist_skipped": 0,
            "duplicate_skipped": 0,
            "low_score_skipped": 0,
            "excluded_skipped": 0,
            "salary_skipped": 0,
            "headhunter_skipped": 0,
            "agent_skipped": 0,
            "city_skipped": 0,
        }
        self._last_jobs = []
        self._last_decisions = []
        self._current_plan = []
        # 连续全部重复的轮次计数（用于检测职位列表到头，触发来源切换）
        self._consecutive_all_skipped: int = 0
        # 连续无投递点击的轮次计数（用于检测跳错页后死循环截图滚动）
        self._consecutive_no_apply: int = 0
        # 连续识别 0 职位的轮次计数（URL 在 jobs 页但列表空/到底/异常时，
        # 三层 URL 机制全部放行 → 无限"滚3格"循环，需升级：切来源或停止）
        self._consecutive_no_jobs: int = 0
        # 是否已切换过职位来源（一次任务最多切换一次，避免反复跳转）
        self._source_switched: bool = False
        # 本轮剩余可投递数量（启动时根据今日已投递数计算）
        self._remaining_quota: int = self.daily_limit

    def _set_state(self, state: str) -> None:
        with self._lock:
            self._state = state

    def _set_error(self, err: str) -> None:
        with self._lock:
            self._error = err

    def _add_decision(self, decision: dict) -> None:
        with self._lock:
            self._last_decisions.append(decision)
            # 只保留最近 50 条
            if len(self._last_decisions) > 50:
                self._last_decisions = self._last_decisions[-50:]

    def _set_step(self, step: str) -> None:
        """更新当前执行步骤（前端终端进度展示）"""
        with self._lock:
            self._current_step = step
        logger.info("[STEP] %s", step)

    def _set_plan(self, plan: list[dict]) -> None:
        """初始化本轮拟投计划（悬浮窗列表渲染）"""
        with self._lock:
            self._current_plan = plan

    def _update_plan(self, company: str, title: str, status: str,
                     reason: str = "") -> None:
        """更新拟投计划中某职位的状态（悬浮窗实时反馈）"""
        with self._lock:
            for p in self._current_plan:
                if p.get("company") == company and p.get("title") == title:
                    p["status"] = status
                    if reason:
                        p["reason"] = reason
                    break

    def _is_stopped(self) -> bool:
        with self._lock:
            return self._stop_requested

    # ----------------- 内部：主循环 -----------------

    def _run_safe(self) -> None:
        """线程入口：包裹异常，确保状态最终更新"""
        try:
            self._run()
            self._set_state(STATE_COMPLETED)
            logger.info("投递任务完成")
        except Exception as e:
            logger.exception("投递任务异常终止")
            self._set_error(str(e))
            self._set_state(STATE_FAILED)
        finally:
            # 停止地址栏监听器（正常结束/异常/停止请求均覆盖）
            self._stop_url_monitor()
            with self._lock:
                self._ended_at = datetime.now().isoformat(timespec="seconds")
                # 更新 daily_stats 的 end_time
                try:
                    self._finalize_daily_stats()
                except Exception as e:
                    logger.warning("更新 daily_stats end_time 失败: %s", e)

    def _run(self) -> None:
        """主循环实现"""

        # Step -1: 查询今日已投递数量，计算剩余可投递上限
        # 每日上限 150（Boss 系统限制），用户配置 daily_limit（默认100）
        # 实际可投递 = min(daily_limit, 150) - today_applied
        BOSS_DAILY_HARD_LIMIT = 150
        try:
            from app.models.database import get_today_stats
            today = get_today_stats()
            today_applied = int(today.get("total_applied", 0))
            remaining = min(self.daily_limit, BOSS_DAILY_HARD_LIMIT) - today_applied
            logger.info(
                "今日已投递 %d 次，配置上限 %d，Boss硬上限 %d，剩余可投递 %d 次",
                today_applied, self.daily_limit, BOSS_DAILY_HARD_LIMIT, remaining,
            )
            if remaining <= 0:
                logger.info("今日投递已达上限，无需继续投递")
                self._set_step("今日投递已达上限，无需继续")
                return
            # 动态调整本轮投递上限（= 剩余可投递数）
            self._remaining_quota = remaining
        except Exception as e:
            logger.warning("查询今日投递数量失败，使用配置上限: %s", e)
            self._remaining_quota = self.daily_limit

        # Step 0: 前置检测（不自动导航，使用用户当前页面）
        self._set_step("前置检测：检查登录状态 / 简历 / 页面方向...")
        preflight_result = self._run_preflight()
        if not preflight_result["passed"]:
            raise RuntimeError(
                f"前置检测未通过: {preflight_result.get('errors', [])}"
            )

        # Step 0.5: 确认当前在职位推荐页（用户要求：进 Boss 直聘第一件事检查在哪个页面）
        # 必须确认导航栏「职位」tab 为绿色 active 状态后才进行投递，
        # 否则会在消息页/简历页误识别职位导致无效点击。
        if self.vlm.mode != "disabled":
            self._set_step("页面校验：确认当前在职位推荐页...")
            if not self.browser.ensure_on_jobs_page(self.vlm, self.action):
                raise RuntimeError(
                    "无法确认当前在职位推荐页（导航栏「职位」未选中），已终止投递"
                )

        # Step 0.6: 加载手动校准的按钮坐标
        # 用户第一次运行 calibrate.py 手动点击三个位置，坐标保存到 config/button_coords.yaml
        # 后续投递直接用缓存坐标 + 5像素随机偏移点击，无需 OCR/VLM 定位按钮
        self._set_step("加载校准坐标（立即沟通 / 留在此页 / 卡片起点）...")
        coord_result = self.browser.load_button_coords()
        if coord_result.get("success"):
            logger.info(
                "按钮坐标已加载: 立即沟通=%s, 留在此页=%s",
                coord_result.get("communicate_btn"),
                coord_result.get("stay_btn"),
            )
        else:
            logger.warning(
                "未找到按钮坐标配置(%s)，请先运行: python calibrate.py "
                "进行手动校准。本次将降级用 OCR/VLM 定位按钮（速度较慢）。",
                coord_result.get("reason", "unknown"),
            )

        # Step 0.7: 坐标校验 —— 鼠标移到第一个卡片位置，确认多屏坐标正确
        # 多屏环境下 card_start 可能在副屏（x 很大或为负），移动鼠标让用户直观确认
        if self.browser._cached_card_start:
            cx, cy = self.browser._cached_card_start
            self._set_step(f"坐标校验：鼠标移到第一个卡片 ({cx}, {cy})...")
            logger.info("坐标校验: 鼠标移到第一个卡片位置 (%d, %d)", cx, cy)
            self.action.move_to(cx, cy, description="启动坐标校验")
            time.sleep(1.0)  # 留 1 秒让用户确认鼠标位置

        # Step 0.8: 点击「求职意向」Tab，确保职位列表来自正确来源
        if self.browser._cached_source_switch_btn:
            sx, sy = self.browser._cached_source_switch_btn
            self._set_step(f"点击「求职意向」Tab ({sx}, {sy})...")
            logger.info("启动投递: 点击「求职意向」Tab (%d, %d)", sx, sy)
            self.action.click(sx, sy, description="启动投递-求职意向Tab")
            time.sleep(2.0)  # 等待新列表加载

        # Step 0.9: 启动地址栏监听器（后台守护线程，任务结束/异常时停止）
        # 现在已确认在 jobs 页，此后任何时刻监听到非 jobs 即标记并唤醒恢复；
        # 投递线程在每次点击前消费事件，保证点击永远发生在 jobs 页上
        self._start_url_monitor()

        # Step 1: 主循环
        for iteration in range(1, self.max_iterations + 1):
            if self._is_stopped():
                logger.info("收到停止信号，提前结束（第 %d 轮）", iteration - 1)
                break

            logger.info("===== 第 %d/%d 轮 =====", iteration, self.max_iterations)
            with self._lock:
                self._stats["iterations"] = iteration

            # 达到每日上限 → 停止（使用动态计算的剩余配额）
            if self._stats["total_applied"] >= self._remaining_quota:
                logger.info(
                    "达到本轮投递上限 %d（剩余配额），停止", self._remaining_quota
                )
                try:
                    date_str = datetime.now().strftime("%Y-%m-%d")
                    set_limit_reached(date_str)
                except Exception as e:
                    logger.warning("更新 limit_reached 失败: %s", e)
                break

            # ollama 健康检查（防止 ollama 崩溃导致连续失败）
            if self.vlm.mode == "ollama":
                if not self._wait_for_ollama():
                    logger.warning("ollama 不可用，跳过本轮")
                    continue

            # 轮间间隔：用事件等待替代 sleep——监听器发现页面跳转时立即唤醒
            # 下一轮（不用等满 0.5s），恢复动作在轮开始的检查点执行
            interval = 0.5
            applied_before_iter = self._stats["total_applied"]
            try:
                self._run_one_iteration(iteration)
            except Exception as e:
                logger.error("第 %d 轮异常: %s", iteration, e)
                # 单轮异常不终止整个任务，休眠后继续下一轮
                self._wake.wait(interval)
                self._wake.clear()
                continue

            # 连续多轮只截图滚动、没有任何投递点击 → 校验地址是否正确
            # （防跳错页后死循环：截图 → VLM 误识别/无职位 → 滚动 → 重复；
            #   此时来源切换兜底也可能失效，必须主动查 URL）
            if self._stats["total_applied"] > applied_before_iter:
                self._consecutive_no_apply = 0
            else:
                self._consecutive_no_apply += 1
            if self._consecutive_no_apply >= 3:
                no_apply_url = self.browser.get_browser_url()
                no_apply_on_jobs = (
                    ("zhipin.com/web/geek/jobs" in no_apply_url) if no_apply_url else None
                )
                if no_apply_on_jobs is False:
                    logger.warning(
                        "[iter-%d] 连续 %d 轮截图滚动无投递点击，且URL非jobs页(%s)，触发恢复",
                        iteration, self._consecutive_no_apply, no_apply_url[:80],
                    )
                    self._recover_to_jobs_page(
                        f"连续{self._consecutive_no_apply}轮截图滚动无点击(iter={iteration})"
                    )
                    self._consecutive_no_apply = 0
                elif no_apply_on_jobs is None:
                    # URL 读取失败：不触发恢复，保留计数下一轮继续检测
                    logger.warning(
                        "[iter-%d] 连续 %d 轮无投递，URL读取失败，下一轮继续检测",
                        iteration, self._consecutive_no_apply,
                    )
                else:
                    # 确在 jobs 页：列表确实到头（全重复），属正常情况，重置计数
                    logger.info(
                        "[iter-%d] 连续 %d 轮无投递，URL确认在jobs页（列表可能到头），继续",
                        iteration, self._consecutive_no_apply,
                    )
                    self._consecutive_no_apply = 0

            self._wake.wait(interval)
            self._wake.clear()

        # Step 2: 生成报表
        logger.info("主循环结束，生成报表...")
        self._generate_report()
        logger.info(
            "投递汇总: 轮次=%d, 扫描=%d, 投递=%d, 跳过=%d (黑名单=%d, 重复=%d, 低分=%d, 排除=%d, 薪资=%d)",
            self._stats["iterations"], self._stats["total_scanned"],
            self._stats["total_applied"], self._stats["total_skipped"],
            self._stats["blacklist_skipped"], self._stats["duplicate_skipped"],
            self._stats["low_score_skipped"], self._stats["excluded_skipped"],
            self._stats["salary_skipped"],
        )

    def _wait_for_ollama(self, max_wait: int = 60) -> bool:
        """等待 ollama 恢复可用（每轮投递前调用）

        ollama 在高负载下可能崩溃/重启，此方法检测 ollama 是否可访问，
        不可用时等待恢复，避免连续失败浪费投递轮次。

        Returns:
            True 表示 ollama 可用，False 表示等待超时仍不可用
        """
        import requests as _req

        url = self.vlm.config.get("ollama_url", "http://localhost:11434").rstrip("/")
        model = self.vlm.config.get("ollama_model", "")
        checks = max(1, max_wait // 10)
        for i in range(checks):
            if self._is_stopped():
                return False
            try:
                resp = _req.get(f"{url}/api/tags", timeout=5)
                if resp.status_code == 200:
                    models = [m["name"] for m in resp.json().get("models", [])]
                    if not models:
                        logger.warning("ollama 可访问但模型列表为空 (第 %d/%d 次)", i + 1, checks)
                    elif model and model not in models:
                        logger.warning(
                            "ollama 模型 %s 不在列表中 (第 %d/%d 次): %s",
                            model, i + 1, checks, models,
                        )
                        return False
                    else:
                        if i > 0:
                            logger.info("ollama 已恢复（第 %d 次检测成功）", i + 1)
                        return True
            except Exception:
                logger.warning(
                    "ollama 不可访问 (第 %d/%d 次)，等待 10s...",
                    i + 1, checks,
                )
            if i < checks - 1:
                time.sleep(10)
        return False

    def _run_preflight(self) -> dict:
        """前置检测（dry_run 走同一流程，只是 ActionExecutor 不真实点击）"""
        logger.info("[preflight] 开始前置检测...")
        from app.core.preflight import run_preflight
        result = run_preflight()
        if result["passed"]:
            logger.info("[preflight] 前置检测通过 ✓")
        else:
            logger.error("[preflight] 前置检测未通过: errors=%s", result.get("errors"))
        return result

    # ----------------- 地址栏监听器 -----------------

    def _start_url_monitor(self) -> None:
        """启动后台地址栏监听线程（幂等）"""
        if self._url_monitor_thread and self._url_monitor_thread.is_alive():
            return
        self._url_monitor_stop.clear()
        self._url_monitor_thread = threading.Thread(
            target=self._url_monitor_loop, name="url-monitor", daemon=True
        )
        self._url_monitor_thread.start()
        logger.info(
            "[url-monitor] 地址栏监听器已启动（%.1fs轮询，非jobs立即触发恢复）",
            self._monitor_interval,
        )

    def _stop_url_monitor(self) -> None:
        """停止监听线程（幂等，可安全重复调用）"""
        self._url_monitor_stop.set()
        t = self._url_monitor_thread
        if t and t.is_alive():
            t.join(timeout=3)

    def _url_monitor_loop(self) -> None:
        """监听主循环：轮询地址栏，发现非 jobs 置 violation 并唤醒投递线程"""
        while not self._url_monitor_stop.is_set():
            try:
                url = self.browser.get_browser_url()
            except Exception as e:
                logger.debug("[url-monitor] URL 读取异常(跳过本次轮询): %s", e)
                url = ""
            self._monitor_once(url)
            # wait 替代 sleep：stop 时立即退出
            self._url_monitor_stop.wait(self._monitor_interval)
        logger.info("[url-monitor] 地址栏监听器已停止")

    def _monitor_once(self, url: str) -> None:
        """单次检测：url 非 jobs → 置 violation + 唤醒（线程安全，测试直测点）"""
        if not url or "zhipin.com/web/geek/jobs" in url:
            return
        with self._lock:
            # 恢复进行中/已停止/已有未消费事件 → 静默跳过
            if self._in_recovery or self._stop_requested or self._page_violated:
                return
            self._page_violated = True
            self._violation_url = url
        logger.warning("[url-monitor] 监听到页面离开 jobs: %s → 已标记，等待投递线程恢复", url[:90])
        self._wake.set()

    def _consume_page_violation(self) -> str:
        """原子取出监听器捕获的事件（取出即清零），返回 URL（无事件返回空串）"""
        with self._lock:
            if not self._page_violated:
                return ""
            self._page_violated = False
            url = self._violation_url
            self._violation_url = ""
            return url

    def _check_violation_and_recover(self, where: str) -> bool:
        """检查点：消费监听器事件，有则执行恢复并返回 True（调用方应中止当前批次）

        调用方语义约定：
        - _process_one_job 内 → return True（主循环丢弃剩余旧识别结果）
        - _run_one_iteration 内 → return（本轮作废，下一轮重新截图识别）
        """
        url = self._consume_page_violation()
        if not url:
            return False
        logger.warning("[url-monitor] %s 捕获到非 jobs 页(%s...)，执行恢复", where, url[:60])
        self._recover_to_jobs_page(f"监听器-{where}")
        return True

    def _recover_to_jobs_page(self, reason: str) -> bool:
        """统一恢复：导航到 jobs URL + 点击坐标5（求职意向Tab）

        用于任何跳转到非 jobs 页面的情况（chat 页、其他网站等），
        确保职位列表来自正确来源，避免投错。

        互斥：恢复进行中再次调用直接跳过（worker 的 chat 检测与监听器
        可能同时发现同一跳转）；进入恢复时吞掉监听器残留事件，防止
        恢复完成后检查点误消费旧事件造成二次恢复。
        """
        with self._lock:
            if self._in_recovery:
                logger.info("[recover] 恢复已在进行中，跳过重复触发: %s", reason)
                return False
            self._in_recovery = True
            # 吞掉监听器可能已捕获的同一事件（本轮 chat 检测与监听器竞争）
            self._page_violated = False
            self._violation_url = ""
        try:
            logger.info("[recover] %s → 重新导航到职位推荐页", reason)
            # 恢复后列表重新加载，第一张卡可能被自动选中（面板已显示其详情），
            # 对恢复后的第一次卡片点击豁免指纹验证
            self._skip_fp_check_next = True
            # 1. 地址栏导航到 jobs（Ctrl+L + URL + Enter）
            self.browser._navigate_via_address_bar(
                self.action, url="https://www.zhipin.com/web/geek/jobs"
            )
            # 等待页面加载：与 ensure_on_jobs_page / 校准流程一致用 3s
            # （之前 1.5s 页面未加载完成，此时点击坐标5会被加载过程吞掉，等于没点）
            time.sleep(3)
            # 2. 点击坐标5（求职意向Tab）确保职位列表来自正确来源
            if self.browser._cached_source_switch_btn:
                sx, sy = self.browser._cached_source_switch_btn
                logger.info("[recover] 点击坐标5(求职意向Tab) (%d,%d)", sx, sy)
                self.action.click(sx, sy, description=f"恢复-求职意向Tab(坐标5)-{reason}")
                time.sleep(2.0)  # 等待新列表加载（与启动流程 Step 0.8 一致）
                return True
            logger.warning("[recover] 无坐标5缓存，仅导航未点击求职意向Tab")
            return False
        finally:
            with self._lock:
                self._in_recovery = False

    def _run_one_iteration(self, iteration: int) -> None:
        """执行一轮投递"""
        logger.info("===== 第 %d 轮开始 =====", iteration)

        # 0. 每轮 URL 强校验：只要当前不在 jobs 页就立即恢复，不限 chat 页——
        # 推荐页/职位详情页/其他网站也可能有"职位列表"结构，VLM 照样能
        # 识别到职位造成乱投；之前只在"VLM 识别不到职位"时才查 URL，
        # 属于被动检测（用户反馈的漏拦根因）。UIAutomation 读地址栏
        # 毫秒级，远比等 VLM 识别完再兜底快。读取失败(None)不拦，不误杀。
        try:
            cur_url = self.browser.get_browser_url()
        except Exception as e:
            cur_url = None
            logger.warning("[iter-%d] 每轮URL校验读取异常: %s", iteration, e)
        # 排查日志：每轮记录当前 URL（截断），事后可核对"当时浏览器在哪个页面"
        logger.info(
            "[iter-%d] URL校验: %s | 计数器: 无职位=%d 无投递=%d 全跳过=%d 已切来源=%s",
            iteration,
            (cur_url[:90] if cur_url else "(读取失败)"),
            self._consecutive_no_jobs,
            self._consecutive_no_apply,
            self._consecutive_all_skipped,
            self._source_switched,
        )
        if cur_url and "zhipin.com/web/geek/jobs" not in cur_url:
            logger.warning(
                "[iter-%d] 每轮URL校验: 不在jobs页面(%s...)，先恢复",
                iteration, cur_url[:70],
            )
            self._recover_to_jobs_page(f"每轮URL校验非jobs(iter={iteration})")
            return  # 恢复后下一轮重新截图+识别
        # 监听器兜底：直接读失败(空)但监听器有先前记录 → 恢复
        # （直接读成功时若已恢复，恢复流程会吞掉监听器事件，不会双恢复）
        if self._check_violation_and_recover(f"轮开始(iter={iteration})"):
            return

        # 1. 截图
        self._set_step(f"第 {iteration} 轮：截取屏幕...")
        screenshot_path = self._take_screenshot(iteration)
        if not screenshot_path:
            logger.warning("[iter-%d] 截图失败，跳过本轮", iteration)
            return
        logger.info("[iter-%d] 截图成功: %s", iteration, screenshot_path)

        # 2. 状态检测（VLM disabled 时跳过）
        if self.vlm.mode != "disabled":
            logger.info("[iter-%d] 状态检测中...", iteration)
            detection = self.detector.detect(screenshot_path=screenshot_path)
            logger.info(
                "[iter-%d] 状态检测结果: should_stop=%s, page_state=%s, reason=%s",
                iteration, detection["should_stop"],
                detection.get("page_state"), detection.get("stop_reason"),
            )
            if detection["should_stop"]:
                # limit_popup 可能是投递弹窗未关闭被误检测，先检查是否有「留在此页」
                if detection.get("page_state") == "limit_popup":
                    logger.warning("[iter-%d] 检测到 limit_popup，检查是否为投递弹窗未关闭", iteration)
                    # 全屏视觉优先 → 九宫格中心裁剪（for_verify=True 不用中心点兜底，
                    # 必须真正找到按钮才算投递弹窗未关闭）
                    stay_check = self._find_stay_button(
                        screenshot_path, attempt=0, for_verify=True
                    )
                    if stay_check.get("found"):
                        logger.info("[iter-%d] 确认是投递弹窗未关闭，点击「留在此页」关闭后继续", iteration)
                        stay_sx = int(stay_check["button_center"][0])
                        stay_sy = int(stay_check["button_center"][1])
                        stay_x, stay_y = self.browser.screenshot_to_screen(stay_sx, stay_sy)
                        self.action.click(stay_x, stay_y, description="关闭残留弹窗")
                        time.sleep(0.5)
                        # 重新截图继续本轮，不停止
                        screenshot_path = self._take_screenshot(iteration)
                        if not screenshot_path:
                            logger.warning("[iter-%d] 重新截图失败，跳过本轮", iteration)
                            return
                        logger.info("[iter-%d] 重新截图成功: %s", iteration, screenshot_path)
                    else:
                        logger.warning("[iter-%d] 确认是真实的每日上限弹窗，停止投递", iteration)
                        self._set_error(f"状态检测停止: {detection['stop_reason']}")
                        self._stop_requested = True
                        return
                else:
                    logger.warning(
                        "[iter-%d] 状态检测要求停止: %s (%s)",
                        iteration, detection["stop_reason"], detection["page_state"],
                    )
                    self._set_error(
                        f"状态检测停止: {detection['stop_reason']}"
                    )
                    self._stop_requested = True
                    return
        else:
            logger.info("[iter-%d] VLM disabled，跳过状态检测", iteration)

        # 3. VLM 识别职位
        self._set_step(f"第 {iteration} 轮：VLM 识别职位列表...")
        jobs = self._recognize_jobs(screenshot_path)
        with self._lock:
            self._last_jobs = jobs
        logger.info("[iter-%d] VLM 识别到 %d 个职位 (vlm_mode=%s)", iteration, len(jobs), self.vlm.mode)

        if not jobs:
            logger.info("[iter-%d] 未识别到职位（VLM 模式=%s），检查是否离开了职位页", iteration, self.vlm.mode)
            # 先用 URL 检测是否离开了 jobs 页（比 ensure_on_jobs_page 快，不依赖 VLM）
            current_url = self.browser.get_browser_url()
            on_jobs = ("zhipin.com/web/geek/jobs" in current_url) if current_url else None
            logger.info(
                "[iter-%d] 当前 URL=%s, on_jobs=%s",
                iteration, (current_url[:80] if current_url else "(空)"), on_jobs,
            )
            if on_jobs is False:
                # 不在 jobs 页（chat 页 / 其他网站）→ 统一恢复：导航+坐标5
                self._recover_to_jobs_page(f"未识别到职位且URL非jobs(iter={iteration})")
                retry_shot = self.browser.take_window_screenshot(
                    filename=f"iter_{iteration}_retry.png"
                )
                if retry_shot:
                    jobs = self._recognize_jobs(retry_shot)
                    with self._lock:
                        self._last_jobs = jobs
                    logger.info("[iter-%d] 恢复后重新识别到 %d 个职位", iteration, len(jobs))
            elif on_jobs is None and self.vlm.mode != "disabled":
                # URL 读取失败 → 降级用 ensure_on_jobs_page（VLM 检测）
                logger.info("[iter-%d] URL 读取失败，降级 ensure_on_jobs_page", iteration)
                if self.browser.ensure_on_jobs_page(self.vlm, self.action):
                    logger.info("[iter-%d] 已导航回职位页，重新截图+识别", iteration)
                    retry_shot = self.browser.take_window_screenshot(
                        filename=f"iter_{iteration}_retry.png"
                    )
                    jobs = self._recognize_jobs(retry_shot)
                    with self._lock:
                        self._last_jobs = jobs
                    logger.info("[iter-%d] 重新识别到 %d 个职位", iteration, len(jobs))
                else:
                    logger.warning("[iter-%d] ensure_on_jobs_page 返回 False，未能回到职位页", iteration)
            if not jobs:
                # 仍在 jobs 页但识别 0 职位：URL 三层机制均已放行（每轮URL校验/
                # 本分支URL检测/连续3轮无投递兜底都只认 URL，不看页面内容），
                # VLM 状态检测也没有"空列表"状态 → 无限"滚3格"循环的盲区。
                # 升级链：连续 3 轮 0 职位 → 切来源；已切过 → 判耗尽停止任务
                self._consecutive_no_jobs += 1
                if self._consecutive_no_jobs >= 3:
                    if not self._source_switched and self.browser._cached_source_switch_btn:
                        sx, sy = self.browser._cached_source_switch_btn
                        logger.warning(
                            "[iter-%d] 连续 %d 轮识别 0 职位（URL在jobs页），切换职位来源（求职意向Tab %d,%d）",
                            iteration, self._consecutive_no_jobs, sx, sy,
                        )
                        self._set_step(f"第 {iteration} 轮：列表无职位，切换到「求职意向」...")
                        self.action.click(sx, sy, description="无职位-切换来源-求职意向Tab")
                        self._source_switched = True
                        self._consecutive_no_jobs = 0
                        time.sleep(2.0)  # 等待新列表加载
                        return  # 下一轮从新列表头部开始
                    logger.warning(
                        "[iter-%d] 连续 %d 轮识别 0 职位且已无可用来源，判定职位列表耗尽，停止任务",
                        iteration, self._consecutive_no_jobs,
                    )
                    self._set_error("连续多轮未识别到职位（列表可能已耗尽），任务停止")
                    self._stop_requested = True
                    return
                # 未到升级阈值：先把鼠标移到第一个卡片位置，滚动加载新一批
                logger.info(
                    "[iter-%d] 仍无职位（连续第 %d 轮），滚动加载新一批",
                    iteration, self._consecutive_no_jobs,
                )
                if self.browser._cached_card_start:
                    scx, scy = self.browser._cached_card_start
                    self.action.move_to(scx, scy, description="移到第一个卡片位置准备滚动")
                self.action.scroll_down(clicks=3, description=f"iter-{iteration}-scroll")
                return

        # 识别到职位（含恢复后重试成功）→ 重置连续无职位计数
        if jobs:
            self._consecutive_no_jobs = 0

        # 4a0. 识别耗时 6~11s，期间页面可能已被监听器捕获离开 jobs
        # → 旧识别结果与当前页面不再对应，恢复并作废本轮（下一轮重新截图识别）
        if self._check_violation_and_recover(f"识别后(iter={iteration})"):
            return

        # 4. 卡片高度：优先用校准值，否则从 VLM 数据估算
        if self.browser._cached_card_height:
            self._card_height = self.browser._cached_card_height
            logger.info("用校准卡片高度: %d 像素", self._card_height)
        else:
            self._estimate_card_height(jobs)
        # 4a-1. 标注每个职位的屏幕中心 Y（Y 坐标匹配模式）：
        # VLM 返回的 card_center 是裁剪图坐标，加回裁剪偏移和窗口顶 → 屏幕坐标。
        # 全部职位都带 card_center 时启用「就近匹配」：每张卡按 Y 匹配网格，
        # 网格幻影卡匹配不到职位永不被点、VLM 漏识别的卡不被使用，
        # 免疫「网格与 VLM 列表数量不一致导致的整体索引错位」
        # （实测：网格多检一张幻影卡 → idx 全体错位一位 → 识别晔生科技点到易唐信）
        rect = self.browser.get_window_rect()
        wt = rect[1] if rect else 0
        y_matchable = True
        for job in jobs:
            cc = job.get("card_center")
            if isinstance(cc, (list, tuple)) and len(cc) == 2:
                try:
                    job["_center_screen_y"] = wt + self._list_crop_dy + int(cc[1])
                except (TypeError, ValueError):
                    y_matchable = False
            else:
                y_matchable = False
        self._jobs_y_matchable = y_matchable and len(jobs) > 0
        if self._jobs_y_matchable:
            logger.info("[iter-%d] Y匹配模式：全部 %d 个职位带 card_center", iteration, len(jobs))
        trace.info(
            "[JOBS] iter=%d y_match=%s centers=%s",
            iteration, self._jobs_y_matchable,
            [(j.get("company", "?"), j.get("_center_screen_y")) for j in jobs],
        )
        # 4a. 像素级卡片网格检测（每轮）：实测每张卡的 top 边界与卡片高度
        # 解决 card_start_y（列表顶部 UI 漂移，实测 +50px）与 card_height
        # （自愈公式被 VLM 多报卡片数带偏，126 vs 真实 150）双重漂移导致的
        # 点击错位 → 点到刚投递卡片的「继续沟通」→ 频繁跳 chat
        self._first_card_partial = False  # 每轮重置（由网格检测重新判定）
        self._card_tops = self._detect_card_grid(
            screenshot_path, n_jobs=len(jobs), y_match=self._jobs_y_matchable
        )
        trace.info(
            "[GRID] iter=%d vlm_jobs=%d y_match=%s grid_tops=%s",
            iteration, len(jobs), self._jobs_y_matchable, self._card_tops,
        )
        # 4b. 公式自愈兜底：仅在像素检测失败时执行
        # （像素检测成功时值已实测校准，公式易被 VLM 卡片数误差带偏）
        if not self._card_tops:
            self._auto_fit_card_height(len(jobs))

        # 4c. 识别后预览（悬浮窗）：filter+score 前置计算，列出本轮拟投公司。
        # _process_one_job 会再算一遍，无副作用（filter 只读库，score 纯计算）
        try:
            plan = []
            for job in jobs:
                fr = self.filter.check(job)
                if fr.get("should_skip"):
                    continue
                sr = self.scorer.score_job(job)
                if sr.get("should_apply"):
                    plan.append({
                        "company": job.get("company", "?"),
                        "title": job.get("title", "?"),
                        "status": "pending", "reason": "",
                    })
            if plan:
                names = "、".join(f"{p['company']}/{p['title']}" for p in plan[:8])
                suffix = f" 等{len(plan)}家" if len(plan) > 8 else ""
                self._set_step(
                    f"第 {iteration} 轮识别 {len(jobs)} 个职位，拟投 {len(plan)} 家：{names}{suffix}"
                )
                # 悬浮窗拟投列表：每家一行，投递过程实时更新状态
                self._set_plan(plan)
            else:
                self._set_step(f"第 {iteration} 轮识别 {len(jobs)} 个职位，本轮无符合条件投递")
                self._set_plan([])
        except Exception as e:
            logger.debug("[iter-%d] 预览计算失败(不影响投递): %s", iteration, e)

        # 5. 遍历职位：filter → score → click → record
        self._set_step(f"第 {iteration} 轮：过滤评分与投递（共 {len(jobs)} 个职位）...")
        skipped_before = self._stats["total_skipped"]
        applied_before = self._stats["total_applied"]
        logger.info("[iter-%d] 开始遍历 %d 个职位", iteration, len(jobs))
        recovered = False  # 本轮是否发生过页面恢复（chat 跳转等）
        for idx, job in enumerate(jobs):
            if self._is_stopped():
                logger.info("[iter-%d] 收到停止信号，终止遍历（已处理 %d/%d）", iteration, idx, len(jobs))
                break
            # 位置索引模式下按网格首卡判断半截；Y 匹配模式改在
            # _process_one_job 里按「匹配到的卡」逐职位判断（首卡可能是幻影）
            if idx == 0 and self._first_card_partial and not self._jobs_y_matchable:
                # 半截首卡：过半滚出列表顶，点击中心落在浏览器顶部 UI 区，
                # 点击不可靠（落空/触发列表头 UI）→ 跳过本轮第一个职位。
                # 该卡随滚动滚出列表不会再出现，不重复处理；
                # 不入库：属布局产物而非职位本身问题
                logger.info(
                    "[iter-%d] 首卡半截，跳过 idx=0: %s %s",
                    iteration, job.get("company", "?"), job.get("title", "?"),
                )
                self._stats["total_skipped"] += 1
                continue
            if self._process_one_job(job, iteration, idx):
                # 页面已被恢复流程重置（重新导航+点坐标5），
                # 旧识别结果与当前页面不再对应，必须丢弃剩余职位，
                # 下一轮重新截图+识别（用户反馈：恢复后继续用旧坐标会连锁错位）
                logger.info(
                    "[iter-%d] 页面已恢复，丢弃剩余 %d 个旧识别结果（idx=%d/%d），下一轮重新截图识别",
                    iteration, len(jobs) - idx - 1, idx, len(jobs),
                )
                recovered = True
                break

        applied_this = self._stats["total_applied"] - applied_before
        skipped_this = self._stats["total_skipped"] - skipped_before
        logger.info(
            "[iter-%d] 遍历完成: 投递 %d 个, 跳过 %d 个 (共 %d)",
            iteration, applied_this, skipped_this, len(jobs),
        )

        # 6. 滚动加载下一批
        # 根据卡片高度动态计算滚动量，确保完全加载下一页职位列表
        # 1 click = 120 像素（WHEEL_DELTA=120）
        # 恢复后列表已重置到第一页，不滚动（滚动会跳过新列表头部的职位）
        if recovered:
            logger.info("[iter-%d] 恢复后跳过滚动，下一轮从新列表头部开始", iteration)
            return
        # 监听器检查点：遍历期间页面可能已离开 jobs → 恢复后列表已重置，
        # 滚动会跳过新列表头部职位，跳过滚动
        if self._check_violation_and_recover(f"滚动前(iter={iteration})"):
            return
        self._set_step(f"第 {iteration} 轮：滚动加载下一批...")
        all_skipped = (self._stats["total_skipped"] - skipped_before) == len(jobs)

        # 连续全部重复计数：检测职位列表是否到头
        if all_skipped and len(jobs) > 0:
            self._consecutive_all_skipped += 1
            logger.info(
                "[iter-%d] 全部跳过（连续第 %d 轮），职位列表可能到头",
                iteration, self._consecutive_all_skipped,
            )
        else:
            self._consecutive_all_skipped = 0

        # 连续 3 轮全部重复 → 推荐列表到头，尝试切换职位来源
        if (
            self._consecutive_all_skipped >= 3
            and not self._source_switched
            and self.browser._cached_source_switch_btn
        ):
            sx, sy = self.browser._cached_source_switch_btn
            logger.info(
                "连续 %d 轮全部重复，切换职位来源（点击「求职意向」Tab %d,%d）",
                self._consecutive_all_skipped, sx, sy,
            )
            self._set_step(f"第 {iteration} 轮：推荐列表到头，切换到「求职意向」...")
            self.action.click(sx, sy, description="切换职位来源-求职意向Tab")
            self._source_switched = True
            self._consecutive_all_skipped = 0
            time.sleep(2.0)  # 等待新列表加载
            return  # 本轮结束，下一轮从新列表开始

        card_h = self._card_height or 151
        rect = self.browser.get_window_rect()

        # 滚动量 = 本轮实际识别到的可见卡片数 × 卡片高度
        n_cards = len(jobs) if jobs else 4
        scroll_clicks = self._calc_scroll_clicks(n_cards, all_skipped)

        logger.info(
            "[iter-%d] 滚动参数: card_h=%d, 本轮卡片=%d, all_skipped=%s, win_rect=%s → scroll_clicks=%d (%dpx)",
            iteration, card_h, n_cards, all_skipped, rect, scroll_clicks, scroll_clicks * 120,
        )

        # 鼠标移到第一个卡片位置（card_start），确保在左侧列表区域内滚动
        # 而不是右侧详情卡片内滚动
        if self.browser._cached_card_start:
            cx, cy = self.browser._cached_card_start
            logger.info(
                "用 card_start=(%d,%d) 定位滚动区域 | card_h=%d 本轮卡片=%d clicks=%d",
                cx, cy, card_h, n_cards, scroll_clicks,
            )
        else:
            if rect:
                cx = (rect[0] + rect[2]) // 3
                cy = (rect[1] + rect[3]) // 2
            else:
                cx, cy = 400, 400
        self.action.move_to(cx, cy, description="移到第一个卡片位置准备滚动")
        logger.info("===== 开始滚动 %d clicks =====", scroll_clicks)
        self.action.scroll_down(clicks=scroll_clicks, description=f"iter-{iteration}-scroll({scroll_clicks})")
        logger.info("===== 滚动完成，等待页面加载 =====")
        time.sleep(0.8)  # 等待页面加载新内容

    def _take_screenshot(self, iteration: int) -> Optional[str]:
        """截图，失败时返回 None"""
        try:
            return self.browser.take_window_screenshot(
                filename=f"iter_{iteration}.png"
            )
        except Exception as e:
            logger.error("截图失败: %s", e)
            return None

    def _recognize_jobs(self, screenshot_path: str | None) -> list[dict]:
        """调用 VLM 轻量识别职位列表（只识别公司名+职位名），失败时返回空列表

        优化：裁剪左侧列表区域 + 轻量 prompt，减少 VLM 输入/输出量，提升识别速度。
        点击卡片用校准坐标 card_start + idx * card_height 推算，无需 card_center。
        """
        if self.vlm.mode == "disabled":
            return []
        if not screenshot_path:
            return []

        # 裁剪左侧列表区域（减少 VLM 输入量）
        list_path = self._crop_list_region(screenshot_path)

        try:
            result = self.vlm.recognize_jobs_lite(list_path)
        except Exception as e:
            logger.warning("VLM 轻量识别异常（用空列表兜底）: %s", e)
            return []

        if not isinstance(result, dict):
            logger.warning("VLM 轻量识别返回非 dict: %s", type(result))
            return []

        if "error" in result:
            logger.warning("VLM 轻量识别失败（用空列表兜底）: %s", result["error"])
            return []

        jobs = result.get("jobs", []) or []
        if not isinstance(jobs, list):
            logger.warning("VLM 返回 jobs 非列表: %s", type(jobs))
            return []

        # 过滤非 dict 的 job 项（VLM 偶尔返回字符串列表）
        jobs = [j for j in jobs if isinstance(j, dict)]

        # 补全缺失字段（lite 模式可能缺 salary/tags 等，统一为空/默认）
        for j in jobs:
            j.setdefault("salary", "")
            j.setdefault("city", "")
            j.setdefault("tags", [])
            j.setdefault("recruiter_type", "direct")

        logger.info(
            "轻量识别到 %d 个职位: %s",
            len(jobs),
            ", ".join(f"{j.get('company', '?')}/{j.get('title', '?')}" for j in jobs[:5]),
        )
        return jobs

    def _crop_list_region(
        self, full_screenshot_path: str,
        list_ratio: tuple[float, float, float, float] = (0.0, 0.07, 0.5, 1.0),
    ) -> str:
        """从全屏截图裁剪左侧职位列表区域

        Boss 直聘列表在左侧约 50%，顶部约 7% 是导航栏。
        裁剪后图片更小，VLM 识别更快。

        Args:
            full_screenshot_path: 全屏截图路径
            list_ratio: 裁剪比例 (left, top, right, bottom)

        Returns:
            裁剪后的图片路径（失败返回原图路径）
        """
        try:
            from PIL import Image
            img = Image.open(full_screenshot_path)
            w, h = img.size
            crop_box = (
                int(w * list_ratio[0]),
                int(h * list_ratio[1]),
                int(w * list_ratio[2]),
                int(h * list_ratio[3]),
            )
            # 记录裁剪偏移：VLM 返回的 card_center 是裁剪图坐标，
            # 换算屏幕坐标时需加回（_process_one_job 的 Y 匹配用）
            self._list_crop_dy = crop_box[1]
            cropped = img.crop(crop_box)
            list_path = full_screenshot_path.replace(".png", "_list.png")
            cropped.save(list_path)
            logger.info(
                "裁剪列表区域: %dx%d -> %s (%dx%d)",
                w, h, crop_box, crop_box[2] - crop_box[0], crop_box[3] - crop_box[1],
            )
            return list_path
        except Exception as e:
            logger.warning("裁剪列表区域失败，降级全图: %s", e)
            return full_screenshot_path

    def _calc_scroll_clicks(self, n_cards: int, all_skipped: bool) -> int:
        """滚动量（鼠标滚轮 click 数，1 click = 120px）

        = 本轮实际识别到的可见卡片数 × 卡片高度（全部重复时 ×1.5 确保越过重复区）。
        用 ceil 向上取整，保证滚动像素 ≥ 一整屏卡片高度（round 会少滚半张卡，
        导致下一轮列表头部残留上一轮已处理过的卡片）。
        以 VLM 实际识别数为准，天然适配任意窗口大小/分辨率，
        避免 card_height 校准失真时可见数被低估导致滚动不足。
        """
        import math
        card_h = self._card_height or 151
        mult = 1.5 if all_skipped else 1.0
        return max(3, math.ceil(n_cards * card_h * mult / 120))

    def _is_pos_in_window(self, x: int, y: int) -> bool:
        """判断屏幕坐标是否落在 Boss 窗口矩形内（窗口不可用时视为在窗口内）"""
        rect = self.browser.get_window_rect()
        if not rect:
            return True
        wl, wt, wr, wb = rect
        return wl <= x <= wr and wt <= y <= wb

    def _capture_detail_fp(self):
        """截取详情面板指纹：窗口右半面板区，全分辨率灰度图

        用于点击卡片前后比对——详情面板切换（职位名/薪资/描述变化）会
        产生大量像素级差异；点击被浮层吞掉时面板完全不变。

        多屏关键：必须用 ImageGrab.grab(all_screens=True) 抓整个虚拟屏
        再按虚拟屏原点偏移裁剪（与 take_window_screenshot 同姿势）。
        带 bbox 的 grab 只截主屏，Boss 窗口在副屏时截到全黑图——
        fp_before/fp_after 恒为全黑、diff=0，导致所有职位被误判
        "详情未切换"而跳过（v3.3.18/3.3.19 的连环误杀根因）。
        """
        try:
            rect = self.browser.get_window_rect()
            if not rect:
                return None
            wl, wt, wr, wb = rect
            x0 = wl + int((wr - wl) * 0.52)   # 详情面板区（跳过左侧职位列表）
            x1 = wl + int((wr - wl) * 0.98)   # 避开右侧滚动条
            y0 = wt + int((wb - wt) * 0.10)   # 跳过浏览器标签栏/地址栏
            y1 = wt + int((wb - wt) * 0.90)
            try:
                import win32api
                import win32con
                vs_left = win32api.GetSystemMetrics(win32con.SM_XVIRTUALSCREEN)
                vs_top = win32api.GetSystemMetrics(win32con.SM_YVIRTUALSCREEN)
            except Exception:
                vs_left, vs_top = 0, 0
            from PIL import ImageGrab
            full = ImageGrab.grab(all_screens=True)
            fp = full.crop(
                (x0 - vs_left, y0 - vs_top, x1 - vs_left, y1 - vs_top)
            ).convert("L")
            # 全黑防御：截图异常时（如区域错到屏幕外/锁屏）宁可跳过
            # 验证也不能让全黑 vs 全黑 = "无变化" 误杀所有职位
            stat = fp.resize((32, 32)).getextrema()
            if stat[1] < 8:  # 最亮像素都接近纯黑 → 异常图
                logger.warning("[detail-fp] 指纹截图疑似全黑(最大亮度=%d)，跳过本次验证", stat[1])
                return None
            return fp
        except Exception as e:
            logger.debug("[detail-fp] 指纹截图失败(跳过验证): %s", e)
            return None

    @staticmethod
    def _detail_same(fp1, fp2, thr: float = 0.005) -> bool:
        """像素级比对：显著变化(|Δ|≥15)的像素占比 < 0.5% 视为同一画面(未切换)

        典型量级：不同职位详情切换 ≈ 1%~10% 像素显著变化；
        点击落空(面板静止) ≈ 0~0.1%。0.5% 阈值两侧均有充分余量。
        """
        from PIL import ImageChops
        if fp1.size != fp2.size:
            return False
        diff = ImageChops.difference(fp1, fp2)
        changed = sum(diff.histogram()[15:])
        return changed < fp1.width * fp1.height * thr

    def _detect_card_grid(
        self, screenshot_path: str, n_jobs: int = 0, y_match: bool = False
    ) -> Optional[list[int]]:
        """像素级检测职位卡片网格（行能量 + 自相关主周期 + 低谷网格对齐）

        解决 card_start_y / card_height 双重漂移导致的点击错位：
        - 校准 card_start_y 在列表顶部出现筛选条等 UI 时整体下移（实测漂移 50px）
        - 自愈公式被 VLM 多报的卡片数带偏（真实 150px 被修成 126px）
        - 两者叠加：中间卡片推算点落到上一张（刚投递过）卡片上，
          点「立即沟通」实为「继续沟通」→ 跳 chat

        原理：卡片间有分隔线（水平能量低谷），卡内文字行噪声以卡片高度为
        周期重复 → 对行能量序列做自相关求主周期（=卡片高度），再把低谷
        点对齐到主周期网格上得到每张卡的 top 边界。点击点取卡片几何中心，
        天然免疫起始点漂移。

        Returns:
            每张卡片的 top 屏幕 Y 坐标列表（点击中心 = top + h//2），
            检测失败返回 None（调用方回退校准推算逻辑）
        """
        try:
            if not self.browser._cached_card_start:
                return None
            rect = self.browser.get_window_rect()
            if not rect:
                return None
            from PIL import Image
            img = Image.open(screenshot_path).convert("L")
            w, h = img.size
            px = img.load()
            wl, wt, _wr, _wb = rect
            # 屏幕坐标 → 截图坐标
            sx = self.browser._cached_card_start[0] - wl
            sy = self.browser._cached_card_start[1] - wt
            # 列表 x 分析区域：卡片点击列左右各 200px
            x0, x1 = max(0, sx - 200), min(w, sx + 200)
            # y 分析区域：card_start 上方 60px 起到窗口底（覆盖列表头漂移）
            y_start, y_end = max(0, sy - 60), h - 30
            if y_end - y_start < 300 or x1 - x0 < 100:
                return None
            # 行能量：相邻行差分绝对值和（水平边缘强度）
            energies = []
            for y in range(y_start, y_end):
                e = 0
                for x in range(x0, x1, 3):
                    e += abs(px[x, y] - px[x, y + 1])
                energies.append(e)
            n = len(energies)
            # 平滑（窗口 9，抗单行噪声）
            sm = []
            for i in range(n):
                lo, hi = max(0, i - 4), min(n, i + 5)
                sm.append(sum(energies[lo:hi]) / (hi - lo))
            mean = sum(sm) / n
            var = sum((v - mean) ** 2 for v in sm) / n
            if var <= 0:
                return None
            # 自相关求主周期（卡片高度 100~260）
            best_lag, best_r = 0, 0.0
            for lag in range(100, min(261, n)):
                cov = sum((sm[i] - mean) * (sm[i + lag] - mean) for i in range(n - lag))
                r = cov / (var * (n - lag))
                if r > best_r:
                    best_r, best_lag = r, lag
            if best_lag == 0 or best_r < 0.3:
                return None  # 无显著周期（页面可能未加载/弹窗遮挡）
            card_h = best_lag
            # 低谷段（卡片分隔线候选）：平滑能量 < 中位数 * 0.55 的连续段
            import statistics
            med = statistics.median(energies)
            seps = []
            in_gap, gs = False, 0
            for i in range(n):
                if sm[i] < med * 0.55:
                    if not in_gap:
                        gs, in_gap = i, True
                else:
                    if in_gap:
                        if i - gs >= 3:
                            seps.append(y_start + (gs + i) // 2)
                        in_gap = False
            if len(seps) < 2:
                return None
            # 网格对齐：以每个低谷为相位候选，选与主周期网格重合低谷最多的相位
            tol = card_h * 0.25
            best_phase, best_hits = None, 0
            for phi in seps:
                hits = sum(
                    1 for s in seps
                    if abs((s - phi) % card_h) <= tol
                    or card_h - ((s - phi) % card_h) <= tol
                )
                if hits > best_hits:
                    best_hits, best_phase = hits, phi
            if best_phase is None or best_hits < 2:
                return None
            # 从相位起点收集网格点（截距对齐），相邻间距 ≈ card_h
            aligned = [s for s in seps if s == best_phase or
                       abs((s - best_phase) % card_h) <= tol or
                       card_h - ((s - best_phase) % card_h) <= tol]
            aligned.sort()
            # 最长一致链条：从每个候选起点构建"相邻间距≈card_h"的链条，取最长。
            # 首卡上方的背景低谷可能与网格相位巧合对齐（概率≈2tol/card_h≈50%），
            # 若固定从 aligned[0] 出发构建，幻影点会立即截断链条（间距≠card_h）
            # → 返回 None → 回退有漂移风险的校准推算。
            # 注意：相位对齐的首部幻影点会多算一张卡（实测 top=169 幻影），
            # 位置索引模式下会导致全体 idx 错位一位（识别晔生科技点到易唐信），
            # Y 匹配模式（card_center 就近匹配）下幻影卡匹配不到职位、永不被点击。
            grid = []
            for start_i, s0 in enumerate(aligned):
                chain = [s0]
                for s in aligned[start_i + 1:]:
                    if abs(s - chain[-1] - card_h) < tol:
                        chain.append(s)
                    elif s - chain[-1] < card_h - tol:
                        continue  # 同一卡内的噪声低谷（网格重合但间距不足一周期）
                    else:
                        break
                if len(chain) > len(grid):
                    grid = chain
            if len(grid) < 2:
                return None
            # 第一张卡 top = 第一个网格点 - card_h（网格点是卡片间分隔线，
            # 回推一格即第一张卡顶部；周期已由多个低谷交叉验证，可信）
            first_top = grid[0] - card_h
            tops_shot = [first_top] + grid
            # 补充末尾部分可见的卡片：最后边界 + card_h 的点击中心仍在窗口内才加
            last_top = tops_shot[-1] + card_h
            if last_top + card_h // 2 <= y_end:
                tops_shot.append(last_top)
            # 转屏幕坐标。过滤条件：点击中心必须在 Boss 窗口纵向范围内。
            # 注意不能用 y_start 上界过滤首卡：card_start_y 校准值可能漂到
            # 首卡底部附近（实测漂移 139px），首卡真实 top 可远高于 y_start，
            # 误杀会导致网格从第二张卡开始 → idx 整体错位一位。
            # 首部幻影点无需过滤：相位对齐的幻影点击中心数学上必然落在
            # 第一张真实卡片内（见上方最长链条注释），越窗幻影被本过滤兜住。
            tops_screen = [
                t + wt for t in tops_shot
                if rect[1] <= t + wt + card_h // 2 <= rect[3]
            ]
            if len(tops_screen) < 2:
                return None
            # 数量合理性（仅位置索引模式）：网格数 < VLM 识别数 = 网格漏检
            # （危险，可能整体错位）→ 回退校准推算。
            # Y 匹配模式不回退：多出的 VLM 职位就近匹配不到网格卡会安全跳过
            # （no_position），比回退到可能漂移的校准推算更安全
            if n_jobs and len(tops_screen) < n_jobs and not y_match:
                logger.info(
                    "[card-grid] 检测到 %d 张卡 < VLM 识别 %d 张，网格疑似漏检，回退",
                    len(tops_screen), n_jobs,
                )
                return None
            if n_jobs and len(tops_screen) < n_jobs and y_match:
                logger.info(
                    "[card-grid] 检测到 %d 张卡 < VLM 识别 %d 张（Y匹配模式，"
                    "多余职位将安全跳过，不回退）",
                    len(tops_screen), n_jobs,
                )
            logger.info(
                "[card-grid] 像素检测成功: card_h=%d(自相关r=%.2f), %d张卡 top=%s",
                card_h, best_r, len(tops_screen), tops_screen,
            )
            # 半截首卡检测：首卡 top 若滚出列表顶，其点击中心会落进浏览器
            # 顶部 UI 区（标签栏/地址栏/列表头，约窗口顶+180px）。完整首卡
            # 中心实测 ≥ 247px（历史数据 top∈{172,192,200,201}+h/2）。
            # 阈值取窗口顶+190：完整卡不误杀（余量 57px），首卡可见部分
            # 不足约 115px（中心<190）时判定半截 → 本轮跳过 idx=0，
            # 避免 VLM 识别到半截卡标签但点击落在顶部 UI/点击落空导致乱点
            first_center = tops_screen[0] + card_h // 2
            self._first_card_partial = (first_center < wt + 190)
            if self._first_card_partial:
                logger.info(
                    "[card-grid] 首卡半截(点击中心y=%d < 窗口顶+190)，本轮跳过 idx=0",
                    first_center,
                )
            # 同步修正卡片高度缓存（供滚动量计算使用）
            self._card_height = card_h
            self.browser._cached_card_height = card_h
            return tops_screen
        except Exception as e:
            logger.warning("[card-grid] 像素检测异常(回退校准推算): %s", e)
            return None

    def _auto_fit_card_height(self, n_jobs: int) -> None:
        """用「可见卡片数 + 窗口几何」自愈修正卡片高度

        原理：VLM 只能识别截图内可见的卡片，n 个可见卡片中心从 card_start_y
        等距排布到窗口底部附近，故 h ≈ (win_bottom - card_start_y) / (n - 0.5)。

        只下调不上调：VLM 偶尔漏识别一张卡时 n 偏小、估算偏大，
        取多轮最小值可收敛到真实高度；仅当估算值小于当前值时才修正并写回缓存，
        保证数值单调收敛、不因单轮波动震荡。

        实测案例：校准值 193px（分辨率变化后失真），真实 160px →
        末尾卡片点击越出窗口（误点上一职位「继续沟通」跳 chat）、
        中间卡片点击错位到下一张卡、滚动量只滚 4.5 张卡。
        """
        if n_jobs < 2 or not self.browser._cached_card_start:
            return
        rect = self.browser.get_window_rect()
        if not rect:
            return
        y0 = self.browser._cached_card_start[1]
        win_bottom = rect[3]
        est = (win_bottom - y0) / (n_jobs - 0.5)
        if not (100 <= est <= 260):
            # 异常几何（card_start 不在窗口内/窗口过小），不修正
            logger.debug("卡片高度自愈跳过: est=%.1f 超出合理范围", est)
            return
        est_int = int(est)
        if est_int < self._card_height:
            logger.info(
                "[自愈] 卡片高度修正: %d → %d（%d 个可见卡片, card_start_y=%d, 窗口底=%d）",
                self._card_height, est_int, n_jobs, y0, win_bottom,
            )
            self._card_height = est_int
            # 写回缓存：后续轮直接用修正值，避免每轮反复修正
            self.browser._cached_card_height = est_int

    def _estimate_card_height(self, jobs: list[dict]) -> None:
        """从 VLM 识别的 card_center Y 坐标间距估算卡片高度

        如果 VLM 返回了多个卡片的 card_center，取相邻 Y 坐标差值的中位数。
        估算失败则保持默认值 120 像素。
        """
        if len(jobs) < 2:
            return
        y_coords = []
        for job in jobs:
            cc = job.get("card_center")
            if cc and isinstance(cc, list) and len(cc) == 2:
                y_coords.append(int(cc[1]))
        if len(y_coords) < 2:
            return
        y_coords.sort()
        diffs = [y_coords[i + 1] - y_coords[i] for i in range(len(y_coords) - 1)]
        diffs = [d for d in diffs if 50 < d < 500]  # 过滤异常值
        if diffs:
            import statistics
            median_diff = int(statistics.median(diffs))
            if 80 < median_diff < 300:
                self._card_height = median_diff
                logger.info("卡片高度估算: %d 像素（从 %d 个卡片的间距）", median_diff, len(diffs))

    def _find_stay_button(
        self, screenshot_path: str, attempt: int, for_verify: bool = False
    ) -> dict:
        """定位「留在此页」按钮：全屏视觉优先 → 中下方区域裁剪 → 中心点兜底

        基于 Boss 直聘实际截图分析：
        - 「现在沟通」按钮在屏幕上方（y ≈ 0.27）
        - 「留在此页」按钮在屏幕中下方偏左（x ≈ 0.29, y ≈ 0.62）
        - 九宫格中心格 (1/3,1/3,2/3,2/3) 不包含「留在此页」按钮（x<1/3）
        - 因此裁剪兜底改用中下方大区域 (0, 0.4, 0.7, 0.9) 覆盖按钮实际位置

        用户要求：
        - 如果全屏视觉无法定位到按钮，就用九宫格的方式去定位
        - 如果第一次的二分屏幕会影响，那就想办法重置再拿九宫格中心
        - 每个步骤都重置（每次调用都基于新截图，不依赖之前的状态）

        Args:
            screenshot_path: 截图路径（每步重新截图传入）
            attempt: 重试序号（用于日志）
            for_verify: True 表示用于"确认弹窗是否关闭"（不使用中心点兜底，
                        避免误判：确认阶段必须真正找到按钮才算未关闭）

        Returns:
            {"found": bool, "button_center": [x,y], "source": "ocr"/"vlm"/"center"/"none"}
        """
        # 1. 全屏视觉优先（OCR + VLM，不裁剪）
        logger.info("[第%d次] 全屏定位「留在此页」", attempt)
        full_result = self.vlm.find_button_accurate(
            screenshot_path, "留在此页",
            ocr_engine=self.ocr,
            crop_ratio=None,  # 全屏搜索
            fallback_to_center=False,
        )
        if full_result.get("found") and full_result.get("button_center"):
            logger.info(
                "[第%d次] 全屏定位「留在此页」成功: source=%s, center=%s",
                attempt, full_result.get("source"), full_result.get("button_center"),
            )
            return full_result

        # 2. 全屏找不到 → 中下方区域裁剪（基于实际布局：按钮在 x≈0.29, y≈0.62）
        # 裁剪范围 (0, 0.4, 0.7, 0.9) 覆盖「留在此页」按钮的实际位置
        logger.info("[第%d次] 全屏未找到「留在此页」，降级中下方区域裁剪", attempt)
        crop_result = self.vlm.find_button_accurate(
            screenshot_path, "留在此页",
            ocr_engine=self.ocr,
            crop_ratio=(0.0, 0.4, 0.7, 0.9),  # 中下方大区域，覆盖按钮实际位置
            # 确认阶段不使用中心点兜底：必须真正找到按钮才算未关闭
            # 点击阶段使用中心点兜底：弹窗在中下方，中心点大概率命中
            fallback_to_center=not for_verify,
        )
        if crop_result.get("found") and crop_result.get("button_center"):
            logger.info(
                "[第%d次] 中下方裁剪定位「留在此页」: source=%s, center=%s",
                attempt, crop_result.get("source"), crop_result.get("button_center"),
            )
        return crop_result

    def _close_popup_with_retry(
        self, iteration: int, idx: int, company: str, title: str
    ) -> bool:
        """关闭弹窗卡片：点击「留在此页」按钮

        策略（用户要求：全屏视觉优先 → 九宫格中心 → 中心点兜底 → 每步重置）：
        1. 每次重试都重新截图（重置状态，避免上一步的裁剪/二分屏幕影响）
        2. 全屏视觉找「留在此页」→ 找不到降级九宫格中心裁剪 → 仍找不到用中心点兜底
        3. 点击后重新截图确认弹窗是否关闭
        4. 未关闭则重试，多次失败 ESC 兜底

        Returns:
            True 表示弹窗已关闭（点击成功或 ESC 兜底）
        """
        max_retries = 3
        for attempt in range(1, max_retries + 1):
            # 1. 重新截图（每次重置，不依赖之前的状态）
            popup_shot = self.browser.take_window_screenshot(
                filename=f"popup_{iteration}_{idx}_{attempt}.png"
            )
            if not popup_shot:
                logger.warning("[第%d次] 弹窗截图失败", attempt)
                time.sleep(0.3)
                continue

            # 2. 定位「留在此页」按钮：全屏优先 → 九宫格中心裁剪 → 中心点兜底
            stay_result = self._find_stay_button(popup_shot, attempt, for_verify=False)

            if not stay_result.get("found") or not stay_result.get("button_center"):
                logger.warning("[第%d次] 未找到「留在此页」按钮", attempt)
                time.sleep(0.3)
                continue

            # 3. 点击按钮
            stay_sx = int(stay_result["button_center"][0])
            stay_sy = int(stay_result["button_center"][1])
            source = stay_result.get("source", "unknown")
            stay_x, stay_y = self.browser.screenshot_to_screen(stay_sx, stay_sy)
            self.action.click(
                stay_x, stay_y,
                description=f"留在此页(第{attempt}次,src={source})/{company}/{title}",
            )
            time.sleep(0.5)  # 等待卡片关闭

            # 4. 重新截图确认弹窗是否关闭（重置）
            verify_shot = self.browser.take_window_screenshot(
                filename=f"popup_verify_{iteration}_{idx}_{attempt}.png"
            )
            if not verify_shot:
                logger.warning("[第%d次] 确认截图失败，假定已关闭", attempt)
                return True

            # 确认阶段：for_verify=True，不使用中心点兜底
            # 必须真正找到「留在此页」按钮才算弹窗未关闭
            verify_result = self._find_stay_button(verify_shot, attempt, for_verify=True)
            if not verify_result.get("found"):
                logger.info(
                    "[第%d次] 弹窗已关闭 (点击 source=%s)", attempt, source
                )
                return True

            logger.warning(
                "[第%d次] 弹窗仍在屏幕上（verify source=%s），重试",
                attempt, verify_result.get("source"),
            )

        # 多次重试仍未关闭，ESC 兜底
        logger.warning("多次重试未能关闭弹窗，尝试 ESC: %s/%s", company, title)
        self.action.press_key("Escape")
        time.sleep(0.3)
        return True  # ESC 后假定关闭，继续投递

    def _process_one_job(self, job: dict, iteration: int, idx: int) -> bool:
        """处理单个职位：filter → score → click → record

        Returns:
            True = 处理中发生了页面恢复（chat 跳转等），本轮应终止并重新截图识别
        """
        company = job.get("company", "") or ""
        title = job.get("title", "") or ""
        salary = job.get("salary", "") or ""
        city = job.get("city", "") or ""
        tags = job.get("tags") or []

        logger.info(
            "[job] iter=%d idx=%d 公司=%s 职位=%s 薪资=%s 城市=%s",
            iteration, idx, company, title, salary, city,
        )

        with self._lock:
            self._stats["total_scanned"] += 1

        # 1. 筛选
        filter_result = self.filter.check(job)
        if filter_result["should_skip"]:
            skip_reason = filter_result["skip_reason"]
            logger.info(
                "[job] iter=%d idx=%d %s/%s → 跳过(reason=%s, matched=%s)",
                iteration, idx, company, title, skip_reason,
                filter_result.get("matched_keyword"),
            )
            self._record_skip(
                company, title, salary, city, tags,
                skip_reason=skip_reason, iteration=iteration, idx=idx,
                matched=filter_result.get("matched_keyword"),
            )
            with self._lock:
                self._stats["total_skipped"] += 1
                if skip_reason == "blacklist":
                    self._stats["blacklist_skipped"] += 1
                elif skip_reason == "duplicate":
                    self._stats["duplicate_skipped"] += 1
                elif skip_reason in ("salary_high", "salary_low"):
                    self._stats["salary_skipped"] += 1
                elif skip_reason == "headhunter":
                    self._stats["headhunter_skipped"] += 1
                elif skip_reason == "agent":
                    self._stats["agent_skipped"] += 1
                elif skip_reason == "city":
                    self._stats["city_skipped"] += 1
            return False

        # 2. 评分
        score_result = self.scorer.score_job(job)
        logger.info(
            "[job] iter=%d idx=%d %s/%s → 评分=%d, should_apply=%s, excluded=%s, reasons=%s",
            iteration, idx, company, title,
            score_result["score"], score_result["should_apply"],
            score_result.get("excluded"), score_result.get("reasons"),
        )
        if not score_result["should_apply"]:
            skip_reason = "excluded" if score_result["excluded"] else "low_score"
            logger.info(
                "[job] iter=%d idx=%d %s/%s → 跳过(reason=%s, score=%d)",
                iteration, idx, company, title, skip_reason, score_result["score"],
            )
            self._record_skip(
                company, title, salary, city, tags,
                skip_reason=skip_reason, iteration=iteration, idx=idx,
                score=score_result, matched=score_result.get("excluded_by"),
            )
            with self._lock:
                self._stats["total_skipped"] += 1
                if skip_reason == "excluded":
                    self._stats["excluded_skipped"] += 1
                else:
                    self._stats["low_score_skipped"] += 1
            return False

        # 3. 三步点击流程：点击卡片 → 立即沟通 → 留在此页
        # 优先用本轮像素检测的卡片网格（_card_tops）：点击点 = 卡片几何中心
        # （top + h//2），天然免疫 card_start_y / card_height 双重漂移
        # 兜底：校准的 card_start + idx * card_height 推算
        logger.info("[job] iter=%d idx=%d %s/%s → 通过筛选+评分，开始三步点击",
                     iteration, idx, company, title)
        if getattr(self, "_card_tops", None) and self.browser._cached_card_start:
            import random
            cs = self.browser._cached_card_start
            card_h = self._card_height or 150
            top = None
            # Y 坐标匹配（优先）：job 的 VLM card_center 屏幕 Y 就近匹配
            # 网格卡中心，容差 0.45*card_h（相邻卡中心相距 card_h，不会误配邻卡）。
            # 免疫索引错位：网格幻影卡匹配不到职位永不被点、
            # VLM 漏识别的卡不被使用、VLM 幻觉职位匹配不到卡被跳过
            center_y = job.get("_center_screen_y")
            if getattr(self, "_jobs_y_matchable", False) and isinstance(center_y, int):
                best_i, best_d = None, card_h * 0.45
                for i, t in enumerate(self._card_tops):
                    d = abs(t + card_h // 2 - center_y)
                    if d < best_d:
                        best_i, best_d = i, d
                if best_i is None:
                    # 容差内无匹配：区分「VLM 半卡误差」与「真幻觉」——
                    # 中心仍在网格范围内（首卡顶 ≤ y ≤ 末卡顶+卡高）说明职位
                    # 就在屏上，只是 VLM 的 y 估偏了半张卡（实测：中康数字
                    # y=496 落在卡中心 422/572 正中间，容差 0.45h 拦下），
                    # 就近吸附继续投；网格范围外才是真幻觉（如 y=2000）
                    first_top, last_bottom = self._card_tops[0], self._card_tops[-1] + card_h
                    if first_top <= center_y <= last_bottom:
                        best_i = min(
                            range(len(self._card_tops)),
                            key=lambda i: abs(self._card_tops[i] + card_h // 2 - center_y),
                        )
                        best_d = abs(self._card_tops[best_i] + card_h // 2 - center_y)
                        logger.warning(
                            "[job] iter=%d idx=%d %s/%s → VLM坐标偏差% dpx（超过容限但职位在网格内），"
                            "就近吸附网格卡#%d 继续投递",
                            iteration, idx, company, title, int(best_d), best_i,
                        )
                    else:
                        logger.warning(
                            "[job] iter=%d idx=%d %s/%s → Y匹配失败(中心y=%d 超出网格范围 %d~%d)，"
                            "疑似VLM幻觉职位，跳过",
                            iteration, idx, company, title, center_y,
                            int(first_top), int(last_bottom),
                        )
                        self._record_skip(
                            company, title, salary, city, tags,
                            skip_reason="no_position", iteration=iteration, idx=idx,
                            score=score_result,
                        )
                        with self._lock:
                            self._stats["total_skipped"] += 1
                        return False
                top = self._card_tops[best_i]
                # 匹配卡半截检测：点击中心落在浏览器顶部 UI 区（列表头）
                # 则该卡过半滚出列表顶，点击不可靠 → 跳过
                rect = self.browser.get_window_rect()
                if rect and top + card_h // 2 < rect[1] + 190:
                    logger.info(
                        "[job] iter=%d idx=%d %s/%s → 匹配卡半截(中心y=%d < 窗口顶+190)，跳过",
                        iteration, idx, company, title, top + card_h // 2,
                    )
                    self._record_skip(
                        company, title, salary, city, tags,
                        skip_reason="no_position", iteration=iteration, idx=idx,
                        score=score_result,
                    )
                    with self._lock:
                        self._stats["total_skipped"] += 1
                    return False
                logger.info(
                    "[job] iter=%d idx=%d %s/%s → Y匹配网格卡#%d(top=%d, 中心距%dpx)",
                    iteration, idx, company, title, best_i, top, int(best_d),
                )
                trace.info(
                    "[YMATCH] iter=%d idx=%d %s/%s job_center=%d → grid#%d top=%d delta=%d",
                    iteration, idx, company, title, center_y, best_i, top, int(best_d),
                )
            else:
                # 位置索引模式（VLM 未返回 card_center 的兜底）：
                # idx 超出网格范围（VLM 多识别了网格外的卡）时直接跳过，
                # 不回退校准推算（推算坐标可能漂移导致错位点击）
                if idx >= len(self._card_tops):
                    logger.warning(
                        "[job] iter=%d idx=%d %s/%s → 超出像素网格范围(%d张)，跳过待下轮",
                        iteration, idx, company, title, len(self._card_tops),
                    )
                    self._record_skip(
                        company, title, salary, city, tags,
                        skip_reason="no_position", iteration=iteration, idx=idx,
                        score=score_result,
                    )
                    with self._lock:
                        self._stats["total_skipped"] += 1
                    return False
                top = self._card_tops[idx]
            card_x = cs[0] + random.randint(-5, 5)
            card_y = top + card_h // 2 + random.randint(-2, 2)  # 卡片几何中心
            # 四角坐标日志（排查用）：Y 边界 = 像素网格精确值；
            # X 边界 = 点击列±20 安全区（真实左右边界受卡片内容干扰无法
            # 像素检测，但卡片实际宽约 380px，校准列居中，±20 必在卡内）
            logger.info(
                "[card-rect] iter=%d idx=%d %s/%s 四角: 左上(%d,%d) 右上(%d,%d) 左下(%d,%d) 右下(%d,%d) "
                "[Y=网格精确 top=%d h=%d, X=点击列±20安全区] → 点击(%d,%d) 应在四角内",
                iteration, idx, company, title,
                card_x - 20, top, card_x + 20, top,
                card_x - 20, top + card_h, card_x + 20, top + card_h,
                top, card_h, card_x, card_y,
            )
            logger.info(
                "[job] iter=%d idx=%d 用像素网格定位卡片: top=%d, h=%d → 点击中心 (%d, %d)",
                iteration, idx, top, card_h, card_x, card_y,
            )
            trace.info(
                "[CALC] iter=%d idx=%d %s/%s mode=%s top=%d h=%d → 点击(%d,%d)",
                iteration, idx, company, title,
                "ymatch" if getattr(self, "_jobs_y_matchable", False) and isinstance(job.get("_center_screen_y"), int) else "index",
                top, card_h, card_x, card_y,
            )
        elif self.browser._cached_card_start:
            cs = self.browser._cached_card_start
            import random
            card_x = cs[0] + random.randint(-5, 5)
            est_top = cs[1] + idx * self._card_height
            card_y = est_top + self._card_height // 2 + random.randint(-2, 2)
            # 四角坐标日志（排查用，兜底推算路径）：Y 边界 = 校准值推算
            # （可能漂移），X 边界 = 点击列±20 安全区
            logger.info(
                "[card-rect] iter=%d idx=%d %s/%s 四角(兜底推算): 左上(%d,%d) 右上(%d,%d) 左下(%d,%d) 右下(%d,%d) "
                "[Y=校准推算 top=%d h=%d, X=点击列±20安全区] → 点击(%d,%d)",
                iteration, idx, company, title,
                card_x - 20, est_top, card_x + 20, est_top,
                card_x - 20, est_top + self._card_height, card_x + 20, est_top + self._card_height,
                est_top, self._card_height, card_x, card_y,
            )
            logger.info(
                "[job] iter=%d idx=%d 用校准坐标推算卡片(兜底): card_start=%s, height=%d → (%d, %d)",
                iteration, idx, cs, self._card_height, card_x, card_y,
            )
        else:
            # 无校准坐标 → 降级用 VLM 的 card_center
            card_center = job.get("card_center")
            if not card_center or len(card_center) != 2:
                logger.warning(
                    "[job] iter=%d idx=%d %s/%s → 无 card_center 且无校准坐标，跳过",
                    iteration, idx, company, title,
                )
                self._record_skip(
                    company, title, salary, city, tags,
                    skip_reason="no_position", iteration=iteration, idx=idx,
                    score=score_result,
                )
                with self._lock:
                    self._stats["total_skipped"] += 1
                return False
            card_sx, card_sy = int(card_center[0]), int(card_center[1])
            card_x, card_y = self.browser.screenshot_to_screen(card_sx, card_sy)
            logger.info("[job] iter=%d idx=%d 用 VLM card_center 降级: (%d,%d) → (%d,%d)",
                         iteration, idx, card_sx, card_sy, card_x, card_y)

        # 坐标越界校验：卡片推算位置必须落在 Boss 窗口内
        # card_height 校准偏大时，末尾卡片的推算坐标会越过窗口底部（点击落空），
        # 详情面板停留在上一个已投职位，「立即沟通」坐标实际点到「继续沟通」
        # → 直接跳 chat 页。越界则跳过该职位，滚动后下轮在可见位置再处理。
        if not self._is_pos_in_window(card_x, card_y):
            logger.warning(
                "[job] iter=%d idx=%d %s/%s → 卡片坐标(%d,%d)越出Boss窗口(%s)，跳过",
                iteration, idx, company, title, card_x, card_y,
                self.browser.get_window_rect(),
            )
            self._record_skip(
                company, title, salary, city, tags,
                skip_reason="no_position", iteration=iteration, idx=idx,
                score=score_result,
            )
            with self._lock:
                self._stats["total_skipped"] += 1
            return False

        logger.info("[job] iter=%d idx=%d %s/%s → 步骤1: 点击卡片 (%d, %d)",
                     iteration, idx, company, title, card_x, card_y)
        # 悬浮窗实时反馈：开始投递这家 + 即将点击的卡片坐标
        self._update_plan(company, title, "applying")
        self._set_step(f"投递 {company}：点击职位卡片 ({card_x}, {card_y})")
        # 监听器检查点：上一职位处理期间（弹窗等待/页面加载）页面可能已
        # 离开 jobs → 此时点击卡片会落在错误页面上，必须先恢复
        if self._check_violation_and_recover(f"点卡片前(iter={iteration},idx={idx})"):
            return True  # 页面已重置，主循环丢弃剩余旧识别结果
        # 1b. 详情切换验证（点击前后比对）：点击后详情面板无任何变化 =
        # 点击被弹窗残留/浮层吞掉，直接点「立即沟通」会点到上一职位的
        # 「继续沟通」→ 跳 chat。变化 = 切换成功。重试一次，仍无变化则跳过。
        # dry_run 模拟点击不产生真实变化，跳过验证。
        # 恢复后的第一次点击豁免（Boss 自动选中第一张卡时面板已显示目标）。
        fp_before = None
        if not self.dry_run and not self._skip_fp_check_next:
            fp_before = self._capture_detail_fp()
        self._skip_fp_check_next = False
        self.action.click(card_x, card_y, description=f"点击职位卡片({company}/{title})")
        time.sleep(1.0)  # 等待详情页加载

        if fp_before is not None:
            fp_after = self._capture_detail_fp()
            if fp_after is not None and self._detail_same(fp_before, fp_after):
                logger.warning(
                    "[job] iter=%d idx=%d %s/%s → 详情未切换(疑似点击落空)，重试点击卡片",
                    iteration, idx, company, title,
                )
                self.action.click(card_x, card_y, description=f"重试点击职位卡片({company}/{title})")
                time.sleep(1.2)
                fp_after = self._capture_detail_fp()
                if fp_after is None or self._detail_same(fp_before, fp_after):
                    logger.warning(
                        "[job] iter=%d idx=%d %s/%s → 重试后详情仍未切换，跳过该职位",
                        iteration, idx, company, title,
                    )
                    self._record_skip(
                        company, title, salary, city, tags,
                        skip_reason="no_position", iteration=iteration, idx=idx,
                        score=score_result,
                    )
                    with self._lock:
                        self._stats["total_skipped"] += 1
                    return False

        # 3b. 点击「立即沟通」——缓存坐标直接点，闭眼点，不判断按钮文本
        # 设计哲学（见 docs/basic_flow.md）：坐标=免判断，兜底=监听器+点击后检测。
        # 幽灵职位（按钮是「继续沟通」）点了会跳 chat → 下方的 is_on_chat_page
        # 检测（UIAutomation 读地址栏，毫秒级）记 duplicate 并恢复，无需 OCR 判断。
        # 历史教训：OCR 按钮文本验证每职位多花 2~4 秒（本地 4b 模型推理×重试），
        # 且引入误杀分支——功能加越多 bug 越多，判断交给兜底机制。
        # 监听器检查点：点卡片后的等待期间（详情加载 1~2.2s）页面可能已
        # 离开 jobs（如点击落空触发跳转）→ 此时点「立即沟通」必错，先恢复
        if self._check_violation_and_recover(f"点立即沟通前(iter={iteration},idx={idx})"):
            return True  # 页面已重置，主循环丢弃剩余旧识别结果
        self._set_step(f"{company}：点击「立即沟通」...")
        if self.browser._cached_communicate_btn:
            logger.info("[job] iter=%d idx=%d %s/%s → 步骤2: 用缓存坐标点「立即沟通」",
                         iteration, idx, company, title)
            ok = self.browser.click_cached_button(
                self.action, "communicate",
                description=f"立即沟通({company}/{title},score={score_result['score']})",
            )
            if not ok:
                logger.warning("[job] iter=%d idx=%d %s/%s → 缓存坐标点击「立即沟通」失败，跳过",
                               iteration, idx, company, title)
                return False
        else:
            # 无缓存坐标 → 兜底用 OCR/VLM 定位（校准失败时）
            logger.warning("[job] iter=%d idx=%d %s/%s → 无缓存坐标，降级 OCR/VLM 定位「立即沟通」",
                           iteration, idx, company, title)
            detail_shot = self.browser.take_window_screenshot(filename=f"detail_{iteration}_{idx}.png")
            if not detail_shot:
                logger.error("[job] iter=%d idx=%d %s/%s → 详情页截图失败，跳过",
                             iteration, idx, company, title)
                self.action.press_key("Escape")
                time.sleep(0.3)
                return False
            btn_result = self.vlm.find_button_accurate(detail_shot, "立即沟通", ocr_engine=self.ocr, crop_ratio=(0.5, 0, 1, 0.5))
            if not btn_result.get("found") or not btn_result.get("button_center"):
                logger.warning("[job] iter=%d idx=%d %s/%s → 未找到「立即沟通」按钮，跳过",
                               iteration, idx, company, title)
                self.action.press_key("Escape")
                time.sleep(0.3)
                return False
            btn_sx, btn_sy = int(btn_result["button_center"][0]), int(btn_result["button_center"][1])
            btn_x, btn_y = self.browser.screenshot_to_screen(btn_sx, btn_sy)
            click_ok = self.action.click(btn_x, btn_y, description=f"立即沟通-OCR({company}/{title})")
            if not click_ok:
                logger.error(
                    "[job] iter=%d idx=%d %s/%s → ✗ 立即沟通点击失败(落点漂移)，本职位未投递",
                    iteration, idx, company, title,
                )
                self._record_skip(
                    company, title, salary, city, tags,
                    skip_reason="click_failed", iteration=iteration, idx=idx,
                )
                self._update_plan(company, title, "failed", "点击漂移未发出")
                with self._lock:
                    self._stats["total_skipped"] += 1
                    self._stats["click_failed"] = self._stats.get("click_failed", 0) + 1
                return False
        time.sleep(0.5)  # 等待页面跳转/弹窗加载

        # 3b-check. 检测是否跳转到了 chat 页面（UIAutomation 读地址栏 URL，比 VLM 快且准）
        if self.browser.is_on_chat_page():
            logger.warning(
                "[job] iter=%d idx=%d %s/%s → 点击后跳转到 chat 页面，该职位已沟通过",
                iteration, idx, company, title,
            )
            # 记录为重复跳过（已沟通过）
            self._record_skip(
                company, title, salary, city, tags,
                skip_reason="duplicate", iteration=iteration, idx=idx,
            )
            with self._lock:
                self._stats["total_skipped"] += 1
                self._stats["duplicate_skipped"] += 1
            # 统一恢复：导航到 jobs + 点击坐标5（避免 Alt+Left 回退到错误页面）
            self._recover_to_jobs_page(f"chat页面(iter={iteration},idx={idx})")
            # 返回 True：页面已被重置，本轮剩余旧识别结果全部作废，
            # 主循环应终止本轮，下一轮重新截图+识别
            return True

        # 3c. 点击「留在此页」关闭弹窗（用缓存坐标 + 5像素随机偏移，无需 OCR/VLM）
        if self.browser._cached_stay_btn:
            logger.info("[job] iter=%d idx=%d %s/%s → 步骤3: 用缓存坐标点「留在此页」",
                         iteration, idx, company, title)
            ok = self.browser.click_cached_button(
                self.action, "stay",
                description=f"留在此页({company}/{title})",
            )
            if not ok:
                logger.warning("[job] iter=%d idx=%d %s/%s → 缓存坐标点击「留在此页」失败，ESC 兜底",
                               iteration, idx, company, title)
                self.action.press_key("Escape")
            time.sleep(1.0)  # 等待弹窗关闭动画完成（0.5s 时下一卡片点击仍可能落弹窗上）
        else:
            # 无缓存坐标 → 降级用 _close_popup_with_retry
            logger.warning("[job] iter=%d idx=%d %s/%s → 无缓存坐标，降级 OCR/VLM 关闭弹窗",
                           iteration, idx, company, title)
            self._close_popup_with_retry(iteration, idx, company, title)

        # 4. 记录投递
        # 点击「立即沟通」时投递动作已触发（招呼语已发送）
        # 「留在此页」仅关闭弹窗卡片，不影响投递结果
        applied_ok = True
        final_status = "applied" if not self.dry_run else "dry_run"

        logger.info(
            "[job] iter=%d idx=%d %s/%s → ✓ 投递成功 (score=%d, dry_run=%s)",
            iteration, idx, company, title, score_result["score"], self.dry_run,
        )
        # 悬浮窗实时反馈：本家投递完成
        self._update_plan(company, title, "applied")
        self._set_step(f"✓ {company} 投递成功 (score={score_result['score']})")

        # dry_run 不写数据库，只更新内存统计
        if not self.dry_run:
            try:
                record_application(
                    company_name=company,
                    job_title=title,
                    salary=salary,
                    city=city,
                    job_score=score_result["score"],
                    score_reasons=score_result["reasons"],
                    status=final_status,
                    skip_reason=None,
                )
            except Exception as e:
                logger.error("记录 application 失败: %s", e)

        # 5. 更新统计（仅成功发送才计入 total_applied）
        if applied_ok:
            with self._lock:
                self._stats["total_applied"] += 1

        # 更新 daily_stats（dry_run 不写数据库）
        if not self.dry_run:
            try:
                date_str = datetime.now().strftime("%Y-%m-%d")
                increment_daily_stat(date_str, "total_scanned")
                if applied_ok:
                    increment_daily_stat(date_str, "total_applied")
                else:
                    increment_daily_stat(date_str, "total_skipped")
            except Exception as e:
                logger.warning("更新 daily_stats 失败: %s", e)

        decision = {
            "iteration": iteration,
            "idx": idx,
            "company": company,
            "title": title,
            "action": "applied" if applied_ok else "failed",
            "score": score_result["score"],
            "reasons": score_result["reasons"],
        }
        self._add_decision(decision)
        if applied_ok:
            logger.info(
                "✅ 投递: %s / %s (score=%d, iter=%d.%d)",
                company, title, score_result["score"], iteration, idx,
            )
        else:
            logger.warning(
                "⚠️ 投递未确认发送: %s / %s (iter=%d.%d)",
                company, title, iteration, idx,
            )
        return False

    def _record_skip(
        self,
        company: str, title: str, salary: str, city: str, tags: list,
        skip_reason: str, iteration: int, idx: int,
        score: dict | None = None, matched: str | None = None,
    ) -> None:
        """记录跳过事件到数据库 + 决策日志"""
        # 悬浮窗拟投列表同步：这家从"投递中"变为"跳过"
        # （filter/score 跳过的本来就不在列表里，更新无命中无副作用）
        self._update_plan(company, title, "skipped", skip_reason)
        self._set_step(f"⏭ {company} 跳过 (reason={skip_reason})")
        try:
            record_application(
                company_name=company,
                job_title=title,
                salary=salary,
                city=city,
                job_score=score.get("score") if score else None,
                score_reasons=score.get("reasons") if score else None,
                status="skipped",
                skip_reason=skip_reason,
            )
        except Exception as e:
            logger.error("记录 skip 失败: %s", e)

        # 更新 daily_stats
        try:
            date_str = datetime.now().strftime("%Y-%m-%d")
            increment_daily_stat(date_str, "total_scanned")
            increment_daily_stat(date_str, "total_skipped")
            if skip_reason == "blacklist":
                increment_daily_stat(date_str, "blacklist_skipped")
            elif skip_reason == "duplicate":
                increment_daily_stat(date_str, "duplicate_skipped")
            elif skip_reason == "low_score":
                increment_daily_stat(date_str, "low_score_skipped")
            elif skip_reason in ("salary_high", "salary_low"):
                increment_daily_stat(date_str, "salary_skipped")
            elif skip_reason == "headhunter":
                increment_daily_stat(date_str, "headhunter_skipped")
            elif skip_reason == "agent":
                increment_daily_stat(date_str, "agent_skipped")
            elif skip_reason == "city":
                increment_daily_stat(date_str, "city_skipped")
        except Exception as e:
            logger.warning("更新 daily_stats 失败: %s", e)

        decision = {
            "iteration": iteration,
            "idx": idx,
            "company": company,
            "title": title,
            "action": "skipped",
            "skip_reason": skip_reason,
            "matched": matched,
            "score": score.get("score") if score else None,
        }
        self._add_decision(decision)
        logger.info(
            "⏭️ 跳过: %s / %s (reason=%s, iter=%d.%d)",
            company, title, skip_reason, iteration, idx,
        )

    # ----------------- 内部：报表 -----------------

    def _finalize_daily_stats(self) -> None:
        """结束时更新 daily_stats 的 end_time"""
        date_str = datetime.now().strftime("%Y-%m-%d")
        ensure_daily_stats(date_str)
        from app.models.database import execute
        execute(
            "UPDATE daily_stats SET end_time = ? WHERE date = ?",
            (datetime.now().isoformat(timespec="seconds"), date_str),
        )

    def _generate_report(self) -> dict:
        """生成简易报表（写日志 + 返回字典；详细 HTML 报表留给 Phase 6）"""
        with self._lock:
            stats = dict(self._stats)

        date_str = datetime.now().strftime("%Y-%m-%d")
        try:
            db_stats = get_today_stats()
        except Exception:
            db_stats = {}

        report = {
            "date": date_str,
            "dry_run": self.dry_run,
            "started_at": self._started_at,
            "ended_at": self._ended_at or datetime.now().isoformat(timespec="seconds"),
            "worker_stats": stats,
            "db_stats": db_stats,
            "action_stats": self.action.stats(),
            "vlm_mode": self.vlm.mode,
        }

        logger.info("===== 投递报表 =====")
        logger.info("扫描: %d, 投递: %d, 跳过: %d",
                    stats["total_scanned"], stats["total_applied"], stats["total_skipped"])
        logger.info("黑名单跳过: %d, 去重跳过: %d, 低分跳过: %d, 排除跳过: %d, 薪资跳过: %d",
                    stats["blacklist_skipped"], stats["duplicate_skipped"],
                    stats["low_score_skipped"], stats["excluded_skipped"],
                    stats["salary_skipped"])
        logger.info("操作统计: %s", report["action_stats"])
        logger.info("===== 报表结束 =====")

        return report


# ----------------- 全局单例（任务级） -----------------

_active_worker: Optional[DeliveryWorker] = None
_worker_lock = threading.Lock()


def create_worker(dry_run: bool = False, max_iterations: int = 50) -> DeliveryWorker:
    """创建一个新的 Worker（使用默认依赖）"""
    from app.core.browser import get_default_browser
    from app.core.detector import get_default_detector
    from app.core.filter import get_default_filter
    from app.core.scorer import get_default_scorer
    from app.core.vlm import get_default_engine

    return DeliveryWorker(
        vlm=get_default_engine(),
        browser=get_default_browser(),
        detector=get_default_detector(),
        flt=get_default_filter(),
        scorer=get_default_scorer(),
        dry_run=dry_run,
        max_iterations=max_iterations,
    )


def get_active_worker() -> Optional[DeliveryWorker]:
    """获取当前活跃的 Worker"""
    with _worker_lock:
        return _active_worker


def set_active_worker(worker: Optional[DeliveryWorker]) -> None:
    """设置当前活跃的 Worker"""
    global _active_worker
    with _worker_lock:
        _active_worker = worker


def reset_active_worker() -> None:
    """清理活跃 Worker（任务完成后调用）"""
    global _active_worker
    with _worker_lock:
        _active_worker = None
