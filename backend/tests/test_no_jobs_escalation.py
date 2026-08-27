# -*- coding: utf-8 -*-
"""连续 0 职位升级链测试：URL 在 jobs 页但列表空 → 切来源 → 仍无 → 停止"""
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from unittest.mock import MagicMock, patch
from app.core.worker import DeliveryWorker


def make_worker():
    with patch("app.core.worker.DeliveryWorker.__init__", lambda self: None):
        w = DeliveryWorker()
    w.browser = MagicMock()
    w.action = MagicMock()
    w.vlm = MagicMock()
    w.vlm.mode = "disabled"
    w.detector = MagicMock()
    w._lock = __import__("threading").Lock()
    w._stats = {"total_skipped": 0, "total_applied": 0}
    w._last_jobs = []
    w._first_card_partial = False
    w._card_tops = None
    w._card_height = 150
    w._stop_requested = False
    w._step = ""
    w._error = ""
    w._consecutive_no_jobs = 0
    w._source_switched = False
    w._consecutive_all_skipped = 0
    w._consecutive_no_apply = 0
    # 地址栏监听器字段（mock 初始化跳过了 __init__）
    w._wake = __import__("threading").Event()
    w._url_monitor_stop = __import__("threading").Event()
    w._page_violated = False
    w._violation_url = ""
    w._in_recovery = False
    w._url_monitor_thread = None
    w._monitor_interval = 1.5
    w.browser._cached_card_start = (3137, 344)
    w.browser._cached_card_height = 150
    w.browser._cached_source_switch_btn = (3582, 629)
    w.browser.get_window_rect.return_value = (2552, -8, 4488, 1040)
    w.browser.get_browser_url.return_value = "https://www.zhipin.com/web/geek/jobs"
    w._set_step = lambda s: None
    w._set_error = lambda e: setattr(w, "_error", e)
    # 截图成功但 VLM 识别 0 职位
    w._take_screenshot = lambda it: f"fake_iter_{it}.png"
    w._recognize_jobs = lambda path: []
    return w


def test_1_escalates_to_source_switch():
    """连续 3 轮 0 职位 → 点击坐标5切来源，计数清零，任务不停止"""
    w = make_worker()
    for i in range(1, 4):
        w._run_one_iteration(i)
    assert w._source_switched, "第3轮后必须已切换来源"
    assert w._consecutive_no_jobs == 0, "切来源后计数应清零"
    assert not w._stop_requested, "首次耗尽应切来源而非停止"
    assert w.action.click.called, "必须点击了求职意向Tab"
    print("  PASS  1.1 连续3轮0职位 → 切换来源(不停止), 计数清零")


def test_2_stops_after_source_exhausted():
    """已切过来源后再连续 3 轮 0 职位 → 判耗尽停止任务"""
    w = make_worker()
    w._source_switched = True
    for i in range(1, 4):
        w._run_one_iteration(i)
    assert w._stop_requested, "来源耗尽后必须停止任务"
    assert "耗尽" in w._error or "未识别到职位" in w._error
    print("  PASS  1.2 已切来源仍连续0职位 → 判耗尽停止任务")


def test_3_counter_resets_on_success():
    """中间识别到职位 → 计数重置，不触发升级"""
    w = make_worker()
    w._recognize_jobs = lambda path: [{"company": "A", "title": "T"}]
    # 模拟 _process_one_job 不做事
    w._process_one_job = lambda job, it, idx: False
    w._is_stopped = lambda: False
    w._detect_card_grid = lambda path, n_jobs=0: None
    w._auto_fit_card_height = lambda n: None
    w._consecutive_no_jobs = 2  # 已累计 2 轮
    w._run_one_iteration(1)
    # 识别到职位且正常走完遍历与滚动 → 计数清零
    assert w._consecutive_no_jobs == 0, "识别到职位应重置计数"
    assert not w._stop_requested
    print("  PASS  1.3 识别到职位 → 计数重置，不误升级")


def test_4_scroll_before_threshold():
    """未到 3 轮 → 正常滚 3 格，不切来源不停止"""
    w = make_worker()
    w._run_one_iteration(1)
    assert w._consecutive_no_jobs == 1
    assert not w._source_switched and not w._stop_requested
    assert w.action.scroll_down.called, "未到阈值应照常滚动"
    print("  PASS  1.4 未到阈值(第1轮) → 正常滚动，计数+1")


if __name__ == "__main__":
    test_1_escalates_to_source_switch()
    test_2_stops_after_source_exhausted()
    test_3_counter_resets_on_success()
    test_4_scroll_before_threshold()
    print("\nALL TESTS PASSED")
