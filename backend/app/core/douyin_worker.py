"""抖音电脑版「评论区批量私信」Worker

抖音是一个状态机流程：

    feed(视频流) --点评论图标--> comments(评论面板)
       --> 点头像 --> profile(个人主页) --点私信--> dm(私信侧边栏)
       --> 输入并发送「你好」--> 返回评论面板 --> 下一个用户

设计要点：
- 每一步执行前用 VLM 识别当前状态，据此决定下一步动作（感知交给 VLM，决策交给状态机）。
- 固定按钮（评论图标/私信按钮/输入框/发送按钮）用 VLM + 局部裁剪定位，坐标即时换算，不缓存。
- 去重靠数据库（N 天内已私信用户跳过）+ 内存集合，双保险。
- dry_run 走同一套状态机代码路径，只是 ActionExecutor 不真实点击。
- status() 返回状态机运行字段，供前端/API 展示进度与统计。
"""
from __future__ import annotations

import random
import re
import sys
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Optional

import numpy as np
from PIL import Image, ImageDraw

from app.core.action import ActionExecutor
from app.core.browser import BrowserController
from app.core.vlm import VLMEngine
from app.models.database import (
    douyin_usernames_match,
    get_douyin_conversion_counts,
    get_douyin_today_count,
    is_douyin_uid_messaged_recently,
    is_douyin_user_messaged_recently,
    normalize_douyin_uid,
    normalize_douyin_username,
    record_douyin_click,
    record_douyin_message,
    update_douyin_click_result,
)
from app.services.config_service import get_douyin_params
from app.utils.logger import get_logger

logger = get_logger(__name__)

# 状态枚举
STATE_IDLE = "idle"
STATE_RUNNING = "running"
STATE_STOPPING = "stopping"
STATE_COMPLETED = "completed"
STATE_FAILED = "failed"

# 抖音界面状态
S_FEED = "feed"
S_COMMENTS = "comments"
S_PROFILE = "profile"
S_DM = "dm"
S_DM_INBOX = "dm_inbox"   # 像素分类内部状态：新会话点私信后的「消息」会话列表（分发时按 dm 处理）
S_LOGIN = "login"
S_CAPTCHA = "captcha"
S_OTHER = "other"

# 页面 → 允许动作契约：任何页面只允许执行本表对应的动作，越界一律先纠正回安全页面。
# 目的是防止误点后继续沿错误分支操作（例如评论区输入框被当成私信面板而发错人）。
PAGE_ACTION_CONTRACT: dict[str, str] = {
    S_FEED: "open_comments",            # 只点右侧评论图标；日期页返回失败期间只允许回主页
    S_COMMENTS: "pick_commenter",       # 只点展开链接/头像或滚动，绝不点私信/发送
    S_PROFILE: "dm_button_or_return",   # 发完只返回评论区；未发只点右上角私信按钮
    S_DM: "send_or_close",              # 仅 _dm_expected 时允许发送；after_send 只允许关闭
    S_DM_INBOX: "open_conversation",    # 仅 _dm_expected 时允许点第一行会话
    S_OTHER: "recover_only",            # 未知界面只允许纠正回退，不做业务点击
}

# 评论区折叠回复的展开入口：「展开2条回复」「展开4条回复」「展开更多」
_EXPAND_REPLY_DESC = (
    "评论区里带向下小箭头的「展开N条回复」或「展开更多」文字链接"
    "（位于某条评论下方、靠左，不是头像、昵称、回复按钮或点赞）"
)

_DEFAULT_DOUYIN_CONFIG: dict[str, Any] = {
    "message": "你好",
    "search_keyword": "",
    "intent_keywords": ["怎么买", "多少钱", "想要", "联系", "价格", "微信"],
    "exclude_intent_keywords": ["招聘", "兼职", "同行", "广告", "代发"],
    "intent_match_mode": "any",
    "intent_semantic_match": True,
    "video_keywords": [],
    "video_exclude_keywords": [],
    "video_match_mode": "any",
    "templates": [
        {
            "name": "截流话术1",
            "text": "{username}你好，看到你评论「{comment}」，我这边有同款，可以发你详细资料。",
        },
        {
            "name": "截流话术2",
            "text": "在{video}看到你的评论「{comment}」，需要的话我可以给你发一份介绍。",
        },
        {
            "name": "截流话术3",
            "text": "你好，刚好看到你在{video}的评论，有需要可以私信我发你详情。",
        },
    ],
    "template_strategy": "round_robin",
    # 主页身份筛选：默认全部关闭，打开后任一硬性条件不满足即跳过私信
    "profile_filter": {
        "works_enabled": False,
        "works_min": 20,
        "following_enabled": False,
        "following_min": 200,
        "followers_enabled": False,
        "followers_min": 100,
        "likes_enabled": False,
        "likes_min": 100,
        "douyin_id_enabled": False,
        "douyin_id_min_len": 9,
        # 第一个作品的发布日期需严格晚于该日期；为空或主页无作品时不生效
        "video_date_enabled": False,
        "video_date_min": "2026-01-01",
    },
    "daily_limit": 150,
    "dedup_days": 30,
    "max_iterations": 100,
    "click_jitter": 3,
    "click_delay": 0.06,       # 抖音点击前驻留延时（秒）
    "front_throttle": 1.2,     # 抖音窗口前置失败后 N 秒内不重复尝试
    "scroll_clicks": 7,        # 评论区每次向下滚动的滚轮步数（越大一次滚过的评论越多）
    "users_per_video": 5,      # 每个视频最多处理多少个头像；0 表示不自动切换视频
    "next_video_scroll_clicks": 1,  # 视频流下滑多少个滚轮步数算切到下一条视频
    # 「点头像 → 返回评论区准备点下一个」整个周期的随机时长控制
    "cycle_enabled": True,
    "cycle_min_seconds": 30,
    "cycle_max_seconds": 40,
    # wait 大部分是「等待界面切换」的最长超时：轮询像素状态一旦切换成功立即继续；
    # after_send 是发送后的固定等待（确保消息已发出）。
    "wait": {
        "after_click": 1.5,
        "after_open_comments": 2.0,
        "after_avatar": 2.5,
        "after_private_msg": 2.5,
        "after_send": 0.7,
        "after_next_video": 1.0,   # 视频流下滑切换视频后的等待
        # 消息列表异步加载：点私信后目标用户需数秒才刷新到第一行，
        # 固定等这段时间再点第一行，避免误点上一次的旧会话（主页 A/私信 B 错位）。
        "inbox_settle": 2.2,
    },
    "crop": {
        "comment_panel": [0.70, 0.0, 1.0, 1.0],
        "profile_works": [0.0, 0.28, 0.55, 0.85],
        "video_date": [0.0, 0.90, 0.40, 1.0],
        "profile_top": [0.0, 0.0, 1.0, 0.28],
        "dm_panel": [0.70, 0.0, 1.0, 1.0],
        # 只覆盖右侧图标列（头像/点赞/评论/收藏），下沿放宽以兼容搜索详情页更靠下的图标排布
        "feed_actions": [0.90, 0.35, 1.0, 0.85],
    },
}


class DouyinWorker:
    """抖音评论区私信 Worker（线程安全）"""

    def __init__(
        self,
        vlm: VLMEngine,
        browser: BrowserController,
        dry_run: bool = False,
        max_iterations: Optional[int] = None,
        message: Optional[str] = None,
        search_keyword: Optional[str] = None,
        account: str = "",
    ) -> None:
        self.account = str(account or "").strip()
        self.vlm = vlm
        self.browser = browser
        self.action = ActionExecutor(dry_run=dry_run)
        self.dry_run = bool(dry_run)
        # 配置：默认值 + 用户覆盖（浅合并 wait / crop 子字典）
        cfg = dict(_DEFAULT_DOUYIN_CONFIG)
        try:
            user_cfg = get_douyin_params() or {}
        except Exception as e:
            logger.warning("读取抖音配置失败，用默认值: %s", e)
            user_cfg = {}
        cfg.update({k: v for k, v in user_cfg.items() if v is not None})
        for key in ("wait", "crop", "profile_filter"):
            if isinstance(user_cfg.get(key), dict):
                merged = dict(cfg[key])
                merged.update(user_cfg[key])
                cfg[key] = merged
        self.config = cfg
        # 搜索关键词：启动未显式传（None）时用配置默认值；显式传空串则表示不检索
        raw_kw = cfg.get("search_keyword", "") if search_keyword is None else search_keyword
        self.search_keyword = str(raw_kw or "").strip()

        # 启动参数 message 优先于模板；非空的显式传参视为"启动参数"
        self._explicit_message = bool(message and str(message).strip())
        self.message = message or str(cfg.get("message", "你好"))

        # 意向筛选：命中任一/all 才私信；排除词命中任一直接跳过
        self.intent_keywords = [
            str(k).strip() for k in (cfg.get("intent_keywords") or []) if str(k).strip()
        ]
        self.exclude_intent_keywords = [
            str(k).strip() for k in (cfg.get("exclude_intent_keywords") or []) if str(k).strip()
        ]
        self.intent_match_mode = str(
            cfg.get("intent_match_mode", "any") or "any"
        ).strip().lower()
        if self.intent_match_mode not in ("any", "all"):
            self.intent_match_mode = "any"
        self.intent_semantic_match = bool(cfg.get("intent_semantic_match", True))
        self._intent_match_cache: dict[tuple, tuple[bool, str]] = {}

        # 视频级前置筛选：按左下角标题 + #话题决定是否打开评论区
        self.video_keywords = [
            str(k).strip() for k in (cfg.get("video_keywords") or []) if str(k).strip()
        ]
        self.video_exclude_keywords = [
            str(k).strip() for k in (cfg.get("video_exclude_keywords") or []) if str(k).strip()
        ]
        self.video_match_mode = str(cfg.get("video_match_mode", "any") or "any").strip().lower()
        if self.video_match_mode not in ("any", "all"):
            self.video_match_mode = "any"

        # 话术模板：round_robin 循环 / random 随机，支持 {username}/{comment}/{video}
        self.templates: list[dict[str, str]] = []
        for t in (cfg.get("templates") or []):
            if not isinstance(t, dict):
                continue
            text = str(t.get("text") or "").strip()
            if not text:
                continue
            name = str(t.get("name") or "").strip() or "模板"
            self.templates.append({"name": name, "text": text})
        self.template_strategy = str(
            cfg.get("template_strategy", "round_robin") or "round_robin"
        ).strip().lower()
        if self.template_strategy not in ("round_robin", "random"):
            self.template_strategy = "round_robin"
        self._template_index = 0

        # 主页身份筛选（排除同行）：每项独立开关 + 可配置阈值，严格大于阈值才算通过
        pf_default = dict(_DEFAULT_DOUYIN_CONFIG["profile_filter"])
        pf_user = cfg.get("profile_filter") or {}
        self.profile_filter: dict[str, Any] = {}
        for key, default in pf_default.items():
            val = pf_user.get(key, default)
            if key.endswith("_enabled"):
                self.profile_filter[key] = bool(val)
            elif key == "video_date_min":
                self.profile_filter[key] = str(val or "").strip()
            else:
                try:
                    self.profile_filter[key] = int(val)
                except (TypeError, ValueError):
                    self.profile_filter[key] = int(default)
        self._video_date_min = self._parse_publish_date(
            self.profile_filter.get("video_date_min")
        )
        if self.profile_filter.get("video_date_enabled") and self._video_date_min is None:
            logger.warning(
                "video_date_min 日期格式无效(%s)，发布日期规则不生效，请用 YYYY-MM-DD",
                self.profile_filter.get("video_date_min"),
            )

        self.daily_limit = int(cfg.get("daily_limit", 150))
        self.dedup_days = int(cfg.get("dedup_days", 30))
        self.click_jitter = int(cfg.get("click_jitter", 3))
        self.click_delay = float(cfg.get("click_delay", 0.06))
        self.front_throttle = float(cfg.get("front_throttle", 1.2))
        self.scroll_clicks = int(cfg.get("scroll_clicks", 7))
        self.users_per_video = max(0, int(cfg.get("users_per_video", 5)))
        self.next_video_scroll_clicks = max(1, int(cfg.get("next_video_scroll_clicks", 1)))
        # 周期节奏开关：关闭时完全不等待；开启时至少 1 秒，避免误填 0 导致节奏失效
        self.cycle_enabled = bool(cfg.get("cycle_enabled", True))
        self.cycle_min_seconds = max(1.0, float(cfg.get("cycle_min_seconds", 30) or 0))
        self.cycle_max_seconds = max(
            self.cycle_min_seconds, float(cfg.get("cycle_max_seconds", 40) or 0)
        )
        # 当前周期的起点与目标时长（点击头像时开始计时，回到评论区后补齐）
        self._cycle_started_at: Optional[float] = None
        self._cycle_target: float = 0.0
        self.wait = cfg["wait"]
        self.crop = cfg["crop"]
        self.max_iterations = int(max_iterations or cfg.get("max_iterations", 100))

        # 运行状态
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._stop_requested = False
        self._state: str = STATE_IDLE
        self._started_at: Optional[str] = None
        self._ended_at: Optional[str] = None
        self._error: Optional[str] = None
        self._current_step: str = ""

        # 抖音维度统计（点击/发送/跳过/去重）
        self._stats: dict[str, Any] = self._fresh_stats()
        # 决策日志：username / message / status / reason
        self._decisions: list[dict] = []
        # 待私信用户列表（悬浮窗拟处理计划）
        self._plan: list[dict] = []

        # 状态机运行时变量
        self._current_click_event_id: Optional[int] = None  # 本次点击对应的 DB 事件
        self._pending_user: str = ""       # 已点头像、等待私信的目标用户
        # 本次点击对应的话术/营销上下文（点击时确定，发送时落库）
        self._pending_message: str = ""
        self._pending_avatar_sig: Optional[np.ndarray] = None
        self._pending_uid: str = ""             # 抖音号（稳定身份主键）
        self._pending_uid_for: str = ""         # 该抖音号对应的目标用户，防跨用户串号
        self._pending_template_name: str = ""
        self._pending_intent_keyword: str = ""
        self._pending_comment_text: str = ""
        self._pending_video_index: int = 1
        self._after_send: bool = False     # 刚发完私信，主页应返回而非再点私信
        # 只有真的点过主页「私信按钮」后才允许进入 dm 分支发消息；
        # 避免评论区底部的评论输入框被误判成私信输入条而跳过点头像。
        self._dm_expected: bool = False
        # 看发布日期后返回主页失败时置位：下一轮只允许返回主页，禁止点右侧评论按钮
        self._feed_back_to_profile: bool = False
        # 会话是否从「消息列表」点进来的：只有这条路径可能点错会话需要昵称校验。
        # 从主页直接打开的 dm 天然属于当前主页用户，且面板显示的是抖音号而非昵称，
        # 无法用昵称校验——若不区分会把大量正确会话误判成不匹配而不发送。
        self._from_inbox: bool = False
        self._processed_users: set[str] = set()
        self._no_progress: int = 0
        self._shot_fail_streak: int = 0   # 连续截图失败轮数（触发熔断）
        self._last_state: str = ""
        # 评论识别缓存：返回评论区时滚动位置通常不变，同屏评论无需重复调 VLM。
        # key 为头像列 y 坐标列表，命中则复用昵称识别结果（约省 2s/人）。
        self._comments_cache: Optional[tuple[list[int], list[dict]]] = None
        # 上一次点击的展开链接（头像列特征, 全图 y）：点击后画面不变则不再重复点击
        self._last_expand: Optional[tuple[tuple[int, ...], int]] = None
        # 同屏点击无效过的展开链接 y：按头像列分组，避免假链接反复抢占 links[0]
        self._failed_expand_ys: dict[tuple[int, ...], set[int]] = {}
        # 点过头像返回评论区后，下一轮先展开一条折叠回复再挑下一个头像
        self._expand_before_next_avatar = False
        # 消息列表连续定位不到目标会话的次数（达到阈值则放弃该用户，避免卡死）
        self._inbox_locate_failures = 0
        # 单个用户的操作流水（昵称/按钮/判断/私信内容/结果），实时写入主日志
        self._flow: dict = {}
        # 当前视频维度：已点击处理的用户数与视频序号（全局去重仍走 _processed_users）
        self._video_index: int = 1
        self._video_processed_count: int = 0
        self._stats["users_per_video"] = self.users_per_video
        # dry_run 内部状态机
        self._dry_phase: int = 0
        self._dry_user_idx: int = 0
        # VLM 远端超时重试链也要能立刻响应「停止任务」
        if hasattr(self.vlm, "stop_check"):
            self.vlm.stop_check = self._is_stopped

    # ----------------- 公共接口 -----------------

    def start(self) -> dict[str, Any]:
        with self._lock:
            if self._state == STATE_RUNNING:
                return {"success": False, "message": "任务已在运行中"}
            self._state = STATE_RUNNING
            self._stop_requested = False
            self._started_at = datetime.now().isoformat(timespec="seconds")
            self._ended_at = None
            self._error = None
            self._stats = self._fresh_stats()
            self._stats["users_per_video"] = self.users_per_video
            self._decisions = []
            self._plan = []
            self._video_index = 1
            self._video_processed_count = 0
            self._pending_user = ""
            self._pending_avatar_sig: Optional[np.ndarray] = None
            self._pending_message = ""
            self._pending_template_name = ""
            self._pending_intent_keyword = ""
            self._pending_comment_text = ""
            self._pending_video_index = 1
            self._template_index = 0
            self._after_send = False
            self._dm_expected = False
            self._feed_back_to_profile = False
            self._cycle_started_at = None
            self._cycle_target = 0.0
            self._processed_users = set()
            self._current_click_event_id = None
            self._no_progress = 0
            self._shot_fail_streak = 0
            self._comments_cache = None
            self._dry_phase = 0
            self._dry_user_idx = 0
        self._thread = threading.Thread(
            target=self._run_safe, name="DouyinWorker", daemon=True
        )
        self._thread.start()
        cycle_desc = f"{self.cycle_min_seconds:.1f}~{self.cycle_max_seconds:.1f}s" if self.cycle_enabled else "off"
        logger.info(
            "抖音私信任务已启动 (account=%s, dry_run=%s, max_iter=%d, message=%s, cycle=%s)",
            self.account or "未指定", self.dry_run, self.max_iterations, self.message, cycle_desc,
        )
        return {
            "success": True,
            "message": "任务已启动",
            "dry_run": self.dry_run,
            "started_at": self._started_at,
            "platform": "douyin",
            "account": self.account,
        }

    def stop(self) -> dict[str, Any]:
        with self._lock:
            if self._state != STATE_RUNNING:
                return {"success": False, "message": f"当前状态 {self._state}，无法停止"}
            self._stop_requested = True
            self._state = STATE_STOPPING
        logger.info("收到停止请求，将在当前步骤结束后退出")
        return {"success": True, "message": "停止请求已提交"}

    def status(self) -> dict[str, Any]:
        # 回复/转化是人工在历史页标记的，存 DB；每次 status 同步到任务统计，
        # 让监控页和 /stats/today 展示一致。
        try:
            replied, converted = get_douyin_conversion_counts()
        except Exception as e:
            logger.warning("读取转化统计失败，沿用内存值: %s", e)
            replied = converted = None
        with self._lock:
            stats = dict(self._stats)
            if replied is not None:
                stats["replied_count"] = replied
            if converted is not None:
                stats["converted_count"] = converted
            return {
                "state": self._state,
                "dry_run": self.dry_run,
                "started_at": self._started_at,
                "ended_at": self._ended_at,
                "error": self._error,
                "stats": stats,
                "last_candidates_count": len(self._plan),
                "last_decisions": list(self._decisions[-10:]),
                "action_stats": self.action.stats(),
                "vlm_mode": self.vlm.mode,
                "stop_requested": self._stop_requested,
                "current_step": self._current_step,
                "current_plan": [dict(p) for p in self._plan],
                "platform": "douyin",
                "account": self.account,
                "message": self.message,
                "daily_limit": self.daily_limit,
            }

    # ----------------- 内部：状态管理 -----------------

    @staticmethod
    def _fresh_stats() -> dict[str, Any]:
        return {
            "iterations": 0,
            "clicked_count": 0,       # 实际点击评论头像次数
            "sent_count": 0,          # 成功发送私信次数
            "scanned_count": 0,       # 识别到的评论用户数
            "duplicate_skipped": 0,   # 已私信过的重复用户
            "mismatch_skipped": 0,    # 会话对象不匹配
            "failed_skipped": 0,      # 输入/发送失败
            "no_position_skipped": 0, # 头像坐标不可用
            "intent_skipped": 0,      # 评论未命中意向关键词跳过
            "profile_filter_skipped": 0,  # 主页身份信息不符合跳过
            "total_skipped": 0,
            "unique_users": 0,        # 本轮去重后的不同用户数
            "video_index": 1,         # 当前视频序号（从 1 开始）
            "videos_switched": 0,     # 已自动切换的视频次数
            "recovered_count": 0,     # 误点/异常页面自动纠正次数
            "current_video_processed": 0,  # 当前视频已点击处理的用户数
            "users_per_video": 0,     # 每视频上限，初始化时写实际配置值
            "replied_count": 0,       # 已回复数（来自 DB 转化标记）
            "converted_count": 0,     # 已转化数（来自 DB 转化标记）
            "total_applied": 0,       # sent_count 的兼容别名
        }

    def _is_stopped(self) -> bool:
        with self._lock:
            return self._stop_requested

    def _set_step(self, step: str) -> None:
        with self._lock:
            self._current_step = step
        logger.info("[STEP] %s", step)

    # ----------------- 用户操作流水日志 -----------------

    def _log_flow(self) -> None:
        """输出一条结构化流水：用户昵称 / 点击按钮 / 判断结果 / 私信内容 / 最终结果。"""
        f = self._flow or {}
        logger.info(
            "[流水] 用户=「%s」 | 按钮=%s | 判断=%s | 私信=%s | 结果=%s",
            f.get("user", ""),
            " → ".join(f.get("buttons", [])) or "-",
            "；".join(f.get("judgments", [])) or "-",
            f.get("message") or "-",
            f.get("result") or "-",
        )

    def _flow_start(self, user: str, button: str, message: str = "") -> None:
        self._flow = {
            "user": user,
            "buttons": [button] if button else [],
            "judgments": [],
            "message": message,
            "result": "进行中",
        }
        self._log_flow()

    def _flow_skip(self, user: str, judgment: str, result: str = "跳过") -> None:
        self._flow = {
            "user": user,
            "buttons": ["未点击"],
            "judgments": [judgment],
            "message": "",
            "result": result,
        }
        self._log_flow()

    def _flow_add(
        self, button: str = "", judgment: str = "", message: str = "", result: str = ""
    ) -> None:
        if not self._flow:
            self._flow = {"user": "", "buttons": [], "judgments": [], "message": "", "result": ""}
        if button:
            self._flow["buttons"].append(button)
        if judgment:
            self._flow["judgments"].append(judgment)
        if message:
            self._flow["message"] = message
        if result:
            self._flow["result"] = result
        self._log_flow()

    def _bump(self, key: str, n: int = 1) -> None:
        # 旧字段名映射到抖音语义字段，同时保留 total_applied 兼容别名
        aliases = {"total_applied": "sent_count", "total_scanned": "scanned_count"}
        with self._lock:
            self._stats[key] = int(self._stats.get(key, 0)) + n
            alt = aliases.get(key)
            if alt:
                self._stats[alt] = int(self._stats.get(alt, 0)) + n

    def _add_decision(
        self, username: str, action: str, reason: str = "",
        message: Optional[str] = None,
    ) -> None:
        status = {"applied": "sent", "skipped": "skipped", "failed": "failed"}.get(action, action)
        msg = message if message is not None else (self.message if status == "sent" else "")
        with self._lock:
            self._decisions.append({
                "username": username,
                "message": msg,
                "status": status,
                "action": status,  # 兼容只认 action 的旧前端组件
                "reason": reason,
                "skip_reason": reason or None,
                "reasons": [reason] if reason else [],
            })
            if len(self._decisions) > 50:
                self._decisions = self._decisions[-50:]

    def _set_plan(self, users: list[str]) -> None:
        with self._lock:
            self._plan = [
                {"username": u, "message": "", "status": "pending", "reason": ""}
                for u in users
            ]

    def _update_plan(
        self, username: str, status: str, reason: str = "",
        message: Optional[str] = None,
    ) -> None:
        mapped = {"applying": "clicked", "applied": "sent"}.get(status, status)
        with self._lock:
            for p in self._plan:
                if p.get("username") == username:
                    p["status"] = mapped
                    if mapped == "sent":
                        p["message"] = message if message is not None else self.message
                    if reason:
                        p["reason"] = reason
                    break

    # ----------------- 意向筛选 / 话术模板 -----------------

    def _comment_intent_match(
        self, comment_text: str, image_path: Optional[str] = None,
    ) -> tuple[bool, str]:
        """按配置的意向/排除关键词筛选评论正文：字面命中优先，语义相近由 VLM 兜底。

        返回 (是否命中, 匹配词/原因)；语义结果按评论文本缓存，避免同屏反复调用。
        """
        raw = str(comment_text or "").strip()
        text = raw.casefold()
        for kw in self.exclude_intent_keywords:
            if kw and kw.casefold() in text:
                return False, f"排除:{kw}"
        if not self.intent_keywords:
            literal_ok, literal_reason = True, ""
        else:
            hits = [kw for kw in self.intent_keywords if kw and kw.casefold() in text]
            if not hits:
                literal_ok, literal_reason = False, ""
            elif self.intent_match_mode == "all":
                literal_ok = len(hits) == len(self.intent_keywords)
                literal_reason = "全部命中" if literal_ok else ""
            else:
                literal_ok, literal_reason = True, hits[0]

        need_semantic = (
            self.intent_semantic_match
            and image_path is not None
            and (not literal_ok or bool(self.exclude_intent_keywords))
        )
        if not need_semantic:
            return literal_ok, literal_reason

        cache_key = (
            raw, tuple(self.intent_keywords),
            tuple(self.exclude_intent_keywords), self.intent_match_mode,
        )
        if cache_key in self._intent_match_cache:
            return self._intent_match_cache[cache_key]

        result = self.vlm.match_comment_intent(
            image_path, raw, self.intent_keywords,
            self.exclude_intent_keywords, self.intent_match_mode,
        )
        if not isinstance(result, dict) or result.get("error"):
            logger.warning("评论语义筛选失败，回退字面结果: %s", result)
            return literal_ok, literal_reason
        exclude_kw = str(result.get("exclude_keyword") or "").strip()
        if exclude_kw:
            out = (False, f"语义排除:{exclude_kw}")
        elif bool(result.get("matched")):
            kw = str(result.get("keyword") or "").strip() or "语义相近"
            out = (True, f"语义命中:{kw}")
        else:
            out = (False, "")
        if len(self._intent_match_cache) > 200:
            self._intent_match_cache.clear()
        self._intent_match_cache[cache_key] = out
        return out

    def _video_caption_match(self, caption_text: str) -> tuple[bool, str]:
        """按视频左下角标题 + #话题做前置关键词筛选。"""
        text = str(caption_text or "").casefold()
        for kw in self.video_exclude_keywords:
            if kw and kw.casefold() in text:
                return False, f"视频排除:{kw}"
        if not self.video_keywords:
            return True, ""
        hits = [kw for kw in self.video_keywords if kw and kw.casefold() in text]
        if not hits:
            return False, "视频标题/话题未命中关键词"
        if self.video_match_mode == "all":
            if len(hits) == len(self.video_keywords):
                return True, "视频关键词全部命中"
            return False, "视频标题/话题未全部命中关键词"
        return True, f"视频命中:{hits[0]}"

    def _passes_video_caption_filter(self, shot: str) -> tuple[bool, str]:
        """用 VLM 实时读取左下角标题/#话题并判广告；识别失败时放行避免卡死。"""
        result = self.vlm.recognize_video_caption(shot)
        if not isinstance(result, dict) or result.get("error"):
            logger.warning("视频标题/广告识别失败，按不过滤放行: %s", result)
            return True, ""
        title = str(result.get("title") or "").strip()
        logger.info(
            "视频前置识别: title=%s topics=%s is_ad=%s",
            title[:80], result.get("topics") or [], bool(result.get("is_ad")),
        )
        if bool(result.get("is_ad")):
            reason = str(result.get("ad_reason") or "").strip() or "左下角出现广告标识"
            logger.info("广告视频跳过，不打开评论区: %s", reason)
            return False, f"广告:{reason}"
        if not self.video_keywords and not self.video_exclude_keywords:
            return True, ""
        text = str(result.get("text") or "").strip()
        if not text:
            logger.warning("视频标题/话题为空，按不过滤放行")
            return True, ""
        ok, reason = self._video_caption_match(text)
        logger.info("视频标题/话题筛选: text=%s, ok=%s, reason=%s", text[:120], ok, reason)
        return ok, reason

    def _skip_current_video(self, reason: str, tag: str = "<视频筛选>") -> None:
        """不打开评论区，直接滑到下一条视频。"""
        self._bump("intent_skipped")
        self._bump("total_skipped")
        self._set_step(f"{tag}未通过（{reason}），滑到下一条视频...")
        logger.info("%s跳过，不打开评论区: %s", tag, reason)
        self._add_decision(tag, "skipped", reason)
        self._note_no_progress()
        self._scroll_feed_to_next_video()
        self._video_index += 1
        self._video_processed_count = 0
        self._comments_cache = None

    def _skip_video_by_caption(self, reason: str) -> None:
        """广告或视频标题/#话题关键词不符：不打开评论区。"""
        tag = "<广告视频>" if reason.startswith("广告") else "<视频标题筛选>"
        self._skip_current_video(reason, tag)

    def _skip_video_without_comments(self, reason: str = "未检出右侧评论按钮") -> None:
        """直播/横屏/特殊视频没有评论入口：不打开评论区，直接下一个。"""
        self._skip_current_video(reason, "<视频无评论入口>")

    @staticmethod
    def _parse_profile_count(value: Any) -> Optional[int]:
        """解析主页数量文本：支持 123、1,234、1.2万、3.5w、2k 等。"""
        if value is None:
            return None
        if isinstance(value, bool):
            return None
        if isinstance(value, (int, float)):
            return max(0, int(round(float(value))))
        text = str(value).strip().replace(",", "").replace("，", "")
        if not text:
            return None
        m = re.search(r"(\d+(?:\.\d+)?)\s*([万wW千kK])?", text)
        if not m:
            return None
        num = float(m.group(1))
        unit = m.group(2)
        if unit in ("万", "w", "W"):
            num *= 10000
        elif unit in ("千", "k", "K"):
            num *= 1000
        return max(0, int(round(num)))

    @staticmethod
    def _parse_douyin_id_len(value: Any) -> int:
        """抖音号位数：去掉「抖音号：」等前缀和分隔符，统计号码字符数（兼容字母数字混合号）。"""
        text = str(value or "").strip()
        text = re.sub(r"^抖音号\s*[:：]?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"[\s:：\-_]+", "", text)
        return len(text)

    def _profile_filter_enabled(self) -> bool:
        return any(
            bool(self.profile_filter.get(key))
            for key in (
                "works_enabled",
                "following_enabled",
                "followers_enabled",
                "likes_enabled",
                "douyin_id_enabled",
                "video_date_enabled",
            )
        )

    def _video_date_rule_enabled(self) -> bool:
        return bool(self.profile_filter.get("video_date_enabled")) and self._video_date_min is not None

    def _profile_identity_match(self, info: dict[str, Any]) -> tuple[bool, str]:
        """按已开启的硬性规则校验主页身份；任一不满足即 False。"""
        rules = (
            ("works_enabled", "works_count", "works_min", "作品数"),
            ("following_enabled", "following_count", "following_min", "关注数"),
            ("followers_enabled", "followers_count", "followers_min", "粉丝数"),
            ("likes_enabled", "likes_count", "likes_min", "获赞数"),
            ("douyin_id_enabled", "douyin_id_len", "douyin_id_min_len", "抖音号位数"),
        )
        for enabled_key, value_key, min_key, label in rules:
            if not bool(self.profile_filter.get(enabled_key)):
                continue
            value = info.get(value_key)
            threshold = int(self.profile_filter.get(min_key, 0))
            if value is None:
                return False, f"主页身份识别失败:{label}"
            if not (int(value) > threshold):
                return False, f"主页身份不符:{label}{int(value)}<={threshold}"
        return True, ""

    def _check_profile_identity(self, shot: str, target: str) -> tuple[bool, str, dict[str, Any]]:
        """识别主页顶部身份信息并做硬性条件筛选。"""
        if not self._profile_filter_enabled():
            return True, "", {}
        try:
            crop_path, _, _ = self._crop(shot, tuple(self.crop["profile_top"]))
            raw = self.vlm.recognize_douyin_profile_info(crop_path)
        except Exception as e:
            logger.warning("识别主页身份信息失败(%s): %s", target, e)
            return False, "主页身份识别失败", {}
        if not isinstance(raw, dict) or "error" in raw:
            logger.warning("主页身份信息识别异常(%s): %s", target, raw)
            return False, "主页身份识别失败", {}
        uid = self._sanitize_profile_uid(raw.get("douyin_id"), raw)
        if uid:
            self._pending_uid = uid
            self._pending_uid_for = target
        info = {
            "works_count": self._parse_profile_count(raw.get("works_count")),
            "following_count": self._parse_profile_count(raw.get("following_count")),
            "followers_count": self._parse_profile_count(raw.get("followers_count")),
            "likes_count": self._parse_profile_count(raw.get("likes_count")),
            "douyin_id_len": self._parse_douyin_id_len(raw.get("douyin_id")),
            "raw": raw,
        }
        ok, reason = self._profile_identity_match(info)
        logger.info("主页身份校验 %s: %s | %s", target, "通过" if ok else "跳过", reason or info)
        self._flow_add(judgment=f"主页身份校验{'通过' if ok else '不通过'}({reason or '符合筛选'})")
        return ok, reason, info

    @staticmethod
    def _sanitize_profile_uid(uid: Any, raw: Any = None) -> str:
        """校验 VLM 读出的抖音号，拒收与主页其它统计数字重复/带单位的误读。"""
        norm = normalize_douyin_uid(uid)
        if not norm or not isinstance(raw, dict):
            return norm
        for key in ("works_count", "following_count", "followers_count", "likes_count"):
            other = normalize_douyin_uid(raw.get(key))
            if other and norm == other:
                logger.warning("抖音号疑似误读为%s(%s)，不采信", key, norm)
                return ""
        return norm

    def _read_profile_uid(self, shot: str) -> str:
        """读取当前主页的抖音号作为稳定身份主键（已识别过则复用，避免重复 VLM）"""
        if self._pending_uid and self._pending_uid_for == self._pending_user:
            return self._pending_uid
        self._pending_uid = ""
        self._pending_uid_for = ""
        try:
            crop_path, _, _ = self._crop(shot, tuple(self.crop["profile_top"]))
            raw = self.vlm.recognize_douyin_profile_info(crop_path)
            uid = self._sanitize_profile_uid(raw.get("douyin_id"), raw) if isinstance(raw, dict) else ""
            if uid:
                self._pending_uid = uid
                self._pending_uid_for = self._pending_user
                logger.info("主页抖音号识别: %s", uid)
            return uid
        except Exception as e:
            logger.warning("抖音号识别失败（回退昵称/头像去重）: %s", e)
            return ""

    @staticmethod
    def _parse_publish_date(value: Any, today: Optional[date] = None) -> Optional[date]:
        """解析发布日期文本为 date：支持 YYYY-MM-DD / YYYY年M月D日 / M月D日 / 相对时间。"""
        today = today or date.today()
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        text = str(value or "").strip()
        if not text:
            return None
        m = re.search(r"(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})", text)
        if m:
            try:
                return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError:
                return None
        m = re.search(r"(?<!\d)(\d{1,2})\s*月\s*(\d{1,2})\s*日?", text)
        if m:
            try:
                return date(today.year, int(m.group(1)), int(m.group(2)))
            except ValueError:
                return None
        # 相对时间兜底解析：分钟/小时级视为今天，其余按天/周/月/年回推
        if re.search(r"(\d+\s*分钟前|\d+\s*小时前|刚刚|今天|今日)", text):
            return today
        if "前天" in text:
            return today - timedelta(days=2)
        if "昨天" in text:
            return today - timedelta(days=1)
        for unit, days in (("天前", 1), ("周前", 7), ("个?月前", 30), ("年前", 365)):
            m = re.search(rf"(\d+)\s*{unit}", text)
            if m:
                return today - timedelta(days=days * int(m.group(1)))
        return None

    def _wait_for_video_page(self) -> Optional[str]:
        """点击作品后轮询截图，直到离开主页/评论/私信界面；超时返回最后一张截图。"""
        timeout = float(self.wait.get("after_click", 0.0))
        if self.dry_run:
            return None
        deadline = time.monotonic() + max(0.0, timeout)
        last_shot: Optional[str] = None
        while True:
            shot = self.browser.take_douyin_screenshot(filename="dy_video_date.png", quiet=True)
            if shot:
                last_shot = shot
                try:
                    with Image.open(shot) as img:
                        arr = np.asarray(img.convert("RGB"))
                    st = self._classify_pixel_state_arr(arr)
                    # 作品页特征：已离开主页/评论/私信，且左上角返回主页按钮已出现
                    if st is None and self._detect_video_back_arr(arr) is not None:
                        return shot
                except Exception:
                    return shot
            if time.monotonic() >= deadline:
                return last_shot
            time.sleep(0.04)

    def _wait_for_works_grid(self, shot: str) -> str:
        """等待主页作品缩略图渲染完成，返回最新截图（加载中转圈时作品区几乎全暗）。"""
        timeout = float(self.wait.get("after_avatar", 2.5) or 0)
        if self.dry_run or timeout <= 0:
            return shot
        deadline = time.monotonic() + timeout
        cur = shot
        while True:
            try:
                with Image.open(cur) as img:
                    arr = np.asarray(img.convert("RGB"))
                h, w = arr.shape[:2]
                roi = arr[int(h * 0.34):int(h * 0.85), 0:int(w * 0.55)]
                if roi.size and float((roi.max(axis=2) > 70).mean()) >= 0.005:
                    return cur
            except Exception:
                return cur
            if time.monotonic() >= deadline:
                return cur
            time.sleep(0.15)
            nxt = self.browser.take_douyin_screenshot(
                filename="dy_works_wait.png", quiet=True
            )
            if nxt:
                cur = nxt

    def _check_first_video_date(
        self, shot: str, target: str, works_count: Optional[int],
    ) -> tuple[bool, str, dict[str, Any]]:
        """点开主页第一个作品，识别发布日期并判断是否严格晚于设定日期。

        Returns (是否通过, 跳过原因, 附加信息)；aborted=True 表示未能正常打开作品，
        调用方应结束本轮，不要继续点私信。
        """
        if not self._video_date_rule_enabled():
            return True, "", {}
        if works_count is not None and works_count <= 0:
            logger.info("主页无作品，跳过发布日期校验: %s", target)
            self._flow_add(judgment="主页无作品，跳过发布日期校验")
            return True, "", {"no_works": True}

        self._set_step(f"主页：查看「{target}」第一个作品的发布日期...")
        shot = self._wait_for_works_grid(shot)
        loc: dict[str, Any] = {}
        for attempt in range(2):
            try:
                loc = self.vlm.find_douyin_element(
                    shot,
                    "个人主页作品列表里的第一个视频封面（左上角第一个作品缩略图，不是头像）",
                    crop_ratio=tuple(self.crop["profile_works"]),
                )
            except Exception as e:
                logger.warning("定位第一个作品失败(%s): %s", target, e)
                return True, "", {"no_video_found": True}
            if loc.get("found") and loc.get("center"):
                break
            if attempt == 0:
                time.sleep(0.3)
                nxt = self.browser.take_douyin_screenshot(
                    filename="dy_works_retry.png", quiet=True
                )
                if nxt:
                    shot = nxt
        if not loc.get("found") or not loc.get("center"):
            logger.info("未找到第一个作品（可能作品区未加载完成），跳过发布日期校验: %s", target)
            return True, "", {"no_video_found": True}
        sx, sy = int(loc["center"][0]), int(loc["center"][1])
        x, y = self.browser.douyin_screenshot_to_screen(sx, sy)
        self._click(x, y, "点击主页第一个作品")

        video_shot = self._wait_for_video_page()
        if not video_shot:
            self._set_step("打开作品失败，本轮不继续")
            return True, "", {"aborted": True}
        date_crop = self.crop.get("video_date", (0.0, 0.90, 0.40, 1.0))
        try:
            raw = self.vlm.recognize_douyin_video_date(
                video_shot, crop_ratio=tuple(date_crop)
            )
        except Exception as e:
            logger.warning("识别视频发布日期失败(%s): %s", target, e)
            raw = None
        # 优先用 VLM 结合「今天」归一化后的 YYYY-MM-DD；失败时用 raw_text 兜底解析
        raw_dict = raw if isinstance(raw, dict) else {}
        publish_date = (
            self._parse_publish_date(raw_dict.get("publish_date"))
            or self._parse_publish_date(raw_dict.get("raw_text"))
        )

        # 这个页面只看发布时间：看完只点左上角返回按钮 / Esc 回主页，不做其他操作
        if not self._return_to_profile_from_video(video_shot):
            return True, "", {"aborted": True}

        if publish_date is None:
            logger.warning("未识别到第一个作品的发布日期(%s)，放行: %s", target, raw)
            self._flow_add(judgment="未识别到作品发布日期，放行")
            return True, "", {"publish_date": None}
        min_date = self._video_date_min
        ok = publish_date > min_date
        reason = "" if ok else (
            f"主页身份不符:作品发布日期{publish_date.isoformat()}<={min_date.isoformat()}"
        )
        logger.info("作品发布日期校验 %s: %s | %s", target, "通过" if ok else "跳过", reason)
        self._flow_add(
            judgment=f"作品发布日期校验{'通过' if ok else '不通过'}({publish_date.isoformat()}"
                     + (f"，{reason}" if reason else "") + ")"
        )
        return ok, reason, {"publish_date": publish_date.isoformat()}

    def _return_to_profile_from_video(self, shot: str) -> bool:
        """发布日期页专用返回：只点左上角返回按钮 / Esc，绝不点右侧评论/点赞按钮。"""
        timeout = float(self.wait.get("after_click", 0.0) or 0.0)
        cur = shot
        for attempt in range(3):
            pos = self._detect_video_back(cur)
            if pos is None:
                # 不盲点固定比例：不同页面返回按钮位置不同，交给 VLM 在左上角区域识别
                loc = self.vlm.find_douyin_element(
                    cur,
                    "左上角的返回主页箭头或返回按钮（不是右侧评论/点赞图标）",
                    crop_ratio=(0.0, 0.0, 0.14, 0.16),
                )
                if loc.get("found") and loc.get("center"):
                    sx, sy = int(loc["center"][0]), int(loc["center"][1])
                    try:
                        with Image.open(cur) as img:
                            iw, ih = img.size
                        if sx <= iw * 0.14 and sy <= ih * 0.16:
                            pos = (sx, sy)
                    except Exception:
                        pass
            if pos:
                bx, by = self.browser.douyin_screenshot_to_screen(*pos)
                self._click(bx, by, "点击视频页返回主页按钮")
            else:
                self.action.press_key("esc", description="看完发布日期返回主页")
            if self._wait_for({S_PROFILE}, "after_click", "返回主页") or timeout <= 0:
                return True
            nxt = self.browser.take_douyin_screenshot(
                filename="dy_video_back_retry.png", quiet=True,
            )
            if nxt:
                cur = nxt
        logger.warning("看发布日期后未能返回主页，本轮中止，不点击右侧评论按钮")
        self._feed_back_to_profile = True
        return False

    def _action_return_to_profile_only(self, shot: str) -> None:
        """发布日期返回失败后的兜底状态：只尝试回主页，不打开评论区。"""
        self._set_step("正在返回主页（不操作当前视频）...")
        back = self._detect_video_back(shot)
        if back:
            bx, by = self.browser.douyin_screenshot_to_screen(*back)
            self._click(bx, by, "点击视频页返回主页按钮")
        else:
            self.action.press_key("esc", description="返回主页")
        self._wait_for({S_PROFILE}, "after_click", "返回主页")
        self._note_no_progress()

    def _skip_by_profile_filter(self, target: str, reason: str) -> None:
        """主页身份校验未通过：跳过私信、标记去重、写统计与决策日志。"""
        self._mark_processed(target)
        self._bump("profile_filter_skipped")
        self._bump("total_skipped")
        self._add_decision(target, "skipped", reason)
        self._update_plan(target, "skipped", reason)
        self._update_click_event("skipped", skip_reason=reason)
        self._set_step(f"主页身份校验未通过，跳过「{target}」：{reason}")
        self._after_send = True  # 复用返回评论面板分支
        self._pending_user = ""
        self._from_inbox = False

    def _next_message(
        self, username: str, comment_text: str, matched_keyword: str,
    ) -> tuple[str, str]:
        """生成私信文本，返回 (实际发送文本, 模板名)。"""
        if self._explicit_message:
            return self.message, "启动参数"
        if self.templates:
            if self.template_strategy == "random":
                tpl = random.choice(self.templates)
            else:
                tpl = self.templates[self._template_index % len(self.templates)]
                self._template_index += 1
            text = (
                tpl["text"]
                .replace("{username}", username or "")
                .replace("{comment}", comment_text or "")
                .replace("{video}", f"视频#{self._video_index}")
            )
            return text, tpl["name"]
        # 无模板：用配置里的 message（保留原样，不做变量替换）
        return self.message, ""

    # ----------------- 抖音事件落库（失败只告警，不影响主流程） -----------------

    def _record_click_event(
        self, username: str, avatar_x: int, avatar_y: int, comment_text: str = "",
        *, video_index: Optional[int] = None, intent_keyword: Optional[str] = None,
        template_name: Optional[str] = None,
    ) -> Optional[int]:
        """真正点击头像前记录点击事件；dry_run 不写库"""
        if self.dry_run:
            return None
        try:
            return record_douyin_click(
                username, avatar_x, avatar_y, comment_text,
                account=self.account,
                video_index=self._video_index if video_index is None else video_index,
                intent_keyword="" if intent_keyword is None else intent_keyword,
                template_name="" if template_name is None else template_name,
            )
        except Exception as e:
            logger.warning("记录抖音点击事件失败(%s): %s", username, e)
            return None

    def _record_skipped_click_event(
        self, username: str, avatar_x: int, avatar_y: int,
        comment_text: str, reason: str,
        *, video_index: Optional[int] = None, intent_keyword: Optional[str] = None,
        template_name: Optional[str] = None,
    ) -> None:
        """重复用户等未点击场景也落一条 skipped 事件，便于历史显示未点击原因"""
        if self.dry_run:
            return
        try:
            event_id = record_douyin_click(
                username, avatar_x, avatar_y, comment_text,
                account=self.account,
                video_index=self._video_index if video_index is None else video_index,
                intent_keyword="" if intent_keyword is None else intent_keyword,
                template_name="" if template_name is None else template_name,
            )
            if event_id:
                update_douyin_click_result(event_id, "skipped", skip_reason=reason)
        except Exception as e:
            logger.warning("记录抖音跳过事件失败(%s): %s", username, e)

    def _update_click_event(
        self, status: str, skip_reason: Optional[str] = None,
        panel_username: Optional[str] = None,
        *, template_name: Optional[str] = None, intent_keyword: Optional[str] = None,
        video_index: Optional[int] = None,
    ) -> None:
        """更新当前点击事件结果并清空引用"""
        event_id = self._current_click_event_id
        self._current_click_event_id = None
        if self.dry_run or not event_id:
            return
        try:
            update_douyin_click_result(
                event_id, status, skip_reason=skip_reason, panel_username=panel_username,
                template_name=template_name, intent_keyword=intent_keyword,
                video_index=video_index,
            )
        except Exception as e:
            logger.warning("更新抖音点击事件失败(event=%s): %s", event_id, e)

    def _record_message(
        self, username: str, message: str, panel_username: str = "",
    ) -> None:
        """记录私信并关联当前点击事件；dry_run 不写库"""
        if self.dry_run:
            self._current_click_event_id = None
            return
        event_id = self._current_click_event_id
        self._current_click_event_id = None
        try:
            record_douyin_message(
                username, message, status="sent",
                account=self.account,
                click_event_id=event_id,
                panel_username=panel_username,
                normalized_username=normalize_douyin_username(username),
                douyin_uid=self._pending_uid,
                video_index=self._pending_video_index,
                intent_keyword=self._pending_intent_keyword,
                template_name=self._pending_template_name,
            )
            if event_id:
                update_douyin_click_result(
                    event_id, "sent", panel_username=panel_username,
                    template_name=self._pending_template_name,
                    intent_keyword=self._pending_intent_keyword,
                    video_index=self._pending_video_index,
                )
        except Exception as e:
            logger.warning("记录抖音私信失败(%s): %s", username, e)
        finally:
            self._clear_pending_context()

    def _clear_pending_context(self) -> None:
        """清除本次点击对应的话术/营销上下文"""
        self._pending_message = ""
        self._pending_template_name = ""
        self._pending_intent_keyword = ""
        self._pending_comment_text = ""
        self._pending_video_index = self._video_index
        self._pending_avatar_sig = None
        self._pending_uid = ""
        self._pending_uid_for = ""

    # ----------------- 主循环 -----------------

    def _run_safe(self) -> None:
        try:
            self._run()
            self._set_state(STATE_COMPLETED)
            logger.info("抖音私信任务完成")
        except Exception as e:
            logger.exception("抖音私信任务异常终止")
            with self._lock:
                self._error = str(e)
        finally:
            with self._lock:
                self._state = STATE_FAILED if self._error else self._state
                self._ended_at = datetime.now().isoformat(timespec="seconds")

    def _set_state(self, state: str) -> None:
        with self._lock:
            self._state = state

    @staticmethod
    def _detect_top_search_box_arr(arr: np.ndarray) -> Optional[tuple[int, int]]:
        """像素定位精选页顶部中间搜索框，避免远程 VLM 超时导致长时间不点鼠标。

        实测搜索框为 x=1002..1985, y=16..95 的圆角灰条，RGB≈(57,58,67)，
        与近黑页背景 (22,24,34) 区分明显。
        """
        h, w = arr.shape[:2]
        x0, x1 = int(w * 0.20), int(w * 0.72)
        y0, y1 = 0, int(h * 0.10)
        sub = arr[y0:y1, x0:x1].astype(np.int16)
        r, g, b = sub[..., 0], sub[..., 1], sub[..., 2]
        mask = (
            (r >= 38) & (r <= 90) & (g >= 38) & (g <= 90)
            & (b >= 46) & (b <= 105)
            & (np.abs(r - g) <= 8) & ((b - r) >= 2) & ((b - r) <= 22)
        )
        from scipy import ndimage

        labels, num = ndimage.label(mask, structure=np.ones((3, 3), dtype=int))
        if num == 0:
            return None
        counts = np.bincount(labels.ravel())
        best_lb = 1 + int(np.argmax(counts[1:]))
        sl = ndimage.find_objects(labels)[best_lb - 1]
        if sl is None:
            return None
        ys, xs = sl
        bw, bh = xs.stop - xs.start, ys.stop - ys.start
        if not (0.18 * w <= bw <= 0.50 * w and 0.025 * h <= bh <= 0.08 * h):
            return None
        return x0 + (xs.start + xs.stop) // 2, y0 + (ys.start + ys.stop) // 2

    def _search_and_open_video(self) -> None:
        """任务开始前按关键词检索并打开第一个搜索结果视频，随后交回主状态机点评论按钮。"""
        kw = self.search_keyword
        if not kw:
            return
        self._set_step(f"搜索关键词「{kw}」...")
        shot = self.browser.take_douyin_screenshot(filename="dy_search_start.png")
        if not shot:
            logger.warning("搜索前截图失败，跳过关键词检索")
            return

        # 1. 点击顶部搜索框：先像素定位（毫秒级），失败再回退 VLM，
        #    避免远程 VLM 30s 超时导致搜索阶段一直不动鼠标。
        sx = sy = None
        try:
            with Image.open(shot) as img:
                sarr = np.asarray(img.convert("RGB"))
            pos = self._detect_top_search_box_arr(sarr)
            if pos:
                sx, sy = pos
                logger.info("像素定位顶部搜索框: center=(%d,%d)", sx, sy)
        except Exception as e:
            logger.warning("顶部搜索框像素定位失败，回退 VLM: %s", e)
        if sx is None:
            loc = self.vlm.find_douyin_element(
                shot,
                "顶部中间的搜索框（写着「搜索你感兴趣的内容」，不是左侧菜单、不是评论输入框）",
                crop_ratio=(0.25, 0.0, 0.68, 0.08),
            )
            if not loc.get("found") or not loc.get("center"):
                logger.warning("未找到顶部搜索框，跳过关键词检索")
                return
            sx, sy = int(loc["center"][0]), int(loc["center"][1])
        x, y = self.browser.douyin_screenshot_to_screen(sx, sy)
        self._click(x, y, "点击顶部搜索框")
        self._wait("after_click")

        # 2. 先清空上次残留的关键词，再输入新关键词并回车检索
        self.action.clear_input(description="清空搜索框旧关键词")
        if not self.action.type_chinese(kw, description=f"输入搜索关键词-{kw}"):
            logger.warning("输入搜索关键词失败，跳过关键词检索")
            return
        self.action.press_key("enter", description="提交搜索")
        self._wait("after_open_comments")

        # 3. 点开搜索结果的第一个视频：等卡片渲染出来后像素识别封面中心优先，
        #    VLM 裁剪复核兜底，点击后校验是否进入详情页
        shot = self._wait_for_search_results()
        if not shot:
            logger.warning("搜索结果截图失败，交回主流程")
            return
        pos = self._locate_first_search_video(shot)
        if pos is None:
            logger.warning("未找到第一个搜索结果视频，交回主流程处理当前界面")
            return
        for attempt in range(2):
            sx, sy = pos
            x, y = self.browser.douyin_screenshot_to_screen(sx, sy)
            self._click(x, y, "点击搜索结果第一个视频")
            self._wait("after_click")
            nxt = self.browser.take_douyin_screenshot(filename="dy_search_opened.png", quiet=True)
            # 弱网点开视频后详情页可能还在白屏加载，原地等网格消失，别急着判失败
            base = float(self.wait.get("after_open_comments", 0.0) or 0.0)
            detail_timeout = max(base, 8.0) if base > 0 else 0.0
            if nxt and detail_timeout > 0:
                deadline = time.monotonic() + detail_timeout
                while time.monotonic() < deadline:
                    try:
                        with Image.open(nxt) as _img:
                            _arr = np.asarray(_img.convert("RGB"))
                        still_grid = self._detect_search_first_video_arr(_arr) is not None
                    except Exception:
                        still_grid = False
                    if not still_grid:
                        break
                    time.sleep(0.4)
                    nxt = self.browser.take_douyin_screenshot(
                        filename="dy_search_opened.png", quiet=True,
                    ) or nxt
            if not (nxt and self._is_search_results_grid(nxt)):
                break
            logger.warning("点击后仍停留在搜索结果页，重新定位第一个视频（第 %d 次重试）", attempt + 1)
            pos = self._locate_first_search_video(nxt or shot, exclude=(sx, sy))
            if pos is None:
                break
        self._set_step(f"已打开关键词「{kw}」的视频，准备进入评论区")

    def _wait_for_search_results(self) -> Optional[str]:
        """原地等待搜索结果视频卡片加载完成（弱网时可能要几秒），不把加载中转交主流程。"""
        base = float(self.wait.get("after_open_comments", 0.0) or 0.0)
        # 配置 wait 全为 0 的测试/干跑场景不额外等待；真实运行至少等 15s
        timeout = max(base, 15.0) if base > 0 else 0.0
        cur = self.browser.take_douyin_screenshot(filename="dy_search_result.png")
        if not cur or timeout <= 0 or self._detect_search_first_video(cur) is not None:
            return cur
        self._set_step("搜索结果加载中，原地等待视频卡片出现...")
        deadline = time.monotonic() + timeout
        last_log = 0.0
        while time.monotonic() < deadline:
            time.sleep(0.4)
            nxt = self.browser.take_douyin_screenshot(filename="dy_search_result_wait.png", quiet=True)
            if nxt:
                cur = nxt
            if cur and self._detect_search_first_video(cur) is not None:
                logger.info("搜索结果视频已加载，开始识别第一个视频")
                return cur
            now = time.monotonic()
            if now - last_log >= 3.0:
                last_log = now
                logger.info("搜索结果仍在加载，继续原地等待（剩余 %.1fs）", deadline - now)
        logger.warning("等待搜索结果超时(%.1fs)，交回主流程按当前画面处理", timeout)
        return cur

    @staticmethod
    def _detect_search_cards_arr(arr: np.ndarray) -> list[tuple[int, int, int, int]]:
        """动态检测搜索结果第一行候选卡片矩形 (left, right, top, bottom)。

        不假设列数、左边距或第一张卡片在固定比例内：从当前截图自适应估计页面
        深色背景，再按第一行的内容行带与竖向间隙切出所有候选卡片，交给 VLM
        按编号语义选择真正的「第一行最左侧第一个视频」。
        """
        h, w = arr.shape[:2]
        y0, y1 = int(h * 0.10), int(h * 0.65)
        x1 = int(w * 0.97)
        roi = arr[y0:y1, :x1].astype(np.int16)
        flat = roi.reshape(-1, 3)
        bright = flat.mean(axis=1)
        dark = flat[(bright >= 15) & (bright <= 75)]
        bg = np.median(dark if dark.size >= 100 else flat, axis=0)
        diff = np.abs(roi - bg).max(axis=2)
        content = diff > 25
        row_frac = content.mean(axis=1)
        row_std = roi.std(axis=(1, 2))
        good = np.where((row_frac > 0.22) & (row_std > 15))[0]
        if good.size == 0:
            return []
        groups: list[tuple[int, int]] = []
        start = prev = int(good[0])
        for r in good[1:]:
            r = int(r)
            if r - prev > 4:
                groups.append((start, prev))
                start = r
            prev = r
        groups.append((start, prev))
        groups = [g for g in groups if g[1] - g[0] >= int(h * 0.08)]
        if not groups:
            return []
        ct, cb = groups[0]
        from scipy import ndimage

        col_frac = content[ct:cb + 1].mean(axis=0)
        smooth = ndimage.uniform_filter1d(
            col_frac.astype(float), size=max(3, int(w * 0.003))
        )
        mask = smooth > 0.30
        # 合并封面内部深色画面造成的短缺口，再按足够宽度切出每张候选卡片
        raw: list[tuple[int, int]] = []
        left: Optional[int] = None
        for x, v in enumerate(mask):
            if v and left is None:
                left = x
            elif not v and left is not None:
                raw.append((left, x))
                left = None
        if left is not None:
            raw.append((left, len(mask)))
        merged: list[tuple[int, int]] = []
        for lx, rx in raw:
            if merged and lx - merged[-1][1] <= int(w * 0.012):
                merged[-1] = (merged[-1][0], rx)
            else:
                merged.append((lx, rx))
        min_w = max(40, int(w * 0.08))
        return [
            (lx, rx, y0 + ct, y0 + cb)
            for lx, rx in merged if rx - lx >= min_w
        ]

    @staticmethod
    def _annotate_search_cards(
        shot_path: str, cards: list[tuple[int, int, int, int]], out_path: str,
    ) -> str:
        """在每张搜索候选卡片左上角画红色编号，供 VLM 只做语义选择。"""
        with Image.open(shot_path) as img:
            canvas = img.convert("RGB")
        draw = ImageDraw.Draw(canvas)
        for idx, (lx, _rx, top, _bottom) in enumerate(cards, 1):
            bx, by, r = lx + 26, top + 26, 20
            draw.ellipse(
                (bx - r, by - r, bx + r, by + r),
                fill=(220, 40, 40), outline=(255, 255, 255), width=2,
            )
            text = str(idx)
            draw.text((bx - 6 * len(text), by - 9), text, fill=(255, 255, 255))
        canvas.save(out_path)
        return out_path

    @staticmethod
    def _detect_search_first_video_arr(arr: np.ndarray) -> Optional[tuple[int, int]]:
        """本地兜底：返回动态检测到的最左侧候选卡片中心。"""
        cards = DouyinWorker._detect_search_cards_arr(arr)
        if not cards:
            return None
        lx, rx, top, bottom = cards[0]
        return (lx + rx) // 2, (top + bottom) // 2

    def _detect_search_first_video(self, shot: str) -> Optional[tuple[int, int]]:
        try:
            with Image.open(shot) as img:
                arr = np.asarray(img.convert("RGB"))
            pos = self._detect_search_first_video_arr(arr)
            if pos is not None:
                logger.info("像素识别搜索结果第一个视频封面中心: (%d,%d)", pos[0], pos[1])
            return pos
        except Exception as e:
            logger.warning("搜索结果第一个视频像素检测失败: %s", e)
            return None

    def _vlm_find_search_first_video(self, shot: str) -> Optional[tuple[int, int]]:
        """最后兜底：整图 VLM 定位，仅校验在搜索结果页有效范围内，不限制列位置。"""
        loc = self.vlm.find_douyin_element(
            shot,
            "第一行最左侧第一个视频封面（带播放时长和点赞数的大图）的正中央，不是左上角返回箭头、不是顶部分类标签、不是相关搜索词条",
        )
        if not loc.get("found") or not loc.get("center"):
            return None
        cx, cy = int(loc["center"][0]), int(loc["center"][1])
        try:
            with Image.open(shot) as img:
                w, h = img.size
            if not (w * 0.02 <= cx <= w * 0.98 and h * 0.08 <= cy <= h * 0.85):
                logger.warning("VLM 第一个视频定位超出搜索页范围，忽略: (%d,%d)", cx, cy)
                return None
        except Exception:
            pass
        logger.info("VLM 识别搜索结果第一个视频封面中心: (%d,%d)", cx, cy)
        return cx, cy

    def _locate_first_search_video(
        self, shot: str, exclude: Optional[tuple[int, int]] = None,
    ) -> Optional[tuple[int, int]]:
        """动态卡片边界 + 编号 VLM：语义选出第一行最左真实视频卡并返回像素中心。"""
        try:
            with Image.open(shot) as img:
                arr = np.asarray(img.convert("RGB"))
            cards = self._detect_search_cards_arr(arr)
        except Exception as e:
            logger.warning("搜索卡片检测失败: %s", e)
            cards = []
        if exclude and cards:
            cards = [
                c for c in cards
                if abs((c[0] + c[1]) // 2 - exclude[0]) > 30
                or abs((c[2] + c[3]) // 2 - exclude[1]) > 30
            ]
        if cards:
            labeled = self._annotate_search_cards(
                shot, cards, str(Path(shot).with_name("dy_search_numbered.png"))
            )
            result = self.vlm.recognize_numbered_search_card(labeled, len(cards))
            idx = 0
            if isinstance(result, dict):
                try:
                    idx = int(result.get("index") or 0)
                except (TypeError, ValueError):
                    idx = 0
            if 1 <= idx <= len(cards):
                lx, rx, top, bottom = cards[idx - 1]
                logger.info("编号卡片 VLM 选中第 %d 张搜索卡片", idx)
                return (lx + rx) // 2, (top + bottom) // 2
            logger.warning("编号卡片 VLM 未给出有效编号，回退最左候选卡片")
            lx, rx, top, bottom = cards[0]
            return (lx + rx) // 2, (top + bottom) // 2
        return self._vlm_find_search_first_video(shot)

    def _is_search_results_grid(self, shot: str) -> bool:
        """判断点击后是否仍停留在搜索结果网格，用于决定是否需要重试。"""
        try:
            with Image.open(shot) as img:
                arr = np.asarray(img.convert("RGB"))
            return (self._detect_search_first_video_arr(arr) is not None
                    and self._detect_feed_comment_icon_arr(arr) is None)
        except Exception:
            return False

    def _run(self) -> None:
        # 今日上限（数据库为准）
        try:
            today_sent = get_douyin_today_count(self.account or None)
        except Exception as e:
            logger.warning("读取今日私信数失败，按 0 处理: %s", e)
            today_sent = 0
        remaining = max(0, self.daily_limit - today_sent)
        logger.info("今日已私信 %d 条，上限 %d，剩余 %d 条", today_sent, self.daily_limit, remaining)
        if remaining <= 0:
            self._set_step("今日私信已达上限，无需继续")
            return

        # 前置：找到抖音窗口并前置
        if not self.dry_run:
            self._set_step("前置检测：查找并前置抖音窗口...")
            if not self.browser.find_douyin_window():
                raise RuntimeError("未找到抖音电脑版窗口，请先打开抖音并停在视频界面")
            self.browser.bring_douyin_to_front()
            time.sleep(0.5)
            if self.vlm.mode == "disabled":
                raise RuntimeError("抖音流程依赖 VLM 识别界面状态，请在设置中启用 VLM（ollama/remote）")

        # 启动时填写了关键词：先检索并打开第一个结果视频，再进入主状态机点评论按钮
        if self.search_keyword and not self.dry_run:
            self._search_and_open_video()

        # dry_run：走同一套状态机代码路径，但用模拟状态推进（无真实点击时界面不会变化）
        for iteration in range(1, self.max_iterations + 1):
            if self._is_stopped():
                logger.info("收到停止信号，提前结束（第 %d 轮）", iteration - 1)
                break
            if self._stats["total_applied"] >= remaining:
                logger.info("达到本轮私信上限 %d，停止", remaining)
                break

            with self._lock:
                self._stats["iterations"] = iteration
            logger.info("===== 抖音第 %d/%d 轮 =====", iteration, self.max_iterations)

            if self.dry_run:
                self._run_dry_iteration(iteration)
            else:
                self._run_real_iteration(iteration)

            time.sleep(0.05)

        self._set_step(
            f"任务结束：本轮发送 {self._stats['total_applied']} 条私信，"
            f"跳过 {self._stats['total_skipped']} 个"
        )
        logger.info(
            "抖音私信汇总: 轮次=%d, 发送=%d, 扫描=%d, 跳过=%d(重复=%d,失败=%d)",
            self._stats["iterations"], self._stats["sent_count"],
            self._stats["scanned_count"], self._stats["total_skipped"],
            self._stats["duplicate_skipped"], self._stats["failed_skipped"],
        )

    def _run_real_iteration(self, iteration: int) -> None:
        """真实模式：截图 -> 识别状态 -> 按状态执行一步动作

        状态识别优先走本地像素分类（numpy，约 30ms，不耗网络/VLM），命中
        comments/profile/dm 时直接使用；未命中（feed、弹窗、异常界面）再回退 VLM。
        """
        shot = self._take_shot(f"dy_{iteration}.png")
        if not shot:
            return

        username = ""
        pixel_state = self._classify_pixel_state(shot)
        # 没点过主页私信按钮前，不能因为底部有输入框就把评论区当成私信面板；
        # 检测到评论 tab 红线或评论头像列时强制按评论区处理，保证先点头像。
        if (pixel_state in (S_DM, S_DM_INBOX)
                and not self._dm_expected and not self._after_send
                and self._looks_like_comments_panel(shot)):
            logger.info("[dy-%d] 未点过私信按钮，按评论区头像列处理（忽略底部输入框）", iteration)
            pixel_state = S_COMMENTS
        if pixel_state:
            state = S_DM if pixel_state == S_DM_INBOX else pixel_state
            logger.info("[dy-%d] 当前状态: %s（像素识别，跳过 VLM）", iteration, pixel_state)
            # 从主页中途接手等场景没有 pending 用户名：仍走 VLM 取用户名，保持原行为
            if state == S_PROFILE and not self._after_send and not self._pending_user:
                state_result = self.vlm.detect_douyin_state(shot)
                if "error" not in state_result:
                    username = str(state_result.get("username", "") or "").strip()
                    state = str(state_result.get("state", state)).lower() or state
                    logger.info("[dy-%d] 回退 VLM 取用户名: state=%s username=%s",
                                iteration, state, username)
            else:
                state_result = {"state": state, "username": "", "source": "pixel"}
        elif self._detect_feed_comment_icon(shot) is not None:
            # 视频流/搜索详情页：右侧竖排评论气泡是确定性像素特征，直接判 feed；
            # 不回退远程 VLM（远端 30s 超时×3 重试会卡在详情页、点不开评论区）
            state = S_FEED
            state_result = {"state": state, "username": "", "source": "pixel_feed"}
            logger.info("[dy-%d] 当前状态: %s（右侧评论图标像素识别，跳过 VLM）", iteration, state)
        else:
            state_result = self.vlm.detect_douyin_state(shot)
            if "error" in state_result:
                logger.warning("状态识别失败: %s", state_result["error"])
                self._note_no_progress()
                return
            state = str(state_result.get("state", S_OTHER)).lower()
            username = str(state_result.get("username", "") or "").strip()
            logger.info("[dy-%d] 当前状态: %s, username=%s", iteration, state, username)
            # 直播/横屏/特殊视频没有右侧评论按钮：不点任何控件，直接下一个视频
            if (not self._feed_back_to_profile
                    and state in ("feed", S_OTHER, "live")
                    and self._detect_feed_comment_icon(shot) is None):
                self._skip_video_without_comments(f"状态={state}，未检出右侧评论按钮")
                return
        self._last_state = state
        # 页面-动作契约：主分发只允许执行本状态对应的动作
        allowed_action = PAGE_ACTION_CONTRACT.get(state, "recover_only")
        logger.debug("[dy-%d] 页面契约: %s -> %s", iteration, state, allowed_action)

        if state in (S_LOGIN, S_CAPTCHA):
            raise RuntimeError(f"抖音需要人工处理：{state}（请登录后重试）")

        # 动作契约硬约束：没点过主页「私信」按钮就绝不允许进入私信发送分支。
        # 若当前确实停在私信面板/消息列表，先纠正退回评论区，避免把评论输入框或
        # 误触的旧会话当成目标用户发消息。
        if (state in (S_DM, S_DM_INBOX)
                and not self._dm_expected and not self._after_send
                and not self._pending_user):
            self._recover_to_safe_state(
                shot, "未点击主页私信按钮却进入私信面板",
            )
            return

        if state == S_FEED:
            if self._feed_back_to_profile:
                self._feed_back_to_profile = False
                self._action_return_to_profile_only(shot)
            else:
                ok, reason = self._passes_video_caption_filter(shot)
                if not ok:
                    self._skip_video_by_caption(reason)
                    return
                self._action_open_comments(shot)
        elif state == S_COMMENTS:
            self._action_pick_commenter(shot)
        elif state == S_PROFILE:
            self._action_on_profile(shot, username)
        elif state == S_DM:
            if self._after_send:
                self._action_close_dm(shot)
            else:
                self._action_send_dm(shot, username)
        else:
            # VLM 有时把消息列表/私信面板误判为 other：仅在点过私信按钮后用确定性检测兜底
            if not self._after_send and (self._dm_expected or self._pending_user):
                inbox_pt = self._detect_dm_inbox(shot)
                input_pt, _ = self._detect_dm_input_send(shot) if inbox_pt is None else (None, None)
                if inbox_pt is not None or input_pt is not None:
                    logger.info("状态误判为 %s，但检测到私信面板，按 dm 处理", state)
                    self._action_send_dm(shot, username)
                    return
            # 未知界面：统一纠正回安全页面，不做任何业务点击
            self._recover_to_safe_state(shot, "未知界面")

    # ----------------- 兜底：截图失败 / 动作后校验 / 误点纠正 -----------------

    def _take_shot(self, filename: str, quiet: bool = False) -> Optional[str]:
        """截图失败时重新前置抖音窗口并重试；连续失败达到阈值则明确报错停止。"""
        for attempt in range(3):
            shot = self.browser.take_douyin_screenshot(filename=filename, quiet=quiet)
            if shot:
                self._shot_fail_streak = 0
                return shot
            logger.warning("截图失败（第 %d 次），重新前置窗口后重试", attempt + 1)
            if not self.dry_run:
                self.browser.bring_douyin_to_front(throttle=0)
            time.sleep(0.3)
        self._shot_fail_streak += 1
        if self._shot_fail_streak >= 3:
            msg = "连续 3 轮截图失败（抖音窗口可能最小化、被遮挡或无录屏权限），任务停止"
            logger.error(msg)
            with self._lock:
                self._stop_requested = True
                self._error = msg
        self._note_no_progress()
        return None

    def _verify_state(self, expected: set[str], timeout_key: str, label: str) -> bool:
        """动作后校验是否进入预期页面；未进入则触发统一纠正。

        测试中 wait 全为 0 或 dry_run 时直接放行，避免零等待环境误触发纠正。
        """
        timeout = float(self.wait.get(timeout_key, 0.0) or 0.0)
        if self.dry_run or timeout <= 0:
            return True
        if self._wait_for(expected, timeout_key, label):
            return True
        # 超时后先重截复核：界面加载慢或分类瞬时抖动时，不能立刻按「误点」纠正，
        # 否则会把刚打开的评论区/私信面板反向关掉，形成「打开→关闭」循环。
        recheck = self.browser.take_douyin_screenshot(
            filename="dy_verify_recheck.png", quiet=True,
        )
        if recheck:
            st = None
            try:
                with Image.open(recheck) as img:
                    arr = np.asarray(img.convert("RGB"))
                st = self._classify_pixel_state_arr(arr)
            except Exception:
                pass
            if st in expected:
                logger.info("超时复核命中预期页面 %s，取消误点纠正（%s）", st, label)
                return True
            if self.vlm and getattr(self.vlm, "mode", "") != "disabled":
                try:
                    res = self.vlm.detect_douyin_state(recheck)
                    vst = str(res.get("state", "")).lower() if isinstance(res, dict) else ""
                except Exception:
                    vst = ""
                if vst in expected:
                    logger.info("超时复核 VLM 确认页面 %s，取消误点纠正（%s）", vst, label)
                    return True
        logger.warning("%s 后未进入预期页面 %s，触发误点纠正", label, sorted(expected))
        self._recover_to_safe_state("", f"{label}后页面未切换")
        return False

    def _recover_to_safe_state(self, shot: str, reason: str) -> bool:
        """误点/异常页面统一纠正：退回评论区或视频流，并清理易串号的上下文。"""
        logger.warning("误点纠正：%s", reason)
        self._set_step(f"误点纠正：{reason}，正在退回安全页面...")
        self._bump("recovered_count")
        # 未发送就中止时，把本次点头像产生的点击事件收尾，避免历史留下悬空记录
        self._update_click_event("failed", skip_reason=reason)
        self._dm_expected = False
        self._after_send = False
        self._from_inbox = False
        self._pending_user = ""
        self._comments_cache = None
        self._last_expand = None
        self._failed_expand_ys.clear()
        self._expand_before_next_avatar = False
        self._clear_pending_context()

        cur = shot or self.browser.take_douyin_screenshot(
            filename="dy_recover_start.png", quiet=True,
        )
        for _ in range(3):
            if not cur:
                break
            st = self._classify_pixel_state(cur)
            if st in (S_COMMENTS, S_FEED):
                logger.info("误点纠正完成，已回到安全页面: %s", st)
                self._reset_progress()
                return True
            if st in (S_DM, S_DM_INBOX):
                pos = self._detect_dm_close_x(cur)
                # 私信面板标题栏 X 在 6%~14% 高度；评论区/主页右上角是图钉或
                # 评论关闭 X（约 2.5% 高度），绝不点击，避免把评论区误关掉。
                title_x = False
                if pos:
                    try:
                        with Image.open(cur) as img:
                            title_x = 0.06 * img.height <= pos[1] <= 0.14 * img.height
                    except Exception:
                        title_x = False
                if pos and title_x:
                    cx, cy = self.browser.douyin_screenshot_to_screen(*pos)
                    self._click(cx, cy, "误点纠正：关闭私信面板")
                else:
                    self.action.press_key("esc", description="误点纠正：退出私信面板")
            elif st == S_PROFILE:
                pos = self._detect_profile_back(cur)
                if pos:
                    cx, cy = self.browser.douyin_screenshot_to_screen(*pos)
                    self._click(cx, cy, "误点纠正：返回评论区")
                else:
                    self.action.press_key("esc", description="误点纠正：返回评论区")
            else:
                self.action.press_key("esc", description="误点纠正：返回上一页")
            self._wait("after_click")
            cur = self.browser.take_douyin_screenshot(
                filename="dy_recover.png", quiet=True,
            )
        logger.warning("误点纠正 3 次仍未回到安全页面，计入无进展")
        self._note_no_progress()
        return False

    # ----------------- 各状态动作 -----------------

    @staticmethod
    def _detect_feed_action_column(arr: np.ndarray) -> Optional[int]:
        """动态定位右侧竖排操作列（头像/点赞/评论/收藏/分享/听抖音）。

        按右侧宽区域内成列亮色图标的 x 聚类取主列，避免面板并排或新图标
        出现时操作列左移导致仍按最右 0.95~0.99w 搜索而漏检。
        """
        h, w = arr.shape[:2]
        roi = (int(w * 0.65), int(h * 0.25), int(w * 0.99), int(h * 0.88))
        comps = DouyinWorker._bright_clusters_arr(arr, roi, thr=190)
        cands = [
            c for c in comps
            if 80 <= c[0] <= 1200
            and 0.008 * w <= (c[3] - c[1]) <= 0.030 * w
            and 0.008 * w <= (c[4] - c[2]) <= 0.030 * w
        ]
        buckets: dict[int, list[tuple]] = {}
        for c in cands:
            key = int(round(c[5] / 30) * 30)
            buckets.setdefault(key, []).append(c)
        if not buckets:
            return None
        best_key, best_items = max(buckets.items(), key=lambda kv: len(kv[1]))
        if len(best_items) < 3:
            return None
        return int(sum(c[5] for c in best_items) / len(best_items))

    @staticmethod
    def _comment_bubble_score(
        arr: np.ndarray, box: tuple[int, int, int, int],
    ) -> float:
        """按「封闭亮轮廓 + 内部水平等距暗孔（三个点）」给图标打评论气泡分。

        亮暗分界取本图标自身亮度分位中点，不写死像素亮度或面积；与图标所处
        顺序/数量无关，爱心、星星、箭头、耳机均无多孔洞。
        """
        from scipy import ndimage

        x0, y0, x1, y1 = box
        sub = arr[y0:y1 + 1, x0:x1 + 1].astype(np.int16)
        if sub.size == 0:
            return 0.0
        lum = sub.mean(axis=2)
        thr = float((np.quantile(lum, 0.25) + np.quantile(lum, 0.75)) / 2)
        labels, num = ndimage.label(lum < thr, structure=np.ones((3, 3), dtype=int))
        if num == 0:
            return 0.0
        border = set(np.unique(np.r_[
            labels[0, :], labels[-1, :], labels[:, 0], labels[:, -1],
        ]))
        counts = np.bincount(labels.ravel())
        icon_area = (x1 - x0 + 1) * (y1 - y0 + 1)
        holes: list[tuple[float, float]] = []
        for lb, sl in enumerate(ndimage.find_objects(labels), 1):
            if sl is None or lb in border:
                continue
            area = int(counts[lb])
            if not (icon_area * 0.004 <= area <= icon_area * 0.12):
                continue
            ys, xs = sl
            bw, bh = xs.stop - xs.start, ys.stop - ys.start
            if not (0.5 <= bw / max(1, bh) <= 2.0):
                continue
            holes.append(((xs.start + xs.stop) / 2.0, (ys.start + ys.stop) / 2.0))
        if not (2 <= len(holes) <= 4):
            return 0.0
        ys = [h[1] for h in holes]
        xs = sorted(h[0] for h in holes)
        y_spread = (max(ys) - min(ys)) / max(1, y1 - y0)
        gaps = [xs[i + 1] - xs[i] for i in range(len(xs) - 1)]
        gap_ratio = max(gaps) / max(1.0, min(gaps))
        return len(holes) - y_spread * 2.0 - (gap_ratio - 1.0) * 2.0

    def _vlm_numbered_feed_icon_center(
        self, arr: np.ndarray, roi: tuple[int, int, int, int],
        boxes: list[tuple[int, int, int, int]],
    ) -> Optional[tuple[int, int]]:
        """像素形状无法判别时，画红圈编号让 VLM 只认哪个是评论气泡，取对应像素中心。"""
        if not boxes or getattr(self.vlm, "mode", "") == "disabled":
            return None
        from app.utils.paths import get_data_dir
        from PIL import Image, ImageDraw

        x0, y0, x1, y1 = roi
        crop = Image.fromarray(arr[y0:y1, x0:x1])
        crop_path = get_data_dir() / "screenshots" / "dy_feed_icons.png"
        labeled_path = get_data_dir() / "screenshots" / "dy_feed_icons_labeled.png"
        crop_path.parent.mkdir(parents=True, exist_ok=True)
        crop.save(crop_path)
        centers = [((bx0 + bx1) // 2 - x0, (by0 + by1) // 2 - y0)
                   for bx0, by0, bx1, by1 in boxes]
        self._annotate_comment_avatars(str(crop_path), centers, str(labeled_path))
        try:
            result = self.vlm.recognize_numbered_feed_icon(str(labeled_path), len(boxes))
            idx = int(result.get("index", 0)) if isinstance(result, dict) else 0
        except Exception as e:
            logger.warning("VLM 编号评论图标识别失败: %s", e)
            return None
        if not (1 <= idx <= len(boxes)):
            return None
        bx0, by0, bx1, by1 = boxes[idx - 1]
        return (bx0 + bx1) // 2, (by0 + by1) // 2

    def _detect_feed_comment_icon_arr(self, arr: np.ndarray) -> Optional[tuple[int, int]]:
        """按「封闭气泡 + 三个点」形状识别右侧评论图标，不用竖排顺序/数量。

        主判据为像素孔洞分数（确定性坐标、零 VLM 开销）；模糊帧才用编号 VLM
        认语义编号并取对应像素中心，二者都不依赖图标在列表中的位置。
        """
        from scipy import ndimage

        h, w = arr.shape[:2]
        col_x = self._detect_feed_action_column(arr)
        if col_x is not None:
            roi = (
                max(0, col_x - int(w * 0.050)), int(h * 0.28),
                min(w, col_x + int(w * 0.050)), int(h * 0.90),
            )
        else:
            roi = (int(w * 0.88), int(h * 0.32), int(w * 0.99), int(h * 0.88))
        x0, y0, x1, y1 = roi
        step = 2
        sub = arr[y0:y1:step, x0:x1:step].astype(np.int16)
        lum = sub.mean(axis=2)
        med = float(np.median(lum))
        mad = max(float(np.median(np.abs(lum - med))), 1.0)
        base = med + max(mad * 3.0, (float(lum.max()) - med) * 0.50)
        sat = sub.max(axis=2) - sub.min(axis=2)
        bright_sat = sat[lum >= base]
        sat_med = float(np.median(bright_sat)) if bright_sat.size else float(np.median(sat))
        sat_mad = float(np.median(np.abs(bright_sat - sat_med))) if bright_sat.size else 0.0
        mask = (lum >= base) & (sat <= sat_med + max(sat_mad * 3.0, sat_med * 2.0))
        labels, num = ndimage.label(mask, structure=np.ones((3, 3), dtype=int))
        if num == 0:
            return None
        counts = np.bincount(labels.ravel())
        icon_min, icon_max = 0.008 * w, 0.040 * w
        parts: list[tuple[int, int, int, int, int]] = []
        for lb, sl in enumerate(ndimage.find_objects(labels), 1):
            if sl is None:
                continue
            ys, xs = sl
            bw, bh = (xs.stop - xs.start) * step, (ys.stop - ys.start) * step
            if not (icon_min <= bw <= icon_max and icon_min <= bh <= icon_max):
                continue
            if counts[lb] * step * step < bw * bh * 0.25:
                continue
            parts.append((
                x0 + xs.start * step, y0 + ys.start * step,
                x0 + (xs.stop - 1) * step, y0 + (ys.stop - 1) * step,
                counts[lb],
            ))
        # 同一图标可能被拆成多个亮块，按 y 邻近合并为一个候选框
        parts.sort(key=lambda p: (p[1] + p[3]) / 2)
        boxes: list[list[int]] = []
        for px0, py0, px1, py1, _n in parts:
            cy = (py0 + py1) / 2
            for box in boxes:
                if abs(cy - (box[1] + box[3]) / 2) <= (box[3] - box[1]) * 0.6:
                    box[0] = min(box[0], px0)
                    box[1] = min(box[1], py0)
                    box[2] = max(box[2], px1)
                    box[3] = max(box[3], py1)
                    break
            else:
                boxes.append([px0, py0, px1, py1])
        box_tuples = [tuple(b) for b in boxes]
        best_box = None
        best_score = 0.0
        for box in box_tuples:
            score = self._comment_bubble_score(arr, box)
            if score > best_score:
                best_score, best_box = score, box
        if best_box is not None and best_score >= 1.5:
            return (best_box[0] + best_box[2]) // 2, (best_box[1] + best_box[3]) // 2
        return self._vlm_numbered_feed_icon_center(arr, roi, box_tuples)

    def _detect_feed_comment_icon(self, shot: str) -> Optional[tuple[int, int]]:
        try:
            with Image.open(shot) as img:
                arr = np.asarray(img.convert("RGB"))
            pos = self._detect_feed_comment_icon_arr(arr)
            if pos is not None:
                logger.info("检测到右侧评论图标: center=(%d,%d)", pos[0], pos[1])
            return pos
        except Exception as e:
            logger.warning("右侧评论图标像素检测失败: %s", e)
            return None

    def _action_open_comments(self, shot: str) -> None:
        """feed：点击视频右侧评论图标打开评论面板（兼容推荐页与搜索详情页）"""
        self._set_step("视频界面：打开评论区...")
        detected = self._detect_feed_comment_icon(shot)
        if detected:
            sx, sy = detected
        else:
            try:
                with Image.open(shot) as img:
                    _arr = np.asarray(img.convert("RGB"))
                _h, _w = _arr.shape[:2]
                _col = self._detect_feed_action_column(_arr)
                crop_ratio = (
                    (max(0.0, (_col - int(_w * 0.06)) / _w), 0.30,
                     min(1.0, (_col + int(_w * 0.06)) / _w), 0.88)
                    if _col is not None else tuple(self.crop["feed_actions"])
                )
            except Exception:
                crop_ratio = tuple(self.crop["feed_actions"])
            loc = self.vlm.find_douyin_element(
                shot,
                "右侧操作栏里爱心点赞图标正下方的圆角对话气泡评论图标（气泡下方有评论数字；不是头像、不是爱心、不是星星）",
                crop_ratio=crop_ratio,
            )
            if not loc.get("found") or not loc.get("center"):
                # 不盲点固定比例：各页面右侧图标排布不同，识别不到就等下一轮重新识别
                logger.warning("未找到评论图标，不盲点固定坐标，等待下一轮重新识别")
                self._note_no_progress()
                return
            sx, sy = int(loc["center"][0]), int(loc["center"][1])
        x, y = self.browser.douyin_screenshot_to_screen(sx, sy)
        self._click(x, y, "打开评论区")
        self._verify_state({S_COMMENTS}, "after_open_comments", "打开评论区")

    @staticmethod
    @staticmethod
    def _near_square_blobs_arr(
        arr: np.ndarray, x0: int, x1: int, y0: int, y1: int,
    ) -> list[tuple[int, int, float, int, int, float, float]]:
        """提取左列区域的近圆连通块 (cx, cy, side, bw, bh, solidity, saturation)。

        色差与亮度门槛均取自当前区域自身的中位数/MAD 分布，不写死像素亮度；
        solidity=面积/包围盒面积（圆≈π/4，方块≈1）用于几何圆度证据；
        saturation=块内平均 RGB 极差，用于区分彩色头像与灰白文字/控件。
        """
        from scipy import ndimage

        sub = arr[y0:y1, x0:x1].astype(np.int16)
        flat = sub.reshape(-1, 3)
        bg = np.median(flat, axis=0)
        mad = max(float(np.median(np.abs(flat - bg))), 1.0)
        lum = sub.mean(axis=2)
        lum_med = float(np.median(lum))
        mask = (np.abs(sub - bg).max(axis=2) > mad * 3.0) & (lum > lum_med + mad)
        if not mask.any():
            return []
        labels, num = ndimage.label(mask, structure=np.ones((3, 3), dtype=int))
        if num == 0:
            return []
        counts = np.bincount(labels.ravel())
        sat_map = sub.max(axis=2) - sub.min(axis=2)
        sat_sums = np.bincount(labels.ravel(), weights=sat_map.ravel())
        blobs: list[tuple[int, int, float, int, int, float, float]] = []
        for lb, sl in enumerate(ndimage.find_objects(labels), 1):
            if sl is None:
                continue
            ys, xs = sl
            bw, bh = xs.stop - xs.start, ys.stop - ys.start
            area = int(counts[lb])
            solidity = area / max(1, bw * bh)
            # 无量纲几何判定：近圆/正方形且实心度高，排除昵称长条与空心框
            ratio = bw / max(1, bh)
            if (0.75 <= ratio <= 1.33
                    and solidity >= 0.45
                    and area >= mad):
                blobs.append((
                    x0 + (xs.start + xs.stop) // 2,
                    y0 + (ys.start + ys.stop) // 2,
                    (bw + bh) / 2.0, bw, bh, solidity,
                    float(sat_sums[lb] / max(1, area)),
                ))
        return blobs

    @staticmethod
    @staticmethod
    def _avatar_layer_by_size_gap(
        blobs: list[tuple[int, int, float, int, int, float, float]],
    ) -> list[tuple[int, int, float, int, int, float, float]]:
        """按本图近圆块尺寸的最大断层切出「大圆层」（头像），排除文字/表情小圆。

        不按数量投票：表情与汉字笔画里的圆再多也小于头像，最大尺寸断层之上
        即是头像层；低饱和的巨大灰白块不进入可信层，避免把断层带偏。
        """
        if not blobs:
            return []
        circle = float(np.pi / 4)
        # 圆度 + 近正方：排除圆角方块 AI 图标与宽扁输入条粘连块
        round_blobs = [
            b for b in blobs
            if abs(b[5] - circle) < abs(b[5] - 1.0)
            and 0.80 <= b[3] / max(1, b[4]) <= 1.20
        ]
        pool = round_blobs

        def size_clusters(items: list[tuple[int, int, float, int, int, float, float]]):
            sizes = sorted({round(b[2], 1) for b in items}, reverse=True)
            clusters: list[list[float]] = []
            for s in sizes:
                for cl in clusters:
                    if abs(s - cl[0]) <= cl[0] * 0.25:
                        cl.append(s)
                        break
                else:
                    clusters.append([s])
            return [float(np.median(cl)) for cl in clusters]

        reps = size_clusters(pool)
        # 若最大尺寸只有一个低饱和灰块（如底部输入条粘连），先剔掉再找断层
        max_sat = max((b[6] for b in pool), default=0.0)
        if len(reps) >= 2 and max_sat > 0:
            top = [b for b in pool if abs(b[2] - reps[0]) <= reps[0] * 0.25]
            if len(top) == 1 and top[0][6] < max_sat * 0.25:
                pool = [b for b in pool if b is not top[0]]
                reps = size_clusters(pool)
        gaps = [reps[i] - reps[i + 1] for i in range(len(reps) - 1)]
        if not gaps:
            return pool
        cut = int(np.argmax(gaps))
        threshold = (reps[cut] + reps[cut + 1]) / 2.0
        max_keep = reps[0]
        return [b for b in pool if threshold <= b[2] <= max_keep * 1.5]

    @staticmethod
    def _avatar_scale_cluster(
        blobs: list[tuple[int, int, float, int, int, float, float]],
    ) -> Optional[tuple[float, list[float]]]:
        """返回大圆层的 (直径, 边长列表)，兼容尺寸标定与 Hough 兜底调用。"""
        layer = DouyinWorker._avatar_layer_by_size_gap(blobs)
        if not layer:
            return None
        return float(np.median([b[2] for b in layer])), [b[2] for b in layer]

    @staticmethod
    def _calibrate_avatar_diameter(
        blobs: list[tuple[int, int, float, int, int, float, float]],
    ) -> Optional[float]:
        """从当前截图的近圆块自标定主头像直径（稳健尺寸簇，不受巨大伪块影响）。"""
        res = DouyinWorker._avatar_scale_cluster(blobs)
        return res[0] if res else None

    @staticmethod
    def _calibrate_diameter_from_heights(
        arr: np.ndarray, x0: int, x1: int, y0: int, y1: int,
    ) -> Optional[float]:
        """头像与昵称横向粘连时按连通块高度自标定直径（高度不被横向文字改变）。"""
        from scipy import ndimage

        sub = arr[y0:y1, x0:x1].astype(np.int16)
        flat = sub.reshape(-1, 3)
        bg = np.median(flat, axis=0)
        mad = max(float(np.median(np.abs(flat - bg))), 1.0)
        mask = (np.abs(sub - bg).max(axis=2) > mad * 3.0) & (
            sub.mean(axis=2) > float(np.median(sub.mean(axis=2))) + mad
        )
        labels, num = ndimage.label(mask, structure=np.ones((3, 3), dtype=int))
        if num == 0:
            return None
        heights = [
            sl[0].stop - sl[0].start
            for sl in ndimage.find_objects(labels)
            if sl is not None
            and (sl[0].stop - sl[0].start) < (y1 - y0) * 0.5
        ]
        if not heights:
            return None
        floor = max(heights) * 0.5
        cands = sorted(h for h in heights if h >= floor)
        clusters: list[list[int]] = []
        for hgt in cands:
            for cl in clusters:
                if abs(hgt - float(np.median(cl))) <= float(np.median(cl)) * 0.25:
                    cl.append(hgt)
                    break
            else:
                clusters.append([hgt])
        return float(np.median(max(clusters, key=len)))

    @staticmethod
    def _estimate_scale_from_text_height(
        arr: np.ndarray, x0: int, x1: int, y0: int, y1: int,
    ) -> Optional[float]:
        """无头像可标定时，由横向文字行高反推同一 UI 尺度（行高≈头像直径的 1/4）。"""
        from scipy import ndimage

        sub = arr[y0:y1, x0:x1]
        gray = sub.mean(axis=2)
        med = float(np.median(gray))
        mad = max(float(np.median(np.abs(gray - med))), 1.0)
        mask = gray > med + mad * 3.0
        labels, num = ndimage.label(mask, structure=np.ones((3, 3), dtype=int))
        if num == 0:
            return None
        heights = []
        for sl in ndimage.find_objects(labels):
            if sl is None:
                continue
            bh = sl[0].stop - sl[0].start
            bw = sl[1].stop - sl[1].start
            # 横向文字块：宽显著大于高，排除细横线与整块背景
            if bw > bh * 2 and 1 < bh < (y1 - y0) * 0.1:
                heights.append(bh)
        if not heights:
            return None
        return float(np.median(heights)) * 4.0

    @staticmethod
    def _detect_comment_avatars_hough_arr(
        arr: np.ndarray, diameter: Optional[float] = None,
        cluster_sides: Optional[list[float]] = None,
    ) -> list[tuple[int, int]]:
        """Hough 圆兜底检测评论头像：应对头像与昵称文字粘连导致的连通域漏检。

        圆半径/最小间距/列聚类容差全部由自标定头像直径推导，不依赖屏幕尺寸。
        """
        try:
            import cv2
        except Exception:
            return []
        h, w = arr.shape[:2]
        y0 = int(h * 0.08)
        if w <= 0 or h - y0 <= 0:
            return []
        x1 = int(w * 0.42)
        if x1 <= 0:
            return []
        band = arr[y0:, :x1]
        d = diameter
        cluster = cluster_sides
        if cluster is None:
            res = DouyinWorker._avatar_scale_cluster(
                DouyinWorker._near_square_blobs_arr(arr, 0, x1, y0, h)
            )
            if res:
                d, cluster = res
        if not cluster and d is None:
            # 头像与昵称粘连成横长块时，用连通块高度自标定头像直径（横向拼接
            # 不改变高度），不依赖任何固定像素范围
            d = DouyinWorker._calibrate_diameter_from_heights(arr, 0, x1, y0, h)
        if d is None or d < 2:
            return []
        cluster = cluster or [d]
        # 半径完全由主尺寸簇自身的边长范围推导（±同簇容差），不写死像素/比例
        min_r = max(2, int(min(cluster) * 0.5 * 0.75))
        max_r = int(max(cluster) * 0.5 * 1.25)
        if max_r <= min_r:
            return []
        gray = cv2.medianBlur(cv2.cvtColor(band, cv2.COLOR_RGB2GRAY), 5)
        circles = cv2.HoughCircles(
            gray, cv2.HOUGH_GRADIENT, dp=1.2,
            minDist=max(1, int(d * 1.2)),
            param1=100, param2=36,
            minRadius=min_r, maxRadius=max_r,
        )
        if circles is None:
            return []
        pts = np.round(circles[0]).astype(int)
        tol = max(1.0, d * 0.35)
        cols: list[list[tuple[int, int, int]]] = []
        for x, y, r in pts:
            for col in cols:
                if abs(x - sum(p[0] for p in col) / len(col)) <= tol:
                    col.append((int(x), int(y) + y0, int(r)))
                    break
            else:
                cols.append([(int(x), int(y) + y0, int(r))])
        strong = []
        for col in cols:
            if len(col) < 2:
                continue
            pts_sorted = sorted(col, key=lambda p: p[1])
            med_r = float(np.median([p[2] for p in col]))
            # 同一个头像上可能叠检多个圆，按直径间距去重
            dedup = [pts_sorted[0]]
            for p in pts_sorted[1:]:
                if p[1] - dedup[-1][1] >= med_r * 1.6:
                    dedup.append(p)
            if len(dedup) >= 2:
                strong.append((sum(p[0] for p in dedup) / len(dedup), dedup))
        if not strong:
            return []
        strong.sort(key=lambda item: item[0])
        return [(p[0], p[1]) for _x, col in strong[:2] for p in col]

    def _detect_comment_avatars_arr(self, arr: np.ndarray) -> list[tuple[int, int]]:
        """按「每行左侧大圆」检测评论头像，返回真实圆心（从上到下）。

        先用本图尺寸最大断层切出大圆层（头像），文字笔画与表情小圆全部排除；
        同一评论行只取最左侧大圆；按 x 聚类保留主评论列与缩进回复列，
        单成员列也保留（不按列成员数否决）。
        """
        h, w = arr.shape[:2]
        x0, x1 = int(w * 0.02), int(w * 0.42)
        y0, y1 = int(h * 0.08), int(h * 0.97)
        if y1 <= y0 or x1 <= x0:
            return []
        raw = DouyinWorker._near_square_blobs_arr(arr, x0, x1, y0, y1)
        layer = DouyinWorker._avatar_layer_by_size_gap(raw)
        if not layer:
            scale = DouyinWorker._avatar_scale_cluster(raw)
            return DouyinWorker._detect_comment_avatars_hough_arr(
                arr, scale[0] if scale else None, scale[1] if scale else None,
            )
        d = float(np.median([b[2] for b in layer]))
        # 同一行（y 相近）只保留最左侧大圆，排除行内右侧大表情/配图
        row_tol = max(1.0, d * 0.45)
        rows: list[list] = []
        for bx, by, side, *_rest in sorted(layer, key=lambda b: b[1]):
            for row in rows:
                if abs(by - row[0]) <= row_tol:
                    if bx < row[1]:
                        row[1], row[2] = bx, side
                    break
            else:
                rows.append([by, bx, side])
        points = [(bx, by) for by, bx, _side in rows]
        # 按 x 聚类成竖列（主评论列 + 缩进回复列），允许单成员列
        col_tol = max(1.0, d * 0.35)
        cols: list[list[tuple[int, int]]] = []
        for bx, by in points:
            for col in cols:
                if abs(bx - sum(p[0] for p in col) / len(col)) <= col_tol:
                    col.append((bx, by))
                    break
            else:
                cols.append([(bx, by)])
        cols.sort(key=lambda c: sum(p[0] for p in c) / len(c))
        centers = [p for col in cols[:2] for p in col]
        centers.sort(key=lambda p: p[1])
        if len(centers) < 2:
            hough = DouyinWorker._detect_comment_avatars_hough_arr(
                arr, d, [b[2] for b in layer],
            )
            # Hough 兜底只允许落在大圆层已确认的头像列上，排除行内表情/图标圆
            layer_xs = [row[1] for row in rows]
            hough = [
                p for p in hough
                if any(abs(p[0] - lx) <= col_tol for lx in layer_xs)
            ]
            if len(hough) > len(centers):
                return hough
        return centers

    def _wait_for_comments_loaded(self, shot: str) -> str:
        """轮询等待评论区头像渲染完成，避免「加载中」时误滚动跳过前几条评论。"""
        timeout = float(self.wait.get("after_open_comments", 0.0) or 0.0)
        if self.dry_run or timeout <= 0:
            return shot

        def has_avatars(path: str) -> bool:
            try:
                with Image.open(path) as img:
                    arr = np.asarray(img.convert("RGB"))
                crop = self._panel_arr(arr, "comment_panel")
                return bool(self._detect_comment_avatars_arr(crop))
            except Exception:
                return False

        if has_avatars(shot):
            return shot
        cur = shot
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            time.sleep(0.15)
            nxt = self.browser.take_douyin_screenshot(filename="dy_comments_wait.png", quiet=True)
            if nxt:
                cur = nxt
            if has_avatars(cur):
                logger.info("评论区头像已渲染，开始识别")
                return cur
        logger.warning("等待评论区头像渲染超时(%.1fs)，按当前画面继续", timeout)
        return cur

    def _detect_comment_avatars(self, crop_path: str) -> list[tuple[int, int]]:
        """在评论面板裁剪图左侧列用亮度检测头像圆心（VLM 返回的 y 坐标偏差较大）。"""
        try:
            with Image.open(crop_path) as img:
                arr = np.asarray(img.convert("RGB"))
            centers = self._detect_comment_avatars_arr(arr)
            if centers:
                logger.info("检测到评论头像 %d 个: %s", len(centers), centers)
            return centers
        except Exception as e:
            logger.warning("评论头像检测失败，回退 VLM 坐标: %s", e)
            return []

    @staticmethod
    def _avatars_key(detected: list[tuple[int, int]]) -> list[int]:
        """头像列特征：只取 y 坐标（x 固定为头像列，滚动体现为 y 变化）"""
        return sorted(int(y) for _x, y in detected)

    @staticmethod
    def _avatars_same(a: list[int], b: list[int], tol: int = 12) -> bool:
        """两屏头像列是否同一位置（数量相同且各 y 差在 tol 内）"""
        if len(a) != len(b) or not a:
            return False
        return all(abs(x - y) <= tol for x, y in zip(a, b))

    @staticmethod
    def _avatar_signature(arr: np.ndarray, x: int, y: int) -> np.ndarray:
        """取头像中心区域的 12x12 缩略图，用于同屏相同头像比对。"""
        h, w = arr.shape[:2]
        rad = 24
        x0, x1 = max(0, x - rad), min(w, x + rad)
        y0, y1 = max(0, y - rad), min(h, y + rad)
        crop = arr[y0:y1, x0:x1]
        if crop.size == 0:
            return np.zeros((12, 12, 3), dtype=np.float32)
        return np.asarray(
            Image.fromarray(crop).resize((12, 12), Image.Resampling.BILINEAR),
            dtype=np.float32,
        )

    @classmethod
    def _duplicate_avatar_indices(
        cls, arr: Optional[np.ndarray], avatars: list[tuple[int, int]],
    ) -> set[int]:
        """像素比对同屏头像，返回重复头像（自评/同用户重复评论）的下标集合。"""
        if arr is None or len(avatars) < 2:
            return set()
        sigs = [cls._avatar_signature(arr, x, y) for x, y in avatars]
        active = [i for i, s in enumerate(sigs) if float(s.std()) > 8]
        dup: set[int] = set()
        for a, i in enumerate(active):
            for j in active[a + 1:]:
                if float(np.abs(sigs[i] - sigs[j]).mean()) <= 12:
                    dup.update((i, j))
        return dup

    @staticmethod
    def _annotate_comment_avatars(
        crop_path: str, avatars: list[tuple[int, int]], out_path: str,
    ) -> str:
        """给像素检测到的每个头像右上角加红色编号，交给 VLM 只认昵称不报坐标。"""
        with Image.open(crop_path) as img:
            canvas = img.convert("RGB")
        draw = ImageDraw.Draw(canvas)
        for idx, (ax, ay) in enumerate(avatars, 1):
            bx, by, r = ax + 16, ay - 18, 14
            draw.ellipse(
                (bx - r, by - r, bx + r, by + r),
                fill=(220, 40, 40), outline=(255, 255, 255), width=2,
            )
            text = str(idx)
            draw.text((bx - 5 * len(text), by - 8), text, fill=(255, 255, 255))
        canvas.save(out_path)
        return out_path

    @classmethod
    def _numbered_avatar_comments(
        cls, result: dict, avatars: list[tuple[int, int]],
        crop_arr: Optional[np.ndarray] = None,
    ) -> list[dict]:
        """把 VLM 的「编号→昵称」映射转换成带确定性像素坐标的评论列表。"""
        if not isinstance(result, dict) or result.get("error") or not avatars:
            return []
        items = result.get("avatars")
        if items is None:
            items = result.get("comments")
        if not isinstance(items, list):
            return []
        valid: list[tuple[int, str, str, bool]] = []
        name_counts: dict[str, int] = {}
        for c in items:
            if not isinstance(c, dict):
                continue
            try:
                idx = int(c.get("index"))
            except (TypeError, ValueError):
                continue
            name = str(c.get("username") or "").strip()
            if not (1 <= idx <= len(avatars)) or not name:
                continue
            key = normalize_douyin_username(name) or name
            name_counts[key] = name_counts.get(key, 0) + 1
            valid.append((
                idx, name, str(c.get("comment_text") or ""),
                bool(c.get("is_author")),
            ))
        dup_avatars = cls._duplicate_avatar_indices(crop_arr, avatars)
        out: list[dict] = []
        for idx, name, text, is_author in valid:
            ax, ay = avatars[idx - 1]
            key = normalize_douyin_username(name) or name
            # 自评/同一用户在同一屏重复出现（相同头像或相同昵称）一律跳过，不点击
            skip_self = (
                is_author
                or (idx - 1) in dup_avatars
                or name_counts.get(key, 0) >= 2
            )
            out.append({
                "username": name,
                "avatar_center": [int(ax), int(ay)],
                "comment_text": text,
                "_pixel_avatar": True,
                "_skip_self": skip_self,
            })
        return out

    def _action_pick_commenter(self, shot: str) -> None:
        """comments：识别评论者，挑一个未私信过的，点其头像"""
        # 当前视频处理到上限 → 切下一个视频，不在本视频继续滚动评论
        if self.users_per_video > 0 and self._video_processed_count >= self.users_per_video:
            self._switch_to_next_video()
            return

        self._set_step("评论面板：识别评论用户...")
        # 刚打开评论区时可能仍是「加载中」：等头像渲染出来再识别，
        # 否则会误判为本屏无用户而滚动，直接跳过最前面的几条评论。
        shot = self._wait_for_comments_loaded(shot)
        crop_path, ox, oy = self._crop_right_panel(shot, "comment_panel")

        # 先做像素检测（约 30ms），用于配对与识别缓存 key
        crop_arr: Optional[np.ndarray] = None
        try:
            with Image.open(crop_path) as _img:
                crop_arr = np.asarray(_img.convert("RGB"))
                crop_h, crop_w = crop_arr.shape[:2]
        except Exception:
            crop_w, crop_h = 0, 0
        detected = self._detect_comment_avatars(crop_path)
        avatars_key = self._avatars_key(detected)
        # 刚点完一个头像回到评论区：进入连续展开阶段，只要当前屏还有可展开的
        # 「展开N条回复 / 展开更多」就每轮点一条（逐层、逐用户循环往复），
        # 直到没有可展开链接或点击无效，才退出展开阶段去点新露出的回复头像。
        if self._expand_before_next_avatar:
            if self._try_expand_replies(
                shot, avatars_key, crop_path, ox, oy, allow_vlm_fallback=False,
            ):
                return
            self._expand_before_next_avatar = False
        tol = max(90.0, crop_h * 0.12) if crop_h else 0.0

        cache_hit = (
            self._comments_cache is not None
            and self._avatars_same(self._comments_cache[0], avatars_key)
        )
        if cache_hit:
            comments = [dict(c) for c in self._comments_cache[1]]
            logger.info("评论识别命中缓存（同屏 %d 个头像，跳过 VLM）", len(avatars_key))
        else:
            # 优先「像素头像 + 红色编号 → VLM 只认昵称」：坐标由像素检测确定性给出，
            # 避免展开回复后 VLM avatar_center 漂移超过容差导致漏点展开出来的用户。
            comments: list[dict] = []
            if detected:
                try:
                    labeled_path = self._annotate_comment_avatars(
                        crop_path, detected,
                        str(Path(crop_path).with_name("dy_avatar_labels.png")),
                    )
                    numbered = self.vlm.recognize_numbered_avatars(
                        labeled_path, len(detected)
                    )
                    comments = self._numbered_avatar_comments(
                        numbered, detected, crop_arr
                    )
                    if comments:
                        logger.info("编号头像映射成功: %d 个", len(comments))
                except Exception as e:
                    logger.warning("编号头像识别失败，回退坐标识别: %s", e)
            if not comments:
                result = self.vlm.recognize_douyin_comments(crop_path)
                comments = result.get("comments", []) if isinstance(result, dict) else []
                if not comments and detected:
                    logger.warning("检测到 %d 个头像但评论识别为空，重试一次 VLM", len(detected))
                    result = self.vlm.recognize_douyin_comments(crop_path)
                    comments = result.get("comments", []) if isinstance(result, dict) else []
            if not comments:
                logger.info("评论面板未识别到用户，向下滚动加载更多")
                self._scroll_comments()
                self._note_no_progress()
                return
            # 缓存原始识别结果（头像列坐标 key -> 昵称+坐标），下次同屏直接复用
            self._comments_cache = (list(avatars_key), [dict(c) for c in comments])

        # 编号头像映射已经使用像素圆心，直接采信，不再按容差剔除；
        # 旧坐标识别路径仍走最近邻配对兜底，不能按序号覆盖（少检一个会整列错位）。
        dup_avatars = self._duplicate_avatar_indices(crop_arr, detected)
        paired: list[dict] = []
        for c in comments:
            cc = dict(c)
            if cc.pop("_pixel_avatar", False):
                center = cc.get("avatar_center")
                if isinstance(center, (list, tuple)) and len(center) == 2:
                    cc["avatar_center"] = [int(center[0]), int(center[1])]
                    paired.append(cc)
                continue
            center = cc.get("avatar_center")
            try:
                rx, ry = float(center[0]), float(center[1])
            except (TypeError, ValueError, IndexError):
                continue
            if crop_w and crop_h and rx <= 1000 and ry <= 1000:
                px, py = rx * crop_w / 1000.0, ry * crop_h / 1000.0
            else:
                px, py = rx, ry
            if detected:
                # 展开回复后会出现缩进的第二列头像，配对兼顾 x：避免同高度的缩进回复
                # 被误配到主评论头像（少一列/错一列都会点对人）。
                nearest_idx = min(
                    range(len(detected)),
                    key=lambda i: abs(detected[i][1] - py) + 0.6 * abs(detected[i][0] - px),
                )
                nearest = detected[nearest_idx]
                if nearest_idx in dup_avatars:
                    logger.info(
                        "评论「%s」为同屏自评/重复头像，跳过", cc.get("username", "")
                    )
                    continue
                if abs(nearest[1] - py) > tol:
                    logger.info(
                        "评论「%s」头像不在可见头像列（换算 y=%.0f，最近头像 y=%d），跳过",
                        cc.get("username", ""), py, nearest[1],
                    )
                    continue
                cc["avatar_center"] = [nearest[0], nearest[1]]
            else:
                cc["avatar_center"] = [int(round(px)), int(round(py))]
            paired.append(cc)
        comments = paired

        # 同屏重复昵称也视为自评/同用户重复评论，不点击
        screen_names: dict[str, int] = {}
        for c in comments:
            nm = str(c.get("username", "") or "").strip()
            key = normalize_douyin_username(nm) or nm
            if key:
                screen_names[key] = screen_names.get(key, 0) + 1

        # 候选元组：(用户名, x, y, 评论正文, 命中意向词)
        candidates: list[tuple[str, int, int, str, str]] = []
        for c in comments:
            name = str(c.get("username", "") or "").strip()
            key = normalize_douyin_username(name) or name
            if c.pop("_skip_self", False) or screen_names.get(key, 0) >= 2:
                logger.info("评论「%s」为自评/同屏重复用户，跳过", name)
                self._add_decision(name, "skipped", "同屏自评/重复用户")
                self._bump("duplicate_skipped")
                self._bump("total_skipped")
                continue
            if not name or self._is_processed(name):
                continue
            center = c.get("avatar_center")
            try:
                ax, ay = int(center[0]) + ox, int(center[1]) + oy
            except (TypeError, ValueError, IndexError):
                self._bump("no_position_skipped")
                continue
            comment_text = str(
                c.get("comment_text") or c.get("comment") or c.get("text") or ""
            )
            # 意向筛选：不命中的用户本轮跳过，不进入候选列表
            matched, keyword = self._comment_intent_match(comment_text, crop_path)
            if not matched:
                self._mark_processed(name)  # 避免同屏反复跳过
                self._bump("intent_skipped")
                self._bump("total_skipped")
                reason = f"未命中意向关键词:{keyword}" if keyword else "未命中意向关键词"
                self._add_decision(name, "skipped", reason)
                self._update_plan(name, "skipped", reason)
                self._record_skipped_click_event(
                    name, ax, ay, comment_text, reason,
                    video_index=self._video_index, intent_keyword=keyword,
                )
                logger.info("用户 %s 评论「%s」未命中意向关键词(%s)，跳过",
                            name, comment_text, keyword)
                self._flow_skip(
                    name,
                    f"评论「{comment_text[:30]}」未命中意向关键词"
                    + (f"({keyword})" if keyword else ""),
                )
                continue
            candidates.append((name, ax, ay, comment_text, keyword))

        if not candidates:
            if self._try_expand_replies(shot, avatars_key, crop_path, ox, oy):
                return
            logger.info("本屏评论用户均已处理或未命中意向，向下滚动加载更多")
            self._scroll_comments()
            self._note_no_progress()
            return

        self._bump("scanned_count", len(comments))

        # 数据库二次去重：逐个候选过滤，挑第一个 N 天内未私信过的用户。
        # 关键：不能只看第一个候选就 return——否则首个已私信用户会卡住整屏，
        # 后面未私信的用户永远得不到处理（只能等滚动，可能滚过头漏人）。
        fresh: list[tuple[str, int, int, str, str]] = []
        for name, ax, ay, comment_text, keyword in candidates:
            try:
                if is_douyin_user_messaged_recently(
                    name, self.dedup_days, account=self.account or None,
                ):
                    self._mark_processed(name)
                    self._bump("duplicate_skipped")
                    self._bump("total_skipped")
                    self._add_decision(name, "skipped", "重复用户")
                    self._update_plan(name, "skipped", "重复用户")
                    # 未点击也落一条事件，历史可显示未点击原因
                    self._record_skipped_click_event(
                        name, ax, ay, comment_text, "重复用户",
                        video_index=self._video_index, intent_keyword=keyword,
                    )
                    logger.info("用户 %s %d 天内已私信，跳过", name, self.dedup_days)
                    self._flow_skip(name, f"{self.dedup_days} 天内已私信（数据库去重）")
                    continue
            except Exception as e:
                logger.warning("去重查询失败(%s，按未私信处理): %s", name, e)
            fresh.append((name, ax, ay, comment_text, keyword))

        if not fresh:
            if self._try_expand_replies(shot, avatars_key, crop_path, ox, oy):
                return
            logger.info("本屏评论用户均为重复私信，向下滚动加载更多")
            self._scroll_comments()
            self._note_no_progress()
            return

        # 回到评论区、确认要点下一个头像时补齐本周期剩余等待，
        # 让「点头像 → 返回评论区 → 点下一个」的整体间隔稳定落在 cycle_min~cycle_max。
        self._wait_cycle_budget()
        if self._stop_requested:
            return

        self._set_plan([c[0] for c in fresh[:10]])
        name, ax, ay, comment_text, keyword = fresh[0]

        # 点击前生成话术：模板轮转与 video_index 绑定本次点击，发送时直接用这份文本。
        text, template_name = self._next_message(name, comment_text, keyword)
        self._pending_message = text
        self._pending_template_name = template_name
        self._pending_intent_keyword = keyword
        self._pending_comment_text = comment_text
        self._pending_video_index = self._video_index

        # 点击前动态护栏：头像落点必须在评论面板内，防止锚点抖动点到视频画面
        if not self._inside_comments_panel(shot, ax + ox, ay + oy):
            logger.warning("头像候选 (%d,%d) 落在评论面板外，放弃点击", ax + ox, ay + oy)
            self._note_no_progress()
            return
        x, y = self.browser.douyin_screenshot_to_screen(ax, ay)
        if crop_arr is not None:
            self._pending_avatar_sig = self._avatar_signature(crop_arr, ax, ay)
        # 切换用户时清空上一位的抖音号，杜绝跨用户串号
        self._pending_uid = ""
        self._pending_uid_for = ""
        self._set_step(f"点击用户「{name}」的头像进入主页")
        # 真正点击前落库：点击事件 id 保存到当前上下文，发送时再关联
        self._current_click_event_id = self._record_click_event(
            name, ax, ay, comment_text,
            video_index=self._video_index, intent_keyword=keyword,
            template_name=template_name,
        )
        self._begin_cycle()
        self._flow_start(name, f"评论头像({ax},{ay})", text)
        self._click(x, y, f"点击头像-{name}")
        self._bump("clicked_count")
        self._video_processed_count += 1
        with self._lock:
            self._stats["current_video_processed"] = self._video_processed_count
        self._pending_user = name
        self._expand_before_next_avatar = True
        self._update_plan(name, "applying")
        self._verify_state({S_PROFILE}, "after_avatar", f"进入「{name}」主页")
        self._reset_progress()

    def _begin_cycle(self) -> None:
        """点击头像时开启一个随机时长周期；开关关闭时不控节奏。"""
        if self.dry_run or not self.cycle_enabled or self.cycle_max_seconds <= 0:
            self._cycle_started_at = None
            self._cycle_target = 0.0
            return
        self._cycle_started_at = time.monotonic()
        self._cycle_target = random.uniform(self.cycle_min_seconds, self.cycle_max_seconds)
        logger.info(
            "本轮节奏目标 %.1fs（配置 %.1f~%.1fs）",
            self._cycle_target, self.cycle_min_seconds, self.cycle_max_seconds,
        )

    def _wait_cycle_budget(self) -> None:
        """回到评论区后补齐剩余周期时长，分段 sleep 以便及时响应停止请求。"""
        if self._cycle_started_at is None:
            return
        try:
            remain = self._cycle_target - (time.monotonic() - self._cycle_started_at)
            if remain > 0.05 and not self._stop_requested:
                self._set_step(f"节奏等待 {remain:.1f}s 后点击下一个头像...")
                deadline = time.monotonic() + remain
                while not self._stop_requested:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        break
                    time.sleep(min(0.2, left))
                logger.info("周期补齐等待 %.1fs（目标 %.1fs）", remain, self._cycle_target)
        finally:
            self._cycle_started_at = None
            self._cycle_target = 0.0

    def _profile_area_right(self, arr: np.ndarray) -> int:
        """动态定位个人主页右边界：并排打开消息面板时以搜索条左边界为锚点。

        若该灰块左侧紧贴同高红色「关注」按钮，则它是主页「私信」按钮而非
        消息搜索条，主页仍独占全宽，不应收缩锚点。
        """
        h, w = arr.shape[:2]
        bar = self._detect_dm_inbox_bar_arr(arr)
        if bar is None:
            return w
        bar_minx, bar_miny, _bar_maxx, bar_maxy = bar
        ry0, ry1 = max(0, bar_miny - int(h * 0.02)), min(h, bar_maxy + int(h * 0.02))
        rx0 = max(0, bar_minx - int(w * 0.22))
        sub = arr[ry0:ry1, rx0:bar_minx].astype(np.int16)
        if sub.size:
            r, g, b = sub[..., 0], sub[..., 1], sub[..., 2]
            red = (r > 150) & ((r - g) > 50) & ((r - b) > 30)
            cols = red.sum(axis=0)
            active = np.nonzero(cols >= max(2, int((ry1 - ry0) * 0.25)))[0]
            if (active.size >= int(w * 0.04)
                    and bar_minx - (rx0 + int(active.max())) <= int(w * 0.02)):
                return w
        return max(int(w * 0.45), bar_minx)

    def _profile_top_action_bounds(self, arr: np.ndarray) -> tuple[int, int, int, int]:
        """按主页实际可用区域计算「关注/私信」按钮行 ROI，不依赖整屏固定比例。"""
        h, _w = arr.shape[:2]
        right = self._profile_area_right(arr)
        return int(right * 0.55), int(h * 0.10), right, int(h * 0.28)

    def _detect_profile_dm_button_arr(self, arr: np.ndarray) -> Optional[tuple[int, int]]:
        """向量化检测个人主页右上角灰色「私信」按钮，返回全图坐标 (x, y) 或 None。"""
        h, w = arr.shape[:2]
        x0, y0, x1, y1_top = self._profile_top_action_bounds(arr)
        y1 = min(y1_top, int(arr.shape[0] * 0.26))
        rw, rh = x1 - x0, y1 - y0
        if rw < 50 or rh < 30:
            return None
        roi = arr[y0:y1, x0:x1].astype(np.int16)
        r, g, b = roi[..., 0], roi[..., 1], roi[..., 2]
        v = (r + g + b) / 3.0
        mx = np.maximum(np.maximum(r, g), b)
        mn = np.minimum(np.minimum(r, g), b)
        mask = ((v >= 75.0) & (v <= 170.0) & ((mx - mn) <= 16) & ((b - r) <= 16))
        if not mask.any():
            return None
        from scipy import ndimage

        labels, num = ndimage.label(mask)  # 默认 4 邻域，与原实现一致
        if num == 0:
            return None
        counts = np.bincount(labels.ravel())
        objs = ndimage.find_objects(labels)
        min_area = max(400, int(w * h * 0.0004))
        min_w, max_w = int(w * 0.02), int(w * 0.12)
        min_h, max_h = int(h * 0.015), int(h * 0.08)
        best_key = -1
        best: Optional[tuple[int, int, int]] = None  # (cx, cy, area)
        for lb in range(1, num + 1):
            area = int(counts[lb])
            if area < min_area:
                continue
            sl = objs[lb - 1]
            ys, xs = sl
            minx, maxx = xs.start, xs.stop - 1
            miny, maxy = ys.start, ys.stop - 1
            bw, bh = maxx - minx + 1, maxy - miny + 1
            if not (min_w <= bw <= max_w and min_h <= bh <= max_h):
                continue
            key = minx + maxx
            if key > best_key:
                best_key = key
                best = ((minx + maxx) // 2, (miny + maxy) // 2, area)
        if best is None:
            return None
        return x0 + best[0], y0 + best[1]

    def _detect_profile_dm_button(self, shot: str) -> Optional[tuple[int, int]]:
        """在个人主页截图右上区域检测灰色「私信」按钮（VLM 对该按钮坐标定位不稳定）。

        做法：在右上 ROI 内找中性灰（低饱和、亮度 75~170）像素的连通域，按宽高/面积过滤出按钮块；
        若「关注」已变成灰色「已关注」而出现多个候选，取最右侧（最靠近右边缘）的一个。
        返回全图坐标 (x, y)；检测不到返回 None。
        """
        try:
            with Image.open(shot) as img:
                arr = np.asarray(img.convert("RGB"))
            pos = self._detect_profile_dm_button_arr(arr)
            if pos is not None:
                logger.info("检测到个人主页私信按钮: center=(%d,%d)", pos[0], pos[1])
            return pos
        except Exception as e:
            logger.warning("个人主页私信按钮检测失败，回退 VLM: %s", e)
            return None

    @staticmethod
    def _bright_clusters_arr(
        arr: np.ndarray, roi: tuple[int, int, int, int], thr: int,
    ) -> list[tuple[int, int, int, int, int, int, int]]:
        """在 ROI 内找中性亮色像素的 8 邻域连通块（步长 2 采样，向量化）。

        返回 [(采样像素数, minx, miny, maxx, maxy, cx, cy), ...]（全图坐标）。
        """
        h, w = arr.shape[:2]
        x0, y0, x1, y1 = roi
        xa, xb = max(0, x0), min(w, x1)
        ya, yb = max(0, y0), min(h, y1)
        if xb <= xa or yb <= ya:
            return []
        sub = arr[ya:yb:2, xa:xb:2].astype(np.int16)
        mn = sub.min(axis=2)
        mx = sub.max(axis=2)
        mask = (mn >= thr) & ((mx - mn) <= 22)
        if not mask.any():
            return []
        from scipy import ndimage

        labels, num = ndimage.label(mask, structure=np.ones((3, 3), dtype=int))
        if num == 0:
            return []
        counts = np.bincount(labels.ravel())
        objs = ndimage.find_objects(labels)
        comps: list[tuple[int, int, int, int, int, int, int]] = []
        for lb in range(1, num + 1):
            sl = objs[lb - 1]
            ys, xs = sl
            minx = xa + xs.start * 2
            maxx = xa + (xs.stop - 1) * 2
            miny = ya + ys.start * 2
            maxy = ya + (ys.stop - 1) * 2
            comps.append((
                int(counts[lb]), minx, miny, maxx, maxy,
                (minx + maxx) // 2, (miny + maxy) // 2,
            ))
        return comps

    def _detect_dm_close_x_arr(self, arr: np.ndarray) -> Optional[tuple[int, int]]:
        h, w = arr.shape[:2]
        # 只认私信面板标题栏 X（y≈0.087h）。顶部 y≈0.03h 的置顶「图钉」
        # 也在右上 ROI 内，旧逻辑按最右侧亮块会误点图钉，导致面板关不掉。
        roi = (int(w * 0.93), int(h * 0.06), w - 2, int(h * 0.14))
        comps = self._bright_clusters_arr(arr, roi, thr=105)
        cands = [
            c for c in comps
            if 12 <= c[0] <= 4000
            and 0.06 * h <= c[6] <= 0.14 * h
            and (c[3] - c[1]) <= w * 0.05 and (c[4] - c[2]) <= h * 0.05
        ]
        if not cands:
            return None
        c = max(cands, key=lambda c: c[5])  # 标题栏内最右侧
        return c[5], c[6]

    def _detect_dm_close_x(self, shot: str) -> Optional[tuple[int, int]]:
        """私信面板右上角的关闭按钮 X（面板标题栏最右侧的灰色亮色图标）。"""
        try:
            with Image.open(shot) as img:
                arr = np.asarray(img.convert("RGB"))
            pos = self._detect_dm_close_x_arr(arr)
            if pos is not None:
                logger.info("检测到私信面板关闭按钮: center=(%d,%d)", pos[0], pos[1])
            return pos
        except Exception as e:
            logger.warning("私信关闭按钮检测失败: %s", e)
            return None

    def _detect_profile_back_arr(self, arr: np.ndarray) -> Optional[tuple[int, int]]:
        h, w = arr.shape[:2]
        roi = (int(w * 0.05), int(h * 0.012), int(w * 0.095), int(h * 0.055))
        comps = self._bright_clusters_arr(arr, roi, thr=90)
        cands = [
            c for c in comps
            if 12 <= c[0] <= 4000
            and (c[3] - c[1]) <= w * 0.02 and (c[4] - c[2]) <= h * 0.04
        ]
        if not cands:
            return None
        c = min(cands, key=lambda c: c[5])  # 最左侧
        return c[5], c[6]

    def _detect_profile_back(self, shot: str) -> Optional[tuple[int, int]]:
        """个人主页左上角的返回箭头 < 按钮。"""
        try:
            with Image.open(shot) as img:
                arr = np.asarray(img.convert("RGB"))
            pos = self._detect_profile_back_arr(arr)
            if pos is not None:
                logger.info("检测到个人主页返回箭头: center=(%d,%d)", pos[0], pos[1])
            return pos
        except Exception as e:
            logger.warning("个人主页返回箭头检测失败: %s", e)
            return None

    def _detect_video_back_arr(self, arr: np.ndarray) -> Optional[tuple[int, int]]:
        """作品视频页左上角返回按钮：在左上角区域内找最靠左上的亮色细线簇。

        返回箭头是一根细线，采样后亮点很少，不能用大面积阈值过滤；
        不假定按钮固定在某个坐标，避免不同页面布局变化时点偏。
        """
        h, w = arr.shape[:2]
        roi = (int(w * 0.015), int(h * 0.02), int(w * 0.058), int(h * 0.11))
        comps = self._bright_clusters_arr(arr, roi, thr=110)
        cands = [
            c for c in comps
            if 4 <= c[0] <= 6000
            and 4 <= (c[3] - c[1]) <= w * 0.04
            and 4 <= (c[4] - c[2]) <= h * 0.08
        ]
        if not cands:
            return None
        c = min(cands, key=lambda c: c[5] + c[6])
        return c[5], c[6]

    def _detect_video_back(self, shot: str) -> Optional[tuple[int, int]]:
        """作品视频页左上角返回主页按钮。"""
        try:
            with Image.open(shot) as img:
                arr = np.asarray(img.convert("RGB"))
            pos = self._detect_video_back_arr(arr)
            if pos is not None:
                logger.info("检测到视频页返回主页按钮: center=(%d,%d)", pos[0], pos[1])
            return pos
        except Exception as e:
            logger.warning("视频页返回按钮检测失败: %s", e)
            return None

    def _detect_dm_input_send_arr(
        self, arr: np.ndarray,
    ) -> tuple[Optional[tuple[int, int]], Optional[tuple[int, int]]]:
        """向量化检测私信面板底部灰色输入条与右侧红色发送按钮。"""
        h, w = arr.shape[:2]
        x0, x1 = int(w * 0.60), w
        y0, y1 = int(h * 0.85), h
        if y1 <= y0 or x1 <= x0:
            return None, None
        sub = arr[y0:y1, x0:x1].astype(np.int16)
        r, g, b = sub[..., 0], sub[..., 1], sub[..., 2]
        # 输入条灰色 RGB≈(70,71,80)，面板背景≈(37,38,49)
        mask = (
            (r >= 58) & (r <= 96) & (g >= 58) & (g <= 96) & (b >= 66) & (b <= 108)
            & (np.abs(r - g) <= 8) & ((b - r) >= 4) & ((b - r) <= 20)
        )
        if not mask.any():
            return None, None
        from scipy import ndimage

        # 只取连通域：主页/视频页底部可能有同色灰块干扰，全局 bbox 会被拉宽导致漏检
        labels, num = ndimage.label(mask, structure=np.ones((3, 3), dtype=int))
        if num == 0:
            return None, None
        counts = np.bincount(labels.ravel())
        objs = ndimage.find_objects(labels)
        best: Optional[tuple[int, int, int, int, int]] = None  # (n, min_x, min_y, max_x, max_y)
        for lb in range(1, num + 1):
            n = int(counts[lb])
            ys, xs = objs[lb - 1]
            min_x = x0 + xs.start
            max_x = x0 + xs.stop - 1
            min_y = y0 + ys.start
            max_y = y0 + ys.stop - 1
            bw, bh = max_x - min_x + 1, max_y - min_y + 1
            if not (w * 0.12 <= bw <= w * 0.30 and h * 0.025 <= bh <= h * 0.08):
                continue
            if min_x < w * 0.70 or n < bw * bh * 0.45:
                continue
            if best is None or n > best[0]:
                best = (n, min_x, min_y, max_x, max_y)
        if best is None:
            return None, None
        _n, min_x, min_y, max_x, max_y = best
        bw = max_x - min_x + 1
        ix = min_x + int(bw * 0.22)
        iy = (min_y + max_y) // 2
        # 发送按钮：输入条内偏红圆形按钮（空输入时为暗红，输入后变亮红）
        rs = arr[min_y:max_y + 1, min_x:max_x + 1].astype(np.int16)
        rr, gg, bb = rs[..., 0], rs[..., 1], rs[..., 2]
        red = (rr >= 95) & ((rr - gg) >= 20) & ((rr - bb) >= 8)
        send: Optional[tuple[int, int]] = None
        if red.any():
            rys, rxs = np.nonzero(red)
            sx_min = int(rxs.min()) + min_x
            sx_max = int(rxs.max()) + min_x
            sy_min = int(rys.min()) + min_y
            sy_max = int(rys.max()) + min_y
            if ((sx_max - sx_min + 1) >= w * 0.008
                    and (sy_max - sy_min + 1) >= h * 0.008):
                send = ((sx_min + sx_max) // 2, (sy_min + sy_max) // 2)
        return (ix, iy), send

    @staticmethod
    def _detect_dm_send_failure_arr(arr: np.ndarray) -> bool:
        """检测私信发送失败标志：蓝色消息气泡左侧的红色感叹号圆 ❗。

        实测发送失败时蓝色气泡(RGB≈75,151,243)左侧约 6px 处有 28x28 的
        红色圆(RGB≈237,77,101)。用「红色近圆 + 右侧紧邻蓝色气泡」组合判定，
        避免把「关注」按钮等红色元素误判成发送失败。
        """
        h, w = arr.shape[:2]
        x0, x1 = int(w * 0.70), w
        y0, y1 = int(h * 0.05), int(h * 0.92)
        sub = arr[y0:y1, x0:x1].astype(np.int16)
        r, g, b = sub[..., 0], sub[..., 1], sub[..., 2]
        red = (r >= 160) & ((r - g) >= 60) & ((r - b) >= 40)
        if not red.any():
            return False
        blue = (b >= 150) & ((b - r) >= 30) & ((b - g) >= 10)
        from scipy import ndimage

        labels, num = ndimage.label(red, structure=np.ones((3, 3), dtype=int))
        if num == 0:
            return False
        counts = np.bincount(labels.ravel())
        for sl in ndimage.find_objects(labels):
            if sl is None:
                continue
            ys, xs = sl
            bw, bh = xs.stop - xs.start, ys.stop - ys.start
            if not (18 <= bw <= 60 and 18 <= bh <= 60
                    and 0.7 <= bw / max(1, bh) <= 1.4):
                continue
            lb = labels[ys.start, xs.start]
            if counts[lb] < bw * bh * 0.45:
                continue
            rx0, rx1 = x0 + xs.stop + 4, min(x1, x0 + xs.stop + 40)
            ry0, ry1 = max(y0, y0 + ys.start - 20), min(y1, y0 + ys.stop + 20)
            if rx1 <= rx0 or ry1 <= ry0:
                continue
            bsub = blue[ry0 - y0:ry1 - y0, rx0 - x0:rx1 - x0]
            if bsub.size and float(bsub.mean()) > 0.25:
                return True
        return False

    def _detect_dm_input_send(
        self, shot: str,
    ) -> tuple[Optional[tuple[int, int]], Optional[tuple[int, int]]]:
        """检测私信面板底部的灰色输入条与右侧红色发送按钮（VLM 对 dm 面板坐标不稳定）。

        返回 ((输入框点击点x, y), (发送按钮x, y) 或 None)；检测不到返回 (None, None)。
        """
        try:
            with Image.open(shot) as img:
                arr = np.asarray(img.convert("RGB"))
            input_pt, send = self._detect_dm_input_send_arr(arr)
            if input_pt is not None:
                logger.info("检测到私信输入条: 输入点击点=(%d,%d), 发送按钮=%s",
                            input_pt[0], input_pt[1], send)
            return input_pt, send
        except Exception as e:
            logger.warning("私信输入条检测失败，回退 VLM: %s", e)
            return None, None

    @staticmethod
    def _sustained_panel_edge(arr: np.ndarray) -> Optional[int]:
        """按全高逐行亮度跃降的中位数定位真实竖面板边界；无显著边界返回 None。"""
        from scipy import ndimage

        h, w = arr.shape[:2]
        win = max(4, int(w * 0.005))
        lo, hi = int(w * 0.40), int(w * 0.90)
        if hi + 2 * win > w or hi <= lo + 2 * win:
            return None
        lum = arr[int(h * 0.08):int(h * 0.88)].astype(np.float32).mean(axis=2)
        csum = np.pad(np.cumsum(lum, axis=1), ((0, 0), (1, 0)))
        left_band = (csum[:, lo - win:hi - win] - csum[:, lo - 2 * win:hi - 2 * win]) / win
        right_band = (csum[:, lo + 2 * win:hi + 2 * win] - csum[:, lo + win:hi + win]) / win
        prof = ndimage.uniform_filter1d(
            left_band - right_band, size=max(3, int(h * 0.02)), axis=0,
        )
        sustained = np.median(prof, axis=0)
        idx = lo + int(np.argmax(sustained))
        contrast = float(np.max(sustained) - np.min(sustained))
        if (float(sustained[idx - lo]) > DouyinWorker._noise_baseline(sustained)
                and float(sustained[idx - lo]) >= contrast * 0.25):
            return idx + win // 2
        return None

    @staticmethod
    def _has_bottom_dm_input_arr(arr: np.ndarray) -> bool:
        """底部是否存在私信输入条（不依赖面板左边界，避免与搜索条检测递归）。"""
        from scipy import ndimage

        h, w = arr.shape[:2]
        x0 = int(w * 0.60)
        sub = arr[int(h * 0.85):, x0:].astype(np.int16)
        lum = sub.mean(axis=2)
        bg = float(np.quantile(lum.ravel(), 0.25))
        low = lum[lum <= bg * 1.5]
        mad = max(float(np.median(np.abs(low - np.median(low)))), 1.0)
        sat = sub.max(axis=2) - sub.min(axis=2)
        sat_med = float(np.median(sat))
        sat_mad = max(float(np.median(np.abs(sat - sat_med))), 1.0)
        mask = ((lum >= bg + max(mad * 3.0, (float(lum.max()) - bg) * 0.10))
                & (sat <= sat_med + sat_mad * 3.0))
        labels, num = ndimage.label(mask, structure=np.ones((3, 3), dtype=int))
        if num == 0:
            return False
        counts = np.bincount(labels.ravel())
        panel_w = w - x0
        for lb, sl in enumerate(ndimage.find_objects(labels), 1):
            if sl is None:
                continue
            ys, xs = sl
            bw, bh = xs.stop - xs.start, ys.stop - ys.start
            if (bw >= panel_w * 0.30 and bw * 0.03 <= bh <= panel_w * 0.15
                    and bw >= bh * 2 and counts[lb] >= bw * bh * 0.45):
                return True
        return False

    @staticmethod
    def _detect_dm_inbox_bar_arr(
        arr: np.ndarray,
    ) -> Optional[tuple[int, int, int, int]]:
        """检测「消息」会话列表顶部灰色搜索条，返回 (minx, miny, maxx, maxy)。

        页面门控：个人私聊页有底部输入条、没有顶部搜索条，直接返回 None；
        候选灰条还须贴近右侧面板右缘（按灰条自身宽度相对判断），
        排除视频顶部搜索框下方的同色横条。
        """
        if DouyinWorker._has_bottom_dm_input_arr(arr):
            return None
        h, w = arr.shape[:2]
        # 不假定消息面板固定在最右 24%：在右半区按灰色长条形状动态定位
        x0, x1 = int(w * 0.50), w
        y0, y1 = int(h * 0.06), int(h * 0.35)
        step = 2
        if y1 <= y0 or x1 <= x0:
            return None
        sub = arr[y0:y1:step, x0:x1:step].astype(np.int16)
        r, g, b = sub[..., 0], sub[..., 1], sub[..., 2]
        # 搜索条灰色 RGB≈(70,71,80)，面板背景≈(37,38,49)
        mask = (
            (r >= 58) & (r <= 96) & (g >= 58) & (g <= 96) & (b >= 66) & (b <= 108)
            & (np.abs(r - g) <= 8) & ((b - r) >= 4) & ((b - r) <= 20)
        )
        if not mask.any():
            return None
        from scipy import ndimage

        labels, num = ndimage.label(mask, structure=np.ones((3, 3), dtype=int))
        if num == 0:
            return None
        counts = np.bincount(labels.ravel())
        objs = ndimage.find_objects(labels)
        best: Optional[tuple[int, int, int, int, int]] = None  # (n, minx, miny, maxx, maxy)
        for lb in range(1, num + 1):
            n = int(counts[lb])
            sl = objs[lb - 1]
            ys, xs = sl
            minx = x0 + xs.start * step
            maxx = x0 + (xs.stop - 1) * step
            miny = y0 + ys.start * step
            maxy = y0 + (ys.stop - 1) * step
            bw, bh = maxx - minx + 1, maxy - miny + 1
            if n * step * step < bw * bh * 0.45:
                continue
            if not (w * 0.12 <= bw <= w * 0.28 and h * 0.02 <= bh <= h * 0.06):
                continue
            # 页面结构证据：搜索条要么贴近右侧面板右缘，要么左端贴近真实竖面板边界；
            # 视频顶部同色横条既远离右缘、又没有贯穿全高的面板边界
            panel_edge = DouyinWorker._sustained_panel_edge(arr)
            if (w - maxx > bw
                    and (panel_edge is None
                         or not (minx - bw * 0.5 <= panel_edge <= minx + bw * 0.25))):
                continue
            if best is None or n > best[0]:
                best = (n, minx, miny, maxx, maxy)
        if best is None:
            return None
        _n, minx, miny, maxx, maxy = best
        return minx, miny, maxx, maxy

    @classmethod
    def _detect_dm_inbox_arr(cls, arr: np.ndarray) -> Optional[tuple[int, int]]:
        """返回第一行会话点击点（仅用于限定行区域，不假定它就是目标任务）。"""
        h = arr.shape[:2][0]
        bar = cls._detect_dm_inbox_bar_arr(arr)
        if bar is None:
            return None
        minx, _miny, maxx, maxy = bar
        return (minx + maxx) // 2, maxy + int(h * 0.050)

    @classmethod
    def _detect_dm_inbox_search_arr(cls, arr: np.ndarray) -> Optional[tuple[int, int]]:
        """返回「消息」列表顶部搜索条的点击中心，用于按昵称搜索历史会话。"""
        bar = cls._detect_dm_inbox_bar_arr(arr)
        if bar is None:
            return None
        minx, miny, maxx, maxy = bar
        return (minx + maxx) // 2, (miny + maxy) // 2

    def _clear_inbox_search(
        self, shot: str, fallback_pt: tuple[int, int],
    ) -> None:
        """搜索历史会话失败后清空搜索框，避免下一轮消息列表一直被关键词过滤。"""
        try:
            with Image.open(shot) as img:
                arr = np.asarray(img.convert("RGB"))
            pt = self._detect_dm_inbox_search_arr(arr) or fallback_pt
            sx, sy = self.browser.douyin_screenshot_to_screen(*pt)
            self._click(sx, sy, "点击消息列表搜索框清空")
            mod = "command" if sys.platform == "darwin" else "ctrl"
            self.action.hotkey(mod, "a", description="全选消息搜索词")
            self.action.press_key("backspace", description="清空消息搜索词")
        except Exception as e:
            logger.warning("清空消息列表搜索词失败: %s", e)

    def _detect_dm_inbox(self, shot: str) -> Optional[tuple[int, int]]:
        """检测「消息」会话列表面板（新会话点私信后打开的是列表而非聊天窗口）。

        通过右侧面板上方的灰色「搜索」条（取最大的灰块连通域）定位列表；
        返回第一行会话的点击点，仅用于限定会话行区域，不假定它就是目标任务。
        """
        try:
            with Image.open(shot) as img:
                arr = np.asarray(img.convert("RGB"))
            pos = self._detect_dm_inbox_arr(arr)
            if pos is not None:
                logger.info("检测到消息列表面板: 第一行会话点击点=(%d,%d)", pos[0], pos[1])
            return pos
        except Exception as e:
            logger.warning("消息列表面板检测失败: %s", e)
            return None

    # ----------------- 像素状态分类（快速路径，避免每轮调用 VLM） -----------------

    @staticmethod
    def _has_comments_tab(arr: np.ndarray) -> bool:
        """评论区特征：右侧整体暗色面板 + 「评论」选中 tab 下方的细红线。

        推荐页顶部有导航栏，红线约在 11% 高度；搜索详情页评论区顶到窗口顶部，
        红线约在 5% 高度。因此在 2%~20% 高度范围内按「细长水平红线」匹配，
        视频流/主页/私信界面无此红线。
        """
        h, w = arr.shape[:2]
        # 只取顶部 tab 行附近判断暗面板：正文里的亮图/蛋糕缩略图会把整块
        # 暗色占比拉到 0.797，卡死在 0.80 硬阈值上导致真实评论区被误判成 dm
        # （随后误点纠正点右上角 X 关掉评论区，形成「开→关」循环）。
        panel = arr[int(h * 0.02):int(h * 0.20), int(w * 0.72):int(w * 0.94)]
        if panel.size == 0:
            return False
        if float((panel.max(axis=2) < 62).mean()) < 0.70:
            return False
        # x 限制在「评论」tab 所在列，排除窗口右上角「关注」按钮等红色元素
        x0, x1 = int(w * 0.71), int(w * 0.79)
        y0, y1 = int(h * 0.02), int(h * 0.20)
        roi = arr[y0:y1, x0:x1].astype(np.int16)
        r, g, b = roi[..., 0], roi[..., 1], roi[..., 2]
        red = (r >= 180) & ((r - g) >= 80) & ((r - b) >= 50)
        cand = np.where(red.sum(axis=1) >= 15)[0]
        if cand.size == 0:
            return False
        groups: list[tuple[int, int]] = []
        start = prev = int(cand[0])
        for v in cand[1:]:
            v = int(v)
            if v - prev > 2:
                groups.append((start, prev))
                start = v
            prev = v
        groups.append((start, prev))
        for gs, ge in groups:
            if ge - gs + 1 > 8:
                continue
            _ys, xs = np.nonzero(red[gs:ge + 1])
            bw = int(xs.max() - xs.min() + 1)
            # 实测评论 tab 红线宽 58px；关注按钮边缘等零碎红段宽约 17px
            if 30 <= bw <= int(w * 0.06):
                return True
        return False

    @staticmethod
    def _is_profile_back_pos(pos: Optional[tuple[int, int]], w: int, h: int) -> bool:
        """个人主页左上角返回箭头位置（评论/视频界面同区域检测到的是更靠左上的抖音 logo）。"""
        if not pos:
            return False
        x, y = pos
        return w * 0.06 <= x <= w * 0.085 and h * 0.02 <= y <= h * 0.04

    def _has_dm_panel_signature(self, arr: np.ndarray) -> bool:
        """私信聊天面板的组合特征：左上角返回箭头 + 右上角标题栏 X。

        评论区底部「留下你的精彩评论吧」与私信输入条像素几乎相同，不能只凭
        输入条判 dm；实测私信面板 X 在 y≈0.087h，而评论区/主页/feed 右上角
        亮块（图钉/评论关闭 X）在 y≈0.022~0.029h，组合两点可稳定区分。
        """
        h, w = arr.shape[:2]
        back = self._detect_profile_back_arr(arr)
        if not self._is_profile_back_pos(back, w, h):
            return False
        close_x = self._detect_dm_close_x_arr(arr)
        return close_x is not None and 0.06 * h <= close_x[1] <= 0.14 * h

    def _has_profile_action_pair_arr(self, arr: np.ndarray) -> bool:
        """识别主页可用区域内的「红色关注 + 灰色私信」按钮对。"""
        h, w = arr.shape[:2]
        right = self._profile_area_right(arr)
        x0, y0, x1, y1 = int(right * 0.55), int(h * 0.06), right, int(h * 0.26)
        if x1 <= x0 or y1 <= y0:
            return False
        sub = arr[y0:y1, x0:x1].astype(np.int16)
        r, g, b = sub[..., 0], sub[..., 1], sub[..., 2]
        mx = np.maximum(np.maximum(r, g), b)
        mn = np.minimum(np.minimum(r, g), b)
        v = (r + g + b) / 3.0
        red_mask = (r > 150) & ((r - g) > 50) & ((r - b) > 30)
        gray_mask = ((v >= 70) & (v <= 180) & ((mx - mn) <= 22) & ((b - r) <= 20))
        from scipy import ndimage
        min_area = max(300, int(w * h * 0.00025))

        def boxes(mask: np.ndarray) -> list[tuple[int, int, int, int]]:
            labels, num = ndimage.label(mask)
            counts = np.bincount(labels.ravel())
            out: list[tuple[int, int, int, int]] = []
            for lb, sl in enumerate(ndimage.find_objects(labels), 1):
                if sl is None or counts[lb] < min_area:
                    continue
                ys, xs = sl
                bw, bh = xs.stop - xs.start, ys.stop - ys.start
                out.append(((xs.start + xs.stop) // 2, (ys.start + ys.stop) // 2, bw, bh))
            return out

        reds = [
            bx for bx in boxes(red_mask)
            if w * 0.04 <= bx[2] <= w * 0.18 and h * 0.02 <= bx[3] <= h * 0.09
        ]
        grays = [
            bx for bx in boxes(gray_mask)
            if w * 0.04 <= bx[2] <= w * 0.20 and h * 0.03 <= bx[3] <= h * 0.09
        ]
        return any(
            gx > rx and abs(gy - ry) <= h * 0.05
            for rx, ry, _, _ in reds
            for gx, gy, _, _ in grays
        )

    def _classify_pixel_state_arr(self, arr: np.ndarray) -> Optional[str]:
        """按界面像素特征分类当前状态：comments / dm / dm_inbox / profile / None。

        互斥判断顺序：先「输入条 + 私信面板组合特征」（评论区不会出现返回箭头+
        标题栏 X，确定性最高），再评论区（红线+暗面板），再消息列表/主页；
        未命中返回 None 交回 VLM。
        """
        h, w = arr.shape[:2]
        input_pt, _ = self._detect_dm_input_send_arr(arr)
        if input_pt is not None and self._has_dm_panel_signature(arr):
            return S_DM
        # 评论面板底部也有同款灰色输入条（留下你的精彩评论吧），
        # 靠「评论 tab 红线 + 暗面板」排除后再看其他状态。
        if self._has_comments_tab(arr):
            return S_COMMENTS
        # 动态锚点：先找消息搜索条，确定主页可用区域，再判主页按钮对。
        # 「主页 + 消息列表」并排时属于复合布局，已进入私信列表流程，
        # 直接交由 _action_send_dm 定位/搜索目标会话，不再反复点主页私信按钮。
        inbox_bar = self._detect_dm_inbox_bar_arr(arr)
        split_inbox = (
            inbox_bar is not None
            and self._profile_area_right(arr) <= w - int(w * 0.05)
        )
        profile_pair = self._has_profile_action_pair_arr(arr)
        if split_inbox and profile_pair:
            return S_DM_INBOX
        if profile_pair:
            return S_PROFILE
        if split_inbox:
            return S_DM_INBOX
        # 单个灰色按钮可能是直播/游戏画面元素，必须与主页左上角返回箭头共存才判 profile
        has_profile_back = self._is_profile_back_pos(
            self._detect_profile_back_arr(arr), w, h
        )
        pdm = self._detect_profile_dm_button_arr(arr)
        if (pdm is not None
                and pdm[0] >= int(self._profile_area_right(arr) * 0.55)
                and has_profile_back):
            return S_PROFILE
        if has_profile_back:
            return S_PROFILE
        # 评论 tab 红线/暗面板未命中时，若成列头像 + 展开链接/底部输入条同时存在，
        # 直接判定 comments，避免无谓回退远端 VLM 造成从机长时间不动。
        crop = self._panel_arr(arr, "comment_panel")
        avatars = self._detect_comment_avatars_arr(crop)
        if len(avatars) >= 2:
            links = self._detect_comment_expand_links_arr(crop, avatars)
            if links or input_pt is not None:
                return S_COMMENTS
        return None

    def _looks_like_comments_panel(self, shot: str) -> bool:
        """判断截图是否为评论区面板（评论 tab 红线或头像列），用于排除输入框误判。"""
        try:
            with Image.open(shot) as img:
                arr = np.asarray(img.convert("RGB"))
        except Exception:
            return False
        if self._has_comments_tab(arr):
            return True
        h, w = arr.shape[:2]
        crop = self._panel_arr(arr, "comment_panel")
        return len(self._detect_comment_avatars_arr(crop)) >= 2

    def _classify_pixel_state(self, shot: str) -> Optional[str]:
        try:
            with Image.open(shot) as img:
                arr = np.asarray(img.convert("RGB"))
        except Exception:
            return None
        return self._classify_pixel_state_arr(arr)

    def _action_on_profile(self, shot: str, username: str) -> None:
        """profile：发完私信后应返回；否则点右上角私信按钮"""
        if self._after_send:
            self._set_step("已发送，返回评论面板...")
            back = self._detect_profile_back(shot)
            if back:
                bx, by = self.browser.douyin_screenshot_to_screen(*back)
                self._click(bx, by, "点击主页返回箭头")
            else:
                self.action.press_key("esc", description="私信后返回")
            self._after_send = False
            self._dm_expected = False
            self._pending_user = ""
            self._pending_uid = ""
            self._pending_uid_for = ""
            self._verify_state({S_COMMENTS}, "after_click", "返回评论区")
            self._reset_progress()
            return

        target = self._pending_user or username
        if not target:
            logger.info("主页无目标用户，返回评论面板")
            self.action.press_key("esc", description="无目标返回")
            self._wait("after_click")
            self._note_no_progress()
            return

        # 私信前主页身份校验：任一已开启的硬性条件不满足，直接跳过且不点击私信
        info: dict[str, Any] = {}
        if self._profile_filter_enabled():
            ok, reason, info = self._check_profile_identity(shot, target)
            if not ok:
                self._skip_by_profile_filter(target, reason)
                return

            # 第一个作品的发布日期校验：点开视频识别日期后返回主页再决定是否私信
            if self._video_date_rule_enabled():
                ok2, reason2, vinfo = self._check_first_video_date(
                    shot, target, info.get("works_count")
                )
                if vinfo.get("aborted"):
                    return
                if not ok2:
                    self._skip_by_profile_filter(target, reason2)
                    return
                if not vinfo.get("no_works") and not vinfo.get("no_video_found"):
                    # 已返回主页，重新截图供后续定位私信按钮
                    shot = self.browser.take_douyin_screenshot(
                        filename="dy_profile_after_video.png", quiet=True
                    )
                    if not shot:
                        self._note_no_progress()
                        return

        # 主页阶段先读抖音号，按 uid 精确判重（uid 不可用时回退昵称），命中则不点私信
        uid = self._read_profile_uid(shot)
        try:
            uid_hit = bool(uid) and is_douyin_uid_messaged_recently(
                uid, self.dedup_days, account=self.account or None,
            )
            if uid_hit or is_douyin_user_messaged_recently(
                target, self.dedup_days, account=self.account or None, uid=uid,
            ):
                reason = f"主页去重命中(uid={uid})" if uid_hit else "主页去重命中(昵称)"
                logger.info("用户「%s」%s，跳过私信", target, reason)
                self._flow_add(judgment=reason, result="已跳过（重复用户）")
                self._bump("duplicate_skipped")
                self._bump("total_skipped")
                self._add_decision(target, "skipped", reason)
                self._update_plan(target, "skipped", reason)
                self._update_click_event("failed", skip_reason=reason)
                self._mark_processed(target)
                self._after_send = True
                self._pending_user = ""
                self._pending_uid = ""
                self._pending_uid_for = ""
                self._reset_progress()
                return
        except Exception as e:
            logger.warning("主页去重查询失败(%s，按未发送继续): %s", target, e)

        self._set_step(f"主页：给「{target}」发送私信...")
        detected = self._locate_profile_dm_button(shot)
        if not detected:
            logger.warning("未找到私信按钮")
            self._note_no_progress()
            return
        sx, sy = detected
        x, y = self.browser.douyin_screenshot_to_screen(sx, sy)
        self._flow_add(button=f"私信按钮({sx},{sy})")
        self._click(x, y, "点击私信按钮")
        self._dm_expected = True
        self._pending_user = target
        self._from_inbox = False  # 从主页直接进入，会话天然属于当前用户
        self._verify_state({S_DM, S_DM_INBOX}, "after_private_msg", "打开私信面板")

    def _locate_profile_dm_button(self, shot: str) -> Optional[tuple[int, int]]:
        """动态定位主页「私信」按钮：像素检测优先，失败用动态 ROI 的 VLM 兜底。

        主页可用区域按消息搜索条等锚点实时收缩，并排消息面板打开时也一样适用。
        """
        detected = self._detect_profile_dm_button(shot)
        if detected:
            return detected
        try:
            with Image.open(shot) as img:
                arr = np.asarray(img.convert("RGB"))
            ih, iw = arr.shape[:2]
            bx0, by0, bx1, by1 = self._profile_top_action_bounds(arr)
            crop_ratio = (bx0 / iw, by0 / ih, bx1 / iw, by1 / ih)
        except Exception as e:
            logger.warning("主页按钮区域定位失败: %s", e)
            return None
        loc = self.vlm.find_douyin_element(
            shot, "个人主页右上角「关注」旁边的灰色「私信」按钮，不是顶部中间的搜索框",
            crop_ratio=crop_ratio,
        )
        if not loc.get("found") or not loc.get("center"):
            return None
        sx, sy = int(loc["center"][0]), int(loc["center"][1])
        if not (bx0 <= sx <= bx1 and by0 <= sy <= by1):
            logger.warning("私信按钮定位落在按钮区外(%d,%d)，忽略，不点击搜索框", sx, sy)
            return None
        return sx, sy

    def _profile_neutral_point(self, shot: str) -> Optional[tuple[int, int]]:
        """动态求主页标题栏的空白安全点：位于返回箭头与主页可用区右边界中间。

        用于移开光标/点击空白处关闭「举报账号/拉黑」弹出菜单，不会点到关注、
        私信、分享主页或「…」按钮；随消息面板开关导致的布局变化自动移动。
        """
        try:
            with Image.open(shot) as img:
                arr = np.asarray(img.convert("RGB"))
            h, w = arr.shape[:2]
            right = self._profile_area_right(arr)
            back = self._detect_profile_back_arr(arr)
            bx = back[0] if back else int(w * 0.07)
            dm_btn = self._detect_profile_dm_button_arr(arr)
            py = dm_btn[1] if dm_btn else int(h * 0.12)
            return (bx + right) // 2, py
        except Exception as e:
            logger.warning("主页空白安全点定位失败: %s", e)
            return None

    def _park_cursor_off_profile_actions(self, shot: str) -> Optional[tuple[int, int]]:
        """把光标移到主页按钮行空白处，避免悬停「…」弹出菜单挡住私信按钮。"""
        pt = self._profile_neutral_point(shot)
        if pt is None:
            return None
        sx, sy = self.browser.douyin_screenshot_to_screen(*pt)
        self.action.move_to(sx, sy, description="移开光标避免主页弹出菜单遮挡私信按钮")
        return pt

    def _has_profile_popup_menu(self, shot: str) -> bool:
        """检测主页「分享主页 …」弹出的「举报账号/拉黑」深色菜单。"""
        try:
            with Image.open(shot) as img:
                arr = np.asarray(img.convert("RGB"))
            ih, iw = arr.shape[:2]
            bx0, by0, _bx1, by1 = self._profile_top_action_bounds(arr)
            crop_ratio = (
                max(0.0, (bx0 - int(iw * 0.10)) / iw),
                by0 / ih,
                1.0,
                min(1.0, (by1 + int(ih * 0.35)) / ih),
            )
            res = self.vlm.find_douyin_element(
                shot, "深色悬浮菜单，里面有「举报账号」和「拉黑」两项（不是关注或私信按钮）",
                crop_ratio=crop_ratio,
            )
            return bool(res.get("found"))
        except Exception as e:
            logger.warning("主页弹出菜单检测失败: %s", e)
            return False

    def _try_direct_dm_by_reopen(
        self, shot: str, target: str,
    ) -> tuple[Optional[str], Optional[tuple[tuple[int, int], Optional[tuple[int, int]]]]]:
        """消息列表中没有目标会话时，关掉列表再点一次主页「私信」直达个人聊天。

        抖音电脑版实况：主页第一次点「私信」打开的是「消息」会话列表，目标
        用户可能不在列表里；关闭列表后再点一次主页「私信」，会直接进入该主页
        用户的个人私聊窗口。关闭面板后主页会撑满窗口，光标若停在原关闭 X 处
        会悬停「分享主页 …」弹出「举报账号/拉黑」菜单挡住私信按钮，因此立刻
        把光标移到动态空白安全点，必要时先关掉菜单再点私信。
        全程动态检测关闭 X 与私信按钮，不写死坐标或比例。
        返回 (最新截图, (输入框, 发送按钮))；未直达时输入框为 None。
        """
        if not self._pending_user or self.dry_run:
            return None, None
        try:
            with Image.open(shot) as img:
                arr = np.asarray(img.convert("RGB"))
        except Exception:
            return None, None
        # 仅当「主页 + 消息列表」并排、消息面板关闭 X 与主页私信按钮都可动态检出时尝试
        close = self._detect_dm_close_x_arr(arr)
        if close is None:
            return None, None
        if self._locate_profile_dm_button(shot) is None:
            return None, None
        self._set_step(f"消息列表未出现「{target}」：关闭列表，再次点击主页私信直达个人聊天...")
        cx, cy = self.browser.douyin_screenshot_to_screen(*close)
        self._click(cx, cy, "关闭消息列表")
        self._park_cursor_off_profile_actions(shot)
        self._wait("after_click")
        profile_shot = self.browser.take_douyin_screenshot(
            filename="dy_profile_reopen.png", quiet=True,
        )
        if not profile_shot:
            return None, None
        # 像素先判按钮；未命中时先排查看不见的弹出菜单，防止 VLM 误点「举报/拉黑」
        dm_btn = self._detect_profile_dm_button(profile_shot)
        if dm_btn is None:
            if self._has_profile_popup_menu(profile_shot):
                logger.warning("主页「…」弹出菜单遮挡私信按钮，点击空白处关闭后重试")
                neutral = self._profile_neutral_point(profile_shot)
                if neutral is not None:
                    nx, ny = self.browser.douyin_screenshot_to_screen(*neutral)
                    self._click(nx, ny, "点击主页空白处关闭弹出菜单")
                    self._park_cursor_off_profile_actions(profile_shot)
                    self._wait("after_click")
                    fresh = self.browser.take_douyin_screenshot(
                        filename="dy_profile_menu_closed.png", quiet=True,
                    )
                    if fresh:
                        profile_shot = fresh
            dm_btn = self._locate_profile_dm_button(profile_shot)
        if dm_btn is None:
            logger.warning("关闭消息列表后未检出主页私信按钮，回退消息列表流程")
            return profile_shot, None
        bx, by = self.browser.douyin_screenshot_to_screen(*dm_btn)
        self._flow_add(
            button=f"二次私信按钮({dm_btn[0]},{dm_btn[1]})",
            judgment="关闭消息列表后再次点击主页私信",
        )
        self._click(bx, by, "再次点击主页私信按钮")
        self._park_cursor_off_profile_actions(profile_shot)
        self._wait("after_click")
        dm_shot = self.browser.take_douyin_screenshot(
            filename="dy_dm_reopen.png", quiet=True,
        )
        if not dm_shot:
            return profile_shot, None
        input_pt, send_pt = self._detect_dm_input_send(dm_shot)
        if input_pt is not None:
            logger.info("二次点击主页私信直达「%s」个人聊天，跳过消息列表搜索", target)
            self._flow_add(judgment="二次点击私信直达个人聊天")
            return dm_shot, (input_pt, send_pt)
        logger.info("二次点击私信仍打开消息列表，回退列表定位/搜索")
        return dm_shot, None

    @staticmethod
    def _effective_common_run(a: str, b: str) -> bool:
        """原始昵称中存在「有效连续公共片段」才认为文本相关。

        要求片段包含汉字/字母/数字，避免仅靠 ✨✨✨✨、★★★ 这类通用符号撞名；
        4 字符含 1 个有效字，或 3 字符含 2 个有效字即认为有效。
        """
        sa, sb = (a or "").casefold(), (b or "").casefold()
        if not sa or not sb:
            return False
        prev = [0] * (len(sb) + 1)
        best, end = 0, 0
        for ca in sa:
            curr = [0] * (len(sb) + 1)
            for j, cb in enumerate(sb, 1):
                if ca == cb:
                    curr[j] = prev[j - 1] + 1
                    if curr[j] > best:
                        best, end = curr[j], j
            prev = curr
        if best < 3:
            return False
        seg = sb[end - best:end]
        alnum = sum(1 for ch in seg if ch.isalnum())
        return (best >= 4 and alnum >= 1) or (best >= 3 and alnum >= 2)

    @staticmethod
    def _panel_name_matches_target(actual: str, target: str) -> bool:
        """面板昵称匹配：兼容归一化、模糊噪音、省略号截断与含符号的有效连续片段。"""
        if douyin_usernames_match(actual, target):
            return True
        clean = actual.rstrip(".…~～ ")
        if len(clean) >= 4 and (target.startswith(clean) or clean.startswith(target)):
            return True
        return DouyinWorker._effective_common_run(actual, target)

    def _pending_avatar_matches(self, shot: str) -> bool:
        """用目标评论头像与私信会话/面板头像做缩略图像素比对，兜底纯符号昵称。"""
        sig = self._pending_avatar_sig
        if sig is None or float(sig.std()) <= 8:
            return False
        try:
            with Image.open(shot) as img:
                arr = np.asarray(img.convert("RGB"))
            h, w = arr.shape[:2]
            bar = self._detect_dm_inbox_bar_arr(arr)
            candidates = [(int(w * 0.735), int(h * 0.06))]
            if bar is not None:
                candidates.append((bar[0] + int(w * 0.012), bar[3] + int(h * 0.050)))
            for cx, cy in candidates:
                cand = self._avatar_signature(arr, cx, cy)
                if float(cand.std()) > 8 and float(np.abs(cand - sig).mean()) <= 22:
                    return True
        except Exception as e:
            logger.warning("私信对象头像比对失败: %s", e)
        return False

    def _verify_dm_recipient(
        self, shot: str, target: str, allow_unknown: bool = True,
    ) -> tuple[bool, str]:
        """发送前核对私信面板顶部昵称是否为目标用户。

        从消息列表点进会话时，会话行已按昵称定位；这里只拦截「明确读到不同昵称」
        的错会话，避免截断或 VLM 偶发读不到昵称造成误拦。
        """
        if not target or self.dry_run:
            return True, ""
        try:
            crop_path, _, _ = self._crop(shot, (0.70, 0.0, 1.0, 0.14))
            result = self.vlm.detect_douyin_state(crop_path)
        except Exception as e:
            logger.warning("校验私信对象异常(%s)，会话行已按昵称定位，放行", e)
            return True, ""
        if not isinstance(result, dict) or "error" in result:
            logger.warning("校验私信对象识别失败，会话行已按昵称定位，放行: %s", result)
            return True, ""
        actual = str(result.get("username", "") or "").strip()
        if not actual or actual.isdigit():
            logger.info("校验私信对象：未读到可比对昵称（面板=%s），会话行已按昵称定位，放行", actual)
            return True, actual
        ok = self._panel_name_matches_target(actual, target)
        if not ok and self._pending_avatar_matches(shot):
            logger.info(
                "私信对象文本不一致但头像匹配（面板=%s，目标=%s），按同一用户放行",
                actual, target,
            )
            ok = True
        if not ok:
            logger.error("私信对象不匹配：面板为「%s」，目标为「%s」，放弃发送", actual, target)
        return ok, actual

    def _action_send_dm(self, shot: str, username: str) -> None:
        """dm：在私信侧边栏输入并发送消息"""
        target = self._pending_user or username or "未知用户"
        panel_user = ""  # 校验读到的面板昵称（直接进 dm 时不校验，保持为空）
        # 优先用点头像时生成的话术；中途接手（无点击上下文）时现生成一份
        text = self._pending_message
        if not text:
            text, template_name = self._next_message(target, "", "")
            self._pending_message = text
            self._pending_template_name = template_name
        self._set_step(f"私信面板：向「{target}」发送「{text}」...")

        # 1. 定位输入框与发送按钮：优先像素检测，失败回退 VLM
        input_pt, send_pt = self._detect_dm_input_send(shot)
        dm_ratio = self._shot_panel_ratio(shot, "dm_panel")
        # 主页点私信后先弹出「消息」列表且目标不在首位时，关列表再点一次主页私信，
        # 抖音会直达该主页用户的个人聊天；成功则跳过后面的会话搜索/滚动流程。
        if input_pt is None and self._detect_dm_inbox(shot) is not None:
            reopen_shot, direct = self._try_direct_dm_by_reopen(shot, target)
            if direct is not None:
                shot = reopen_shot
                input_pt, send_pt = direct
                dm_ratio = self._shot_panel_ratio(shot, "dm_panel")
                self._from_inbox = False
            elif reopen_shot is not None:
                shot = reopen_shot
                input_pt, send_pt = self._detect_dm_input_send(shot)
                dm_ratio = self._shot_panel_ratio(shot, "dm_panel")
                if input_pt is None and self._detect_dm_inbox(shot) is None:
                    logger.warning("关闭消息列表后界面无法识别，下轮重新判定")
                    self._note_no_progress()
                    return
        if input_pt is None:
            # 新会话：点「私信」后打开的是「消息」会话列表面板。该列表异步加载，
            # 目标用户约 1s 后才刷新到第一行——必须等它出现再点，否则会误点上一次的
            # 旧会话，造成「主页是 A、私信却是 B」的错位（提速后此竞态会暴露）。
            inbox_pt = self._detect_dm_inbox(shot)
            if inbox_pt is not None:
                settle = float(self.wait.get("inbox_settle", 2.2) or 0.0)
                # 不再盲点第一行：先让 VLM 在消息列表里认出目标用户的会话行，
                # 认准了再点；目标未加载出来时不点任何会话，下轮重试避免发错人。
                target_pt = None
                if settle > 0:
                    self._set_step(f"消息列表：定位「{target}」的会话行...")
                    # 裁剪掉顶部标题与搜索框，只给 VLM 看会话行区域，
                    # 避免它反复把搜索框当成目标会话（实测 y≈280）。
                    try:
                        with Image.open(shot) as _img:
                            shot_h = _img.height
                        list_top = max(0.0, (inbox_pt[1] - 100) / max(1, shot_h))
                    except Exception:
                        list_top = 0.16
                    list_crop = (0.75, list_top, 1.0, 0.98)
                    cur_shot = shot

                    def _poll_conversation(
                        start_shot: str, wait_seconds: float,
                    ) -> tuple[Optional[tuple[int, int]], str]:
                        deadline = time.monotonic() + wait_seconds
                        while True:
                            loc = self.vlm.find_douyin_conversation(
                                start_shot, target, crop_ratio=list_crop,
                            )
                            center = loc.get("center") if isinstance(loc, dict) else None
                            if (isinstance(loc, dict) and loc.get("found")
                                    and isinstance(center, (list, tuple)) and len(center) == 2):
                                try:
                                    cand = (int(center[0]), int(center[1]))
                                    # 行区域校验：会话只可能出现在检测到的首行及下方，
                                    # 拦住 VLM 把搜索栏/空白区当成会话行（实测误报 y=404）。
                                    if (cand[1] >= inbox_pt[1] - 40
                                            and cand[0] >= inbox_pt[0] - 120):
                                        return cand, start_shot
                                    logger.warning(
                                        "VLM 会话坐标 (%d,%d) 不在消息列表行区域(首行=%s)，继续等待",
                                        cand[0], cand[1], inbox_pt,
                                    )
                                except (TypeError, ValueError):
                                    pass
                            if time.monotonic() >= deadline:
                                return None, start_shot
                            time.sleep(0.4)
                            fresh_shot = self.browser.take_douyin_screenshot(
                                filename="dy_inbox_wait.png", quiet=True,
                            )
                            if fresh_shot:
                                start_shot = fresh_shot

                    # 1) 先在可见会话列表等目标异步刷新
                    target_pt, cur_shot = _poll_conversation(cur_shot, max(settle * 2, 3.0))

                    # 2) 仍找不到：用消息列表搜索框按昵称精确搜索历史会话
                    if target_pt is None:
                        with Image.open(cur_shot) as _img:
                            search_pt = self._detect_dm_inbox_search_arr(
                                np.asarray(_img.convert("RGB"))
                            )
                        if search_pt is not None:
                            self._set_step(f"消息列表：搜索「{target}」...")
                            sx, sy = self.browser.douyin_screenshot_to_screen(*search_pt)
                            self._click(sx, sy, "点击消息列表搜索框")
                            if self.action.type_chinese(target, description=f"搜索会话-{target}"):
                                time.sleep(0.6)
                                fresh_shot = self.browser.take_douyin_screenshot(
                                    filename="dy_inbox_search.png", quiet=True,
                                )
                                if fresh_shot:
                                    cur_shot = fresh_shot
                                target_pt, cur_shot = _poll_conversation(
                                    cur_shot, max(settle, 1.5)
                                )
                            if target_pt is None:
                                self._clear_inbox_search(cur_shot, search_pt)

                    # 3) 搜索框不可用或仍无结果：向下滚动消息列表最多 3 页，绝不盲点第一行
                    for page in range(3):
                        if target_pt is not None:
                            break
                        self._set_step(
                            f"消息列表：向下滚动查找「{target}」({page + 1}/3)..."
                        )
                        try:
                            with Image.open(cur_shot) as img:
                                iw, ih = img.size
                            sx, sy = self.browser.douyin_screenshot_to_screen(
                                int(iw * 0.88), int(ih * 0.55)
                            )
                            self.action.scroll(
                                -3, x=sx, y=sy,
                                description="消息列表向下滚动查找目标会话",
                            )
                        except Exception as e:
                            logger.warning("消息列表滚动失败: %s", e)
                            break
                        time.sleep(0.5)
                        fresh_shot = self.browser.take_douyin_screenshot(
                            filename="dy_inbox_scroll.png", quiet=True,
                        )
                        if fresh_shot:
                            cur_shot = fresh_shot
                        target_pt, cur_shot = _poll_conversation(
                            cur_shot, max(settle, 1.5)
                        )
                    if target_pt is None:
                        self._inbox_locate_failures += 1
                        logger.warning(
                            "消息列表未识别出「%s」的会话，不盲点第一行（连续失败 %d 次）",
                            target, self._inbox_locate_failures,
                        )
                        if self._inbox_locate_failures >= 2:
                            reason = "消息列表未定位到目标会话"
                            self._flow_add(
                                judgment="消息列表连续 2 次未识别到目标会话，不盲点第一行",
                                result="跳过",
                            )
                            self._bump("failed_skipped")
                            self._bump("total_skipped")
                            self._add_decision(target, "skipped", reason)
                            self._update_plan(target, "failed", reason)
                            self._update_click_event("failed", skip_reason=reason)
                            self._mark_processed(target)
                            self._inbox_locate_failures = 0
                            self._from_inbox = False
                            self._after_send = True  # 走关面板→回主页→回评论区流程
                            self._pending_user = ""
                            self._reset_progress()
                        else:
                            self._note_no_progress()
                        return
                else:
                    # 显式关闭 inbox_settle（如测试/干跑）时保留旧的首行点击行为
                    target_pt = inbox_pt
                self._inbox_locate_failures = 0
                self._set_step(f"消息列表：打开与「{target}」的会话...")
                ix, iy = self.browser.douyin_screenshot_to_screen(*target_pt)
                self._flow_add(
                    button=f"会话行「{target}」({target_pt[0]},{target_pt[1]})",
                    judgment="消息列表按昵称定位会话成功",
                )
                self._click(ix, iy, "点击目标用户会话")
                self._from_inbox = True  # 这条路径仍校验昵称，作为最后一道防线
                self._verify_state({S_DM}, "after_click", "打开会话")
                return
            inp = self.vlm.find_douyin_element(
                shot, "私信面板底部的发送消息输入框",
                crop_ratio=dm_ratio,
            )
            if not inp.get("found") or not inp.get("center"):
                logger.warning("未找到私信输入框")
                self._note_no_progress()
                return
            input_pt = (int(inp["center"][0]), int(inp["center"][1]))
        if send_pt is None:
            send = self.vlm.find_douyin_element(
                shot, "私信输入框右侧的发送按钮（向上箭头图标）",
                crop_ratio=dm_ratio,
            )
            if send.get("found") and send.get("center"):
                send_pt = (int(send["center"][0]), int(send["center"][1]))

        # 1.5 发送前核对会话对象：仅当会话是从「消息列表」点进来时才需要。
        # 从主页直接打开的 dm 天然属于当前主页用户，且面板显示抖音号（数字）——
        # 与评论昵称无法匹配，若校验会误拦大量正确会话（表现为"已私聊但没发你好"）。
        if self._from_inbox:
            ok, panel_user = self._verify_dm_recipient(shot, target, allow_unknown=False)
            if not ok:
                reason = f"会话对象不匹配(面板={panel_user})"
                self._flow_add(judgment=reason, result="未发送（对象不匹配）")
                self._bump("mismatch_skipped")
                self._bump("failed_skipped")
                self._bump("total_skipped")
                self._add_decision(target, "skipped", reason)
                self._update_plan(target, "failed", reason)
                self._update_click_event("failed", skip_reason=reason)
                self._mark_processed(target)
                self._from_inbox = False
                self._after_send = True  # 借用返回流程：关面板→回主页→回评论区
                self._pending_user = ""
                self._reset_progress()
                return
            self._flow_add(judgment=f"发送前对象校验通过（面板={panel_user or '未读到昵称，放行'}）")
        self._from_inbox = False

        # 发送前最后一道去重：防止状态误判/缓存 pending_user 重复进入同一会话
        if self._is_processed(target):
            reason = "发送前内存去重命中"
            logger.info("用户「%s」%s，跳过发送", target, reason)
            self._flow_add(result="已跳过（重复用户）")
            self._bump("duplicate_skipped")
            self._bump("total_skipped")
            self._add_decision(target, "skipped", reason)
            self._update_plan(target, "skipped", reason)
            self._after_send = True
            self._pending_user = ""
            self._reset_progress()
            return
        try:
            if is_douyin_user_messaged_recently(
                target, self.dedup_days, account=self.account or None,
                uid=self._pending_uid,
            ):
                reason = "发送前数据库去重命中"
                logger.info("用户「%s」%s，跳过发送", target, reason)
                self._flow_add(result="已跳过（重复用户）")
                self._bump("duplicate_skipped")
                self._bump("total_skipped")
                self._add_decision(target, "skipped", reason)
                self._update_plan(target, "skipped", reason)
                self._update_click_event("failed", skip_reason=reason)
                self._mark_processed(target)
                self._after_send = True
                self._pending_user = ""
                self._reset_progress()
                return
        except Exception as e:
            logger.warning("发送前去重查询失败(%s，按未发送处理): %s", target, e)

        x, y = self.browser.douyin_screenshot_to_screen(*input_pt)
        self._click(x, y, "点击私信输入框")
        time.sleep(0.2)

        # 2. 输入消息（中文走剪贴板粘贴）
        if not self.action.type_chinese(text, description=f"输入私信-{text}"):
            logger.warning("输入私信失败")
            self._flow_add(result="输入失败")
            self._bump("failed_skipped")
            self._bump("total_skipped")
            self._add_decision(target, "skipped", "输入失败")
            self._update_plan(target, "failed", "输入失败")
            self._update_click_event("failed", skip_reason="输入失败")
            self._after_send = True
            return
        time.sleep(0.2)

        # 3. 点发送按钮（找不到则回车发送）
        if send_pt:
            ex, ey = self.browser.douyin_screenshot_to_screen(*send_pt)
            self._flow_add(button=f"发送按钮({send_pt[0]},{send_pt[1]})")
            self._click(ex, ey, "点击发送按钮")
        else:
            self._flow_add(button="回车发送")
            self.action.press_key("enter", description="回车发送私信")

        # 3.5 发送结果校验：蓝色气泡左侧出现红色感叹号 = 发送失败/被拦截
        # （未互关用户触发抖音「只能发送一条文字消息」限制时也会显示该标志）
        self._wait("after_send")
        failed = False
        check_shot = self.browser.take_douyin_screenshot(
            filename="dy_dm_send_check.png", quiet=True,
        )
        if check_shot:
            try:
                with Image.open(check_shot) as img:
                    check_arr = np.asarray(img.convert("RGB"))
                failed = self._detect_dm_send_failure_arr(check_arr)
            except Exception as e:
                logger.warning("发送失败标志检测异常，按已发送处理: %s", e)
        if failed:
            reason = "私信发送失败(红色感叹号/对方未接收)"
            logger.warning("用户「%s」%s，不计入已发送", target, reason)
            self._flow_add(judgment="发送后检测：蓝色气泡左侧红色感叹号", result="发送失败")
            self._bump("failed_skipped")
            self._bump("total_skipped")
            self._add_decision(target, "skipped", reason)
            self._update_plan(target, "failed", reason)
            self._update_click_event("failed", skip_reason=reason)
            self._mark_processed(target)
            if panel_user:
                self._mark_processed(panel_user)
            self._pending_user = ""
            self._after_send = True  # 走关面板→回主页→回评论区流程
            self._reset_progress()
            return

        # 4. 记录 + 去重集合 + 统计
        # 记录名优先用面板读到的真实昵称（评论识别的变体不准），便于后续去重与核对
        record_name = panel_user or target
        self._record_message(record_name, text, panel_username=panel_user)
        self._flow_add(judgment="发送后无红色感叹号", result="已发送")
        self._mark_processed(target)
        if panel_user:
            self._mark_processed(panel_user)
        self._bump("total_applied")
        self._add_decision(target, "applied", message=text)
        self._update_plan(target, "applied", message=text)
        self._pending_user = target
        self._after_send = True
        self._reset_progress()

    def _action_close_dm(self, shot: str) -> None:
        """已发送：点击私信面板右上角 X 关闭面板，回到个人主页"""
        self._set_step("已发送，关闭私信面板...")
        self._dm_expected = False
        pos = self._detect_dm_close_x(shot)
        if pos is None:
            # 不盲点固定比例：交给 VLM 在右上角识别关闭按钮
            loc = self.vlm.find_douyin_element(
                shot,
                "私信面板右上角的关闭 X 按钮（不是头像、不是搜索图标）",
                crop_ratio=(0.90, 0.0, 1.0, 0.15),
            )
            if loc.get("found") and loc.get("center"):
                sx, sy = int(loc["center"][0]), int(loc["center"][1])
                try:
                    with Image.open(shot) as img:
                        w, h = img.size
                    if sx >= w * 0.90 and 0.06 * h <= sy <= 0.14 * h:
                        pos = (sx, sy)
                except Exception:
                    pass
        if pos:
            cx, cy = self.browser.douyin_screenshot_to_screen(*pos)
            self._click(cx, cy, "关闭私信面板")
        else:
            self.action.press_key("esc", description="关闭私信面板")
        self._verify_state({S_PROFILE}, "after_click", "关闭私信面板")
        self._reset_progress()

    # ----------------- dry_run 模拟状态机 -----------------

    def _run_dry_iteration(self, iteration: int) -> None:
        """dry_run：模拟状态机推进（无真实点击时界面状态不变），走相同决策代码路径"""
        phases = [
            ("视频界面：打开评论区", lambda: self.action.click(100, 100, description="DRY-打开评论区")),
            ("评论面板：识别评论用户", lambda: None),
            ("点击用户头像进入主页", lambda: self.action.click(110, 110, description="DRY-点头像")),
            ("主页：点击私信按钮", lambda: self.action.click(120, 120, description="DRY-点私信")),
            ("私信面板：输入并发送", self._dry_send),
        ]
        idx = self._dry_phase % len(phases)
        step, fn = phases[idx]
        self._set_step(f"[模拟] {step}")
        fn()
        self._dry_phase += 1

        if idx == 1:
            # 模拟识别出一批评论用户（排除已处理）
            names = [f"测试用户{n}" for n in range(1, 6)]
            fresh = [n for n in names if not self._is_processed(n)]
            self._bump("total_scanned", 5)
            self._set_plan(fresh[:10])
            if fresh:
                self._pending_user = fresh[0]
        if idx == 2:
            self._bump("clicked_count")
        if idx == 4:
            self.action.wait(0.2, description="DRY-发送后等待")

    def _dry_send(self) -> None:
        target = self._pending_user or f"测试用户{self._dry_user_idx + 1}"
        text, _ = self._next_message(target, "", "")
        self.action.click(130, 130, description="DRY-点输入框")
        self.action.type_chinese(text, description=f"DRY-输入私信-{text}")
        self.action.click(140, 140, description="DRY-点发送")
        # dry_run 不写数据库，仅更新内存统计
        self._mark_processed(target)
        self._bump("total_applied")
        self._add_decision(target, "applied", message=text)
        self._update_plan(target, "applied", message=text)
        self._dry_user_idx += 1
        self._pending_user = ""
        self._reset_progress()

    # ----------------- 工具 -----------------

    def _click(self, x: int, y: int, desc: str) -> None:
        if not self.dry_run:
            self.browser.bring_douyin_to_front(throttle=self.front_throttle)
        j = self.click_jitter
        cx = x + (random.randint(-j, j) if j > 0 else 0)
        cy = y + (random.randint(-j, j) if j > 0 else 0)
        self.action.click(cx, cy, description=desc, pre_delay=self.click_delay)

    def _wait(self, key: str) -> None:
        seconds = float(self.wait.get(key, 1.0))
        if not self.dry_run:
            time.sleep(seconds)
        else:
            self.action.wait(min(0.3, seconds), description=f"等待-{key}")

    def _wait_for(self, expected: set[str], timeout_key: str, label: str) -> bool:
        """点击后轮询截图，直到像素分类命中 expected 之一（或超时）。

        timeout_key 对应 self.wait 的时长（作为最长等待时间）。界面一切换完成就继续，
        比固定 sleep 更快；测试中 wait 全为 0 或干跑模式直接返回，不截图。
        """
        timeout = float(self.wait.get(timeout_key, 0.0))
        if self.dry_run or timeout <= 0:
            return False
        start = time.monotonic()
        deadline = start + timeout
        while True:
            shot = self.browser.take_douyin_screenshot(filename="dy_wait.png", quiet=True)
            if not shot:
                return False
            st: Optional[str] = None
            try:
                with Image.open(shot) as img:
                    arr = np.asarray(img.convert("RGB"))
                st = self._classify_pixel_state_arr(arr)
                # 主页进入后仍可能处于骨架屏/加载中（私信按钮尚未渲染）：等到按钮出现再继续
                if (st == S_PROFILE and not self._after_send
                        and self._detect_profile_dm_button_arr(arr) is None):
                    st = None
            except Exception:
                st = None
            if st in expected:
                logger.info("界面切换完成: %s（%s，%.2fs）", st, label, time.monotonic() - start)
                return True
            if time.monotonic() >= deadline:
                logger.warning("等待界面切换到 %s 超时(%.1fs, %s)", sorted(expected), timeout, label)
                return False
            time.sleep(0.04)

    @staticmethod
    def _noise_baseline(values: np.ndarray) -> float:
        """按当前分布的中位数 + 绝对偏差(MAD)求显著性基线，随画面自适应。"""
        med = float(np.median(values))
        mad = float(np.median(np.abs(values - med)))
        return med + mad * 3.0

    @staticmethod
    def _comments_tab_red_bounds(
        arr: np.ndarray,
    ) -> Optional[tuple[int, int, int, int]]:
        """检测顶部「评论」tab 选中红线，返回 (minx, miny, maxx, maxy)。

        红色显著性相对顶部区域自身分布推导，不写死 RGB；只取细长水平红条，
        排除「关注」按钮等大块红色。
        """
        from scipy import ndimage

        h, w = arr.shape[:2]
        x0, x1 = int(w * 0.60), int(w * 0.96)
        y0, y1 = int(h * 0.01), int(h * 0.22)
        sub = arr[y0:y1, x0:x1].astype(np.int16)
        red_diff = sub[:, :, 0] - np.maximum(sub[:, :, 1], sub[:, :, 2])
        med = float(np.median(red_diff))
        mad = max(float(np.median(np.abs(red_diff - med))), 1.0)
        thr = med + max(mad * 3.0, (float(red_diff.max()) - med) * 0.30)
        mask = red_diff >= thr
        if not mask.any():
            return None
        labels, num = ndimage.label(mask, structure=np.ones((3, 3), dtype=int))
        if num == 0:
            return None
        best: Optional[tuple[float, int, int, int, int]] = None  # (宽高比, minx, miny, maxx, maxy)
        for lb, sl in enumerate(ndimage.find_objects(labels), 1):
            if sl is None:
                continue
            ys, xs = sl
            bw, bh = xs.stop - xs.start, ys.stop - ys.start
            # 评论 tab 是细下划线：高度相对搜索区很小，排除「关注」等厚红按钮
            if (bw < bh * 3 or bw < (x1 - x0) * 0.03
                    or bh > (y1 - y0) * 0.03):
                continue
            box = (
                x0 + xs.start, y0 + ys.start, x0 + xs.stop - 1, y0 + ys.stop - 1,
            )
            aspect = bw / max(1, bh)  # 红线细长、关注按钮较厚，按细长度选
            if best is None or aspect > best[0]:
                best = (aspect, *box)
        return best[1:] if best else None

    def _right_panel_left_x(self, arr: np.ndarray) -> Optional[int]:
        """动态定位右侧评论/私信面板左边界。

        评论页优先用顶部「评论」tab 红线作锚点（视频右边缘的亮度跃降更强，
        会把左列作者头像裁进来）；无红线时再用灰条锚点与列亮度跃降交叉验证。
        """
        h, w = arr.shape[:2]
        red = self._comments_tab_red_bounds(arr)
        if red is not None:
            minx, _miny, maxx, _maxy = red
            return max(0, int(minx - (maxx - minx) * 0.35))
        drop_x = self._sustained_panel_edge(arr)
        bar = self._detect_dm_inbox_bar_arr(arr)
        bar_x: Optional[int] = None
        bw = 0
        if bar is not None:
            minx, miny, maxx, maxy = bar
            bw, bh = maxx - minx + 1, maxy - miny + 1
            bar_x = max(int(w * 0.40), minx - bh)
        if bar_x is not None and (drop_x is None or abs(bar_x - drop_x) <= bw):
            return bar_x
        return drop_x if drop_x is not None else bar_x

    def _panel_crop_ratio(
        self, arr: np.ndarray, key: str = "comment_panel",
    ) -> tuple[float, float, float, float]:
        """返回评论/私信面板的动态裁剪比例；找不到明确边界才用默认比例兜底。"""
        h, w = arr.shape[:2]
        left_x = self._right_panel_left_x(arr)
        if left_x is not None and left_x < int(w * 0.85):
            return (left_x / w, 0.0, 1.0, 1.0)
        return tuple(self.crop[key])

    def _panel_arr(
        self, arr: np.ndarray, key: str = "comment_panel",
    ) -> np.ndarray:
        """按动态面板左边界裁剪 numpy 图像。"""
        left = int(arr.shape[1] * self._panel_crop_ratio(arr, key)[0])
        return arr[:, left:]

    def _shot_panel_ratio(
        self, shot: str, key: str = "comment_panel",
    ) -> tuple[float, float, float, float]:
        """从截图路径计算动态面板裁剪比例，异常时回退默认比例。"""
        try:
            with Image.open(shot) as img:
                arr = np.asarray(img.convert("RGB"))
            return self._panel_crop_ratio(arr, key)
        except Exception:
            return tuple(self.crop[key])

    def _crop_right_panel(
        self, screenshot: str, key: str = "comment_panel",
    ) -> tuple[str, int, int]:
        """按动态面板左边界裁剪评论/私信区域，返回 (路径, x偏移, y偏移)。"""
        try:
            with Image.open(screenshot) as img:
                arr = np.asarray(img.convert("RGB"))
            ratio = self._panel_crop_ratio(arr, key)
        except Exception:
            ratio = tuple(self.crop[key])
        return self._crop(screenshot, ratio)

    def _crop(self, screenshot: str, ratio: tuple[float, float, float, float]) -> tuple[str, int, int]:
        """裁剪截图区域，返回 (裁剪图路径, x偏移, y偏移)"""
        from PIL import Image

        img = Image.open(screenshot)
        w, h = img.size
        box = (
            int(w * ratio[0]), int(h * ratio[1]),
            int(w * ratio[2]), int(h * ratio[3]),
        )
        cropped = img.crop(box)
        path = str(screenshot).replace(".png", "_region.png")
        cropped.save(path)
        return path, box[0], box[1]

    def _scroll_feed_to_next_video(self) -> None:
        """按当前窗口矩形在视频流区域下滑到下一条视频（无写死屏幕坐标）。"""
        if not self.dry_run:
            self.browser.bring_douyin_to_front(throttle=self.front_throttle)
        rect = self.browser.get_douyin_window_rect()
        if rect:
            cx = rect[0] + int((rect[2] - rect[0]) * 0.45)
            cy = rect[1] + int((rect[3] - rect[1]) * 0.50)
            self.action.move_to(cx, cy, description="移到视频流准备切换")
        else:
            logger.warning("未取到抖音窗口位置，按当前鼠标位置滚动切视频")
        self.action.scroll_down(
            clicks=max(1, int(self.next_video_scroll_clicks)),
            description="切换下一个视频",
        )
        self._wait("after_next_video")

    def _switch_to_next_video(self) -> None:
        """comments：本视频达到上限后，关闭评论 → 下滑视频流 → 重新打开评论。"""
        self._set_step(
            f"本视频已处理 {self._video_processed_count} 个用户，切换下一个视频..."
        )

        # 1. 关闭评论面板，回到视频流
        self.action.press_key("esc", description="关闭评论区准备切换视频")
        self._wait("after_click")

        # 2. 在视频流区域下滑到下一条视频
        self._scroll_feed_to_next_video()

        # 3. 重置本视频计数与评论缓存，再打开新视频的评论区
        self._video_index += 1
        self._video_processed_count = 0
        self._comments_cache = None
        self._last_expand = None
        self._expand_before_next_avatar = False
        self._inbox_locate_failures = 0
        self._pending_user = ""
        self._clear_pending_context()
        self._after_send = False
        self._dm_expected = False
        self._feed_back_to_profile = False
        self._from_inbox = False
        with self._lock:
            self._stats["video_index"] = self._video_index
            self._stats["videos_switched"] = int(self._stats.get("videos_switched", 0)) + 1
            self._stats["current_video_processed"] = 0
            self._plan = []

        fresh_shot = self.browser.take_douyin_screenshot(
            filename="dy_next_video.png", quiet=True,
        )
        if fresh_shot:
            self._action_open_comments(fresh_shot)
        else:
            self._note_no_progress()
        self._reset_progress()

    def _detect_comment_expand_links_arr(
        self, arr: np.ndarray,
        avatar_centers: Optional[list[tuple[int, int]]] = None,
    ) -> list[tuple[int, int]]:
        """像素检测评论面板里的「—— 展开N条回复 ∨ / 展开更多」链接，返回文字中心（裁剪图坐标）。

        所有搜索带、横线长度、文字区域、去重间距均以本图自标定头像直径 d
        为尺度单位推导（无量纲比例），不写死像素/屏幕比例阈值。
        """
        h, w = arr.shape[:2]
        gray = arr.mean(axis=2)
        lum_med = float(np.median(gray))
        lum_mad = max(float(np.median(np.abs(gray - lum_med))), 1.0)
        d = DouyinWorker._calibrate_avatar_diameter(
            DouyinWorker._near_square_blobs_arr(
                arr, 0, int(w * 0.42), int(h * 0.08), int(h * 0.97)
            )
        )
        has_avatar = bool(avatar_centers)
        if d is None:
            d = DouyinWorker._estimate_scale_from_text_height(
                arr, 0, int(w * 0.70), int(h * 0.04), int(h * 0.92)
            )
        if d is None:
            d = DouyinWorker._calibrate_diameter_from_heights(
                arr, 0, int(w * 0.42), int(h * 0.08), int(h * 0.97)
            )
        if d is None or d < 2:
            return []
        # 亮度上下限均由本图噪声与动态范围推导；无头像锚时排除整块高亮文字
        lum_hi = lum_med + max(lum_mad * 60, float(np.max(gray)) - float(np.min(gray)))
        mask = gray > lum_med + lum_mad
        if not has_avatar:
            mask &= gray <= lum_hi
        # 以头像列为锚：横线位于头像右侧 0.4d~4d 内，文字在其右侧 3d 内
        ax0 = min((ax for ax, _ay in (avatar_centers or [])), default=w * 0.12)
        lx0, lx1 = (
            max(0, int(ax0 + d * 0.2)),
            min(w, int(ax0 + d * 5.0)) if has_avatar else w,
        )
        y0, y1 = int(h * 0.04), int(h * 0.92)
        if lx1 <= lx0 or y1 <= y0:
            return []

        def long_segs(y: int) -> list[tuple[int, int]]:
            if y < 0 or y >= h:
                return []
            xs = np.nonzero(mask[y, lx0:lx1])[0]
            segs: list[tuple[int, int]] = []
            if not xs.size:
                return segs
            a = b = int(xs[0])
            for v in xs[1:]:
                v = int(v)
                if v - b > 2:
                    segs.append((a, b))
                    a = v
                b = v
            segs.append((a, b))
            min_w, max_w = d * 0.4, d * 1.4
            band0 = ax0 + d * 0.4
            band1 = ax0 + d * 4.0 if has_avatar else w - d * 2.0
            return [
                (a, b) for a, b in segs
                if min_w <= b - a + 1 <= max_w
                and band0 <= lx0 + (a + b) // 2 <= band1
            ]

        links: list[tuple[int, int]] = []
        avatar_ys = [ay for _ax, ay in (avatar_centers or [])]
        # 最后一个头像之下是操作行与底部输入框，不可能再有折叠回复链接
        y1 = min(y1, int(max(avatar_ys) + d * 0.5)) if avatar_ys else y1
        thin = max(1, int(d * 0.035))  # 横线仅 1~2px 高，随头像尺度缩放
        for ly in range(y0, y1):
            segs = long_segs(ly)
            if not segs:
                continue
            # 头像圆/昵称文字会在上下多行持续出现同宽灰段，必须排除
            if long_segs(ly - thin * 2) or long_segs(ly + thin * 2):
                continue
            above, below = long_segs(ly - 1), long_segs(ly + 1)
            for a, b in segs:
                same_line = lambda ls: any(
                    abs(pa - a) <= thin and abs(pb - b) <= thin for pa, pb in ls
                )
                if not (same_line(above) or same_line(below)):
                    continue
                rx0, rx1 = lx0 + b + max(1, int(d * 0.1)), min(w, lx0 + b + int(d * 3.0))
                ry0, ry1 = max(0, ly - int(d * 0.25)), min(h, ly + int(d * 0.25) + 1)
                reg = mask[ry0:ry1, rx0:rx1]
                ys2, xs2 = np.nonzero(reg)
                text_w = int(xs2.max()) - int(xs2.min()) if len(xs2) else 0
                text_h = int(ys2.max()) - int(ys2.min()) if len(ys2) else 0
                # 「展开N条回复」是一整段连续文字（至少约 1.5 个头像宽）；
                # 操作行「回复 分享 ♡」由多段短图标/文字组成，最大连续段明显更短
                col_on = reg.sum(axis=0) > 0
                runs: list[int] = []
                start: Optional[int] = None
                gap = 0
                for ci, on in enumerate(col_on):
                    if on:
                        if start is None:
                            start = ci
                        gap = 0
                        end = ci
                    elif start is not None:
                        gap += 1
                        if gap > d * 0.1:
                            runs.append(end - start + 1)
                            start = None
                if start is not None:
                    runs.append(end - start + 1)
                if (len(ys2) < d * d * 0.03
                        or text_w < d * 1.0
                        or max(runs or [0]) < d * 1.5
                        or not d * 0.12 <= text_h <= d * 0.50):
                    continue
                cx = rx0 + (int(xs2.min()) + int(xs2.max())) // 2
                cy = ry0 + (int(ys2.min()) + int(ys2.max())) // 2
                # 真实横线不会紧贴评论头像圆（x+y 双向排除头像边缘误检）
                line_x = lx0 + (a + b) // 2
                if any(
                    abs(line_x - ax) <= d * 1.0 and abs(ly - ay) <= d * 0.8
                    for ax, ay in (avatar_centers or [])
                ):
                    continue
                if any(abs(cy - ay) <= d * 0.45 for ay in avatar_ys):
                    continue
                links.append((cx, cy))
                break
        links.sort(key=lambda p: p[1])
        deduped: list[tuple[int, int]] = []
        for p in links:
            if not deduped or p[1] - deduped[-1][1] >= d * 0.25:
                deduped.append(p)
        # 真实「展开N条回复」在同一评论面板里通常垂直对齐成同一列；
        # 丢弃偏离主列的孤立候选，避免假链接抢占 links[0]
        tol = max(1.0, d * 0.30)
        cols: list[list[tuple[int, int]]] = []
        for p in deduped:
            for col in cols:
                if abs(p[0] - sum(q[0] for q in col) / len(col)) <= tol:
                    col.append(p)
                    break
            else:
                cols.append([p])
        # 「—— 展开N条回复」与评论正文左对齐，而右侧的分享/点赞操作行更靠右；
        # 取最左侧的一列，避免在操作行出现更多伪链接时挤掉真实链接
        if cols:
            cols.sort(key=lambda c: sum(p[0] for p in c) / len(c))
            return sorted(cols[0], key=lambda p: p[1])
        return deduped

    def _inside_comments_panel(
        self, shot: str, cx: int, cy: int,
        avatars: Optional[list[tuple[int, int]]] = None, ox: int = 0,
    ) -> bool:
        """动态判定候选落点是否真在评论面板内，避免误点左侧视频画面。

        只依赖实时检出的评论面板左边界与头像列右侧，不引入亮度阈值。
        """
        try:
            with Image.open(shot) as img:
                arr = np.asarray(img.convert("RGB"))
        except Exception:
            return True  # 测试桩等无全图文件时，交由既有像素/VLM 校验把关
        panel_left = self._right_panel_left_x(arr)
        if panel_left is not None and cx < panel_left:
            return False
        if avatars and cx <= max(ax + ox for ax, _ay in avatars):
            return False
        return True

    def _relaxed_expand_rows_arr(
        self, arr: np.ndarray, avatars: list[tuple[int, int]], d: float,
    ) -> list[tuple[int, int]]:
        """放宽条件找「细横线 + 右侧灰字」候选行，供 VLM 按「展开」语义选编号。

        搜索带与尺寸全部相对头像直径 d 与检出头像列推导，不写死面板比例；
        同一行只保留一个文本中心，AI 回答区没有这种横线结构。
        """
        h, w = arr.shape[:2]
        gray = arr.mean(axis=2)
        med = float(np.median(gray))
        mad = max(float(np.median(np.abs(gray - med))), 1.0)
        mask = gray > med + mad * 3.0
        ax = max((a for a, _y in avatars), default=int(w * 0.12))
        x0, x1 = max(0, int(ax + d * 0.3)), min(w, int(ax + d * 7.0))
        ys = [y for _x, y in avatars]
        y0 = max(0, int(min(ys) - d)) if ys else int(h * 0.08)
        y1 = min(h, int(max(h * 0.92, max(ys) + d))) if ys else int(h * 0.92)
        if x1 <= x0 or y1 <= y0:
            return []
        thin = max(1, int(d * 0.08))
        cands: list[tuple[int, int]] = []
        for ly in range(y0, y1):
            xs = np.nonzero(mask[ly, x0:x1])[0]
            if not xs.size:
                continue

            def check_seg(sa: int, sb: int) -> None:
                if not (d * 0.25 <= sb - sa + 1 <= d * 2.0):
                    return
                if (mask[max(0, ly - thin), x0 + sa:x0 + sb + 1].all()
                        and mask[min(h - 1, ly + thin), x0 + sa:x0 + sb + 1].all()):
                    return  # 多行同宽是文字/头像，不是细横线
                rx0, rx1 = x0 + sb + max(1, int(d * 0.08)), min(w, x0 + sb + int(d * 3.0))
                ry0, ry1 = max(0, ly - int(d * 0.25)), min(h, ly + int(d * 0.25) + 1)
                reg = mask[ry0:ry1, rx0:rx1]
                ys2, xs2 = np.nonzero(reg)
                if len(ys2) >= d * d * 0.02:
                    cands.append((
                        rx0 + (int(xs2.min()) + int(xs2.max())) // 2,
                        ly,  # y 取细横线所在行，比文字包围盒中心更稳定
                    ))

            a = b = int(xs[0])
            for v in xs[1:]:
                v = int(v)
                if v - b > 2:
                    check_seg(a, b)
                    a = v
                b = v
            check_seg(a, b)
        cands.sort(key=lambda p: p[1])
        dedup: list[tuple[int, int]] = []
        for p in cands:
            if not dedup or p[1] - dedup[-1][1] >= d * 0.25:
                dedup.append(p)
        return dedup[:6]

    def _vlm_numbered_expand_center(
        self, crop_path: str, arr: np.ndarray,
        rows: list[tuple[int, int]],
    ) -> Optional[tuple[int, int]]:
        """画编号让 VLM 认「展开」二字，返回对应候选行的像素中心（裁剪坐标）。"""
        if not rows or getattr(self.vlm, "mode", "") == "disabled":
            return None
        labeled_path = str(Path(crop_path).with_name("dy_expand_labels.png"))
        self._annotate_comment_avatars(crop_path, rows, labeled_path)
        try:
            result = self.vlm.recognize_numbered_expand_link(labeled_path, len(rows))
            idx = int(result.get("index", 0)) if isinstance(result, dict) else 0
        except Exception as e:
            logger.warning("VLM 编号展开链接识别失败: %s", e)
            return None
        return rows[idx - 1] if 1 <= idx <= len(rows) else None

    def _try_expand_replies(
        self, shot: str, avatars_key: list[int],
        crop_path: str, ox: int, oy: int,
        allow_vlm_fallback: bool = True,
    ) -> bool:
        """本屏无待处理候选时，先展开一条折叠回复（每轮仅点一个链接）。

        抖音评论的「展开N条回复」「展开更多」一次只放出几条回复，需要一层层点开；
        展开后回到同一屏，下一轮重新识别露出的回复头像并走点头像流程。
        点完后画面不变（坐标偏差/点击无效）时不再重复点，改为滚动，避免死循环。
        """
        if self.dry_run or self.vlm.mode == "disabled":
            return False
        # 像素定位优先：VLM 找展开链接时 y 容易漂到头像上，误点会直接进主页
        key = tuple(avatars_key)
        # 同屏上一次点击后画面未变（头像列相同）说明该候选无效，先记入失败列表，
        # 无论本轮走像素检测还是 VLM 兜底，都不再重复点同一位置。
        if self._last_expand is not None and self._last_expand[0] == key:
            self._failed_expand_ys.setdefault(key, set()).add(self._last_expand[1])
        failed = self._failed_expand_ys.get(key, set())
        cx = cy = None
        avatars: list[tuple[int, int]] = []
        try:
            with Image.open(crop_path) as img:
                arr = np.asarray(img.convert("RGB"))
            avatars = self._detect_comment_avatars_arr(arr)
            links = self._detect_comment_expand_links_arr(arr, avatars)
            pending = [
                p for p in links
                if all(abs(p[1] + oy - fy) > 25 for fy in failed)
            ]
            if pending:
                cx, cy = pending[0][0] + ox, pending[0][1] + oy
                logger.info(
                    "像素检测到 %d 个展开链接（跳过 %d 个已失效），点击: (%d,%d)",
                    len(links), len(links) - len(pending), cx, cy,
                )
        except Exception as e:
            logger.warning("展开链接像素检测失败: %s", e)
        if cx is None:
            if not allow_vlm_fallback:
                return False
            # 不让 VLM 报坐标：放宽像素条件找出候选行，VLM 只认「展开」编号，
            # 落点取对应候选行的像素中心，彻底移除写死的面板比例框。
            try:
                with Image.open(crop_path) as img:
                    arr = np.asarray(img.convert("RGB"))
                if not avatars:
                    avatars = self._detect_comment_avatars_arr(arr)
                raw_avatars = DouyinWorker._near_square_blobs_arr(
                    arr, 0, int(arr.shape[1] * 0.42),
                    int(arr.shape[0] * 0.08), int(arr.shape[0] * 0.97),
                )
                scale = DouyinWorker._avatar_scale_cluster(raw_avatars)
                d = scale[0] if scale else (
                    float(np.median([b[2] for b in raw_avatars])) if raw_avatars else 0.0
                )
                if d > 0:
                    rows = self._relaxed_expand_rows_arr(arr, avatars, d)
                    picked = self._vlm_numbered_expand_center(crop_path, arr, rows)
                    if picked is not None:
                        cx, cy = picked[0] + ox, picked[1] + oy
                        logger.info("编号 VLM 认出「展开」链接: (%d,%d)", cx, cy)
            except Exception as e:
                logger.warning("展开链接编号兜底失败: %s", e)
            if cx is None:
                return False
        if not self._inside_comments_panel(shot, cx, cy, avatars, ox):
            logger.warning("展开链接候选 (%d,%d) 落在评论面板/头像列外，放弃点击", cx, cy)
            return False
        failed = self._failed_expand_ys.get(key, set())
        if any(abs(cy - fy) <= 25 for fy in failed):
            logger.info("展开链接 (%d,%d) 已判定无效，停止尝试", cx, cy)
            return False

        self._last_expand = (key, cy)
        self._set_step("评论区：展开折叠的回复...")
        x, y = self.browser.douyin_screenshot_to_screen(cx, cy)
        self._click(x, y, "展开评论回复")
        self._comments_cache = None  # 展开后头像列变化，缓存失效
        self._wait("after_click")
        self._reset_progress()
        return True

    def _scroll_comments(self) -> None:
        self._last_expand = None
        self._failed_expand_ys.clear()
        rect = self.browser.get_douyin_window_rect()
        if rect:
            cx = rect[2] - int((rect[2] - rect[0]) * 0.15)
            cy = rect[1] + int((rect[3] - rect[1]) * 0.5)
            self.action.move_to(cx, cy, description="移到评论面板准备滚动")
        else:
            logger.warning("未取到抖音窗口位置，按当前鼠标位置滚动评论区")
        self.action.scroll_down(clicks=self.scroll_clicks, description="评论面板滚动加载")
        self._comments_cache = None  # 滚动后评论列变化，缓存失效
        self._wait("after_click")

    def _note_no_progress(self) -> None:
        self._no_progress += 1
        if self._no_progress >= 15:
            logger.warning("连续 %d 步无进展，判定流程卡住，停止", self._no_progress)
            with self._lock:
                self._stop_requested = True
                self._error = "连续多步无进展（可能未打开评论区/界面状态异常），任务停止"

    def _is_processed(self, name: str) -> bool:
        """已处理用户判断（模糊匹配，容忍同一用户的昵称变体）"""
        return any(douyin_usernames_match(name, p) for p in self._processed_users)

    def _mark_processed(self, name: str) -> None:
        norm = normalize_douyin_username(name)
        if norm:
            self._processed_users.add(norm)
            with self._lock:
                self._stats["unique_users"] = len(self._processed_users)

    def _reset_progress(self) -> None:
        self._no_progress = 0


# ----------------- 工厂 / 活跃 Worker -----------------

_active_worker: Optional[DouyinWorker] = None
_worker_lock = threading.Lock()


def create_douyin_worker(
        dry_run: bool = False,
        max_iterations: Optional[int] = None,
        message: Optional[str] = None,
        search_keyword: Optional[str] = None,
        account: str = "",
    ) -> DouyinWorker:
    """创建抖音 Worker（使用默认依赖，每次重建以加载最新配置）"""
    from app.core.browser import get_default_browser, reset_default_browser
    from app.core.vlm import get_default_engine, reset_default_engine

    reset_default_engine()
    reset_default_browser()

    return DouyinWorker(
        vlm=get_default_engine(),
        browser=get_default_browser(),
        dry_run=dry_run,
        max_iterations=max_iterations,
        message=message,
        search_keyword=search_keyword,
        account=account,
    )


def get_active_douyin_worker() -> Optional[DouyinWorker]:
    with _worker_lock:
        return _active_worker


def set_active_douyin_worker(worker: Optional[DouyinWorker]) -> None:
    global _active_worker
    with _worker_lock:
        _active_worker = worker


def reset_active_douyin_worker() -> None:
    global _active_worker
    with _worker_lock:
        _active_worker = None
