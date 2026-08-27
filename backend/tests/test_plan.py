# -*- coding: utf-8 -*-
"""悬浮窗拟投计划（current_plan）机制测试

用户需求：识别完成后立即列出本轮拟投名单（每家一行），
投递过程实时更新状态（applying/applied/skipped/failed），
点卡片→OCR 验证→点立即沟通全程有 STEP 反馈（4 秒静默根治）。
"""
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app.core.worker as worker_mod
from tests.test_btn_verify import make_worker, JOB, _describe_clicks


def _real_record_skip(w):
    """恢复真实 _record_skip（make_worker mock 掉了，绕过 plan 更新）"""
    orig = worker_mod.DeliveryWorker._record_skip
    return lambda *a, **k: orig(w, *a, **k)


def _init_status_fields(w):
    """补齐 status() 依赖字段（make_worker 未初始化）"""
    w._state = "running"
    w._started_at = None
    w._ended_at = None
    w._error = None
    w._last_jobs = []
    w._current_step = ""
    w._current_plan = []
    w.vlm.mode = "ollama"
    w.action.stats.return_value = {"click_count": 0}


def test_1_plan_lifecycle():
    """识别→plan 初始化(pending)→投递(applying→applied)"""
    w = make_worker()
    _init_status_fields(w)
    w._current_plan = []
    # 杭州被 city 杀：按城市区分 skip
    w.filter.check.side_effect = (
        lambda job: {"should_skip": job.get("city") == "杭州",
                     "skip_reason": "city"}
    )

    jobs = [dict(JOB), dict(JOB, company="杭州公司", city="杭州", _center_screen_y=600)]

    with patch("app.core.worker.record_application"), \
         patch("app.core.worker.increment_daily_stat"):
        # 识别后预览（_run_iteration 的 4c 段核心逻辑）
        plan = []
        for job in jobs:
            fr = w.filter.check(job)
            if fr.get("should_skip"):
                continue
            sr = w.scorer.score_job(job)
            if sr.get("should_apply"):
                plan.append({"company": job.get("company", "?"),
                             "title": job.get("title", "?"),
                             "status": "pending", "reason": ""})
        w._set_plan(plan)
        assert len(w._current_plan) == 1, "只有 JOB 本身进 plan（杭州被 city 杀）"
        assert w._current_plan[0]["status"] == "pending"

        # 投递 JOB → applying → applied
        w._process_one_job(dict(JOB), iteration=1, idx=0)
        plan_now = w.status()["current_plan"]
        assert plan_now[0]["status"] == "applied", f"投递后应为 applied，实际 {plan_now[0]}"
        assert plan_now[0]["company"] == "测试公司"
    print("  PASS  1 plan 生命周期: pending → applying → applied")


def test_2_status_contains_plan():
    """status 接口返回 current_plan 字段"""
    w = make_worker()
    _init_status_fields(w)
    st = w.status()
    assert "current_plan" in st, "status 必须含 current_plan"
    assert st["current_plan"] == []
    w._set_plan([{"company": "A", "title": "t", "status": "pending", "reason": ""}])
    assert w.status()["current_plan"][0]["company"] == "A"
    print("  PASS  2 status 接口含 current_plan")


def test_3_skip_updates_plan():
    """投递中被跳过（幽灵职位 duplicate）→ plan 状态 skipped"""
    w = make_worker()
    _init_status_fields(w)
    w._current_plan = []
    w._record_skip = _real_record_skip(w)
    w._set_plan([{"company": "测试公司", "title": "算法工程师",
                  "status": "applying", "reason": ""}])
    # 幽灵职位：盲点后跳 chat → is_on_chat_page 兜底检测（设计哲学：事后兜底）
    w.browser.is_on_chat_page.return_value = True
    with patch("app.core.worker.record_application"), \
         patch("app.core.worker.increment_daily_stat"):
        w._process_one_job(dict(JOB), iteration=1, idx=0)
    plan_now = w.status()["current_plan"]
    assert plan_now[0]["status"] == "skipped", f"幽灵职位应 skipped，实际 {plan_now[0]}"
    assert plan_now[0]["reason"] == "duplicate"
    print("  PASS  3 幽灵职位: plan 状态 skipped(duplicate)")


def test_4_click_failed_updates_plan():
    """点击失败（落点漂移）→ plan 状态 failed"""
    w = make_worker()
    _init_status_fields(w)
    w._current_plan = []
    w._record_skip = _real_record_skip(w)
    # 无缓存坐标 → VLM 兜底定位路径 → action.click 落点漂移失败
    w.browser._cached_communicate_btn = None
    w.browser.take_window_screenshot.return_value = "detail.png"
    w.vlm.find_button_accurate.return_value = {"found": True, "button_center": [100, 100]}
    w.browser.screenshot_to_screen.return_value = (4420, 764)
    w._set_plan([{"company": "测试公司", "title": "算法工程师",
                  "status": "applying", "reason": ""}])
    with patch.object(w.action, "click", return_value=False), \
         patch("app.core.worker.record_application") as ra, \
         patch("app.core.worker.increment_daily_stat"):
        w._process_one_job(dict(JOB), iteration=1, idx=0)
    plan_now = w.status()["current_plan"]
    assert plan_now[0]["status"] == "failed", f"点击失败应 failed，实际 {plan_now[0]}"
    # 唯一一条记录必须是 skipped（click_failed），绝不能是 applied
    statuses = [str(c.kwargs.get("status")) for c in ra.call_args_list]
    assert all("applied" not in s for s in statuses), f"不允许记 applied，实际 {statuses}"
    assert "skipped" in statuses, f"应记 skipped 跳过记录，实际 {statuses}"
    print("  PASS  4 点击失败: plan 状态 failed，无假投递")


def test_5_step_feedback_during_delivery():
    """投递全程 STEP 反馈：点卡片坐标 + 点立即沟通 + 成功/跳过行"""
    w = make_worker()
    _init_status_fields(w)
    steps = []
    orig_set = w._set_step
    w._set_step = lambda s: (steps.append(s), orig_set(s))
    w._set_plan([{"company": "测试公司", "title": "算法工程师",
                  "status": "pending", "reason": ""}])
    with patch("app.core.worker.record_application"), \
         patch("app.core.worker.increment_daily_stat"):
        w._process_one_job(dict(JOB), iteration=1, idx=0)
    joined = " | ".join(steps)
    assert "点击职位卡片" in joined and "(" in joined, "必须有点卡片坐标 STEP"
    assert "点击「立即沟通」" in joined, "必须有点立即沟通 STEP（盲点，无OCR等待）"
    assert "投递成功" in joined, "必须有成功 STEP"
    print("  PASS  5 全程 STEP: 点卡片坐标 + 点立即沟通 + 成功反馈")


def test_6_reset_clears_plan():
    """_reset_state 清空 plan（新任务不带旧数据）"""
    w = make_worker()
    w.daily_limit = 50
    w._set_plan([{"company": "A", "title": "t", "status": "applied", "reason": ""}])
    w._reset_state()
    assert w._current_plan == []
    print("  PASS  6 reset 清空 plan")


if __name__ == "__main__":
    test_1_plan_lifecycle()
    test_2_status_contains_plan()
    test_3_skip_updates_plan()
    test_4_click_failed_updates_plan()
    test_5_step_feedback_during_delivery()
    test_6_reset_clears_plan()
    print("\nALL PLAN TESTS PASSED")


