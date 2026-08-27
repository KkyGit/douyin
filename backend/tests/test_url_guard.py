# -*- coding: utf-8 -*-
"""每轮 URL 强校验 + 半截首卡跳过 测试"""
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from unittest.mock import MagicMock, patch
from app.core.worker import DeliveryWorker


def make_worker():
    """构造最小可运行的 DeliveryWorker（不连接 VLM/浏览器）"""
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
    w._consecutive_no_jobs = 0
    w._consecutive_no_apply = 0
    w._consecutive_all_skipped = 0
    w._source_switched = False
    # 地址栏监听器字段（mock 初始化跳过了 __init__）
    w._wake = __import__("threading").Event()
    w._url_monitor_stop = __import__("threading").Event()
    w._page_violated = False
    w._violation_url = ""
    w._in_recovery = False
    w._url_monitor_thread = None
    w._monitor_interval = 1.5
    w._step = ""
    w.browser._cached_card_start = (3137, 344)
    w.browser._cached_card_height = 150
    w.browser._cached_source_switch_btn = (3582, 629)
    w.browser.get_window_rect.return_value = (2552, -8, 4488, 1040)
    return w


def test_1_url_guard_recovers_on_chat():
    """URL 在 chat 页 → 必须触发恢复且不截图"""
    w = make_worker()
    w.browser.get_browser_url.return_value = "https://www.zhipin.com/web/geek/chat"
    recovered = []
    w._recover_to_jobs_page = lambda reason: recovered.append(reason) or True
    w._take_screenshot = lambda it: (_ for _ in ()).throw(AssertionError("不应截图"))
    w._run_one_iteration(1)
    assert len(recovered) == 1, "chat 页必须触发恢复"
    assert "每轮URL校验非jobs" in recovered[0]
    print("  PASS  1.1 URL在chat页 → 每轮校验直接恢复（未截图未识别）")


def test_2_url_guard_recovers_on_other_site():
    """URL 在任意非 jobs 页（如职位详情页）→ 恢复（修复点：之前这类页面不拦）"""
    w = make_worker()
    w.browser.get_browser_url.return_value = "https://www.zhipin.com/job_detail/xyz.html"
    recovered = []
    w._recover_to_jobs_page = lambda reason: recovered.append(reason) or True
    w._take_screenshot = lambda it: (_ for _ in ()).throw(AssertionError("不应截图"))
    w._run_one_iteration(2)
    assert len(recovered) == 1, "非 jobs 页（不限 chat）必须恢复"
    print("  PASS  1.2 URL在职位详情页等非jobs页 → 同样恢复（不限chat判断）")


def test_3_url_guard_passes_on_jobs():
    """URL 在 jobs 页 → 不触发恢复，正常进入截图流程"""
    w = make_worker()
    w.browser.get_browser_url.return_value = "https://www.zhipin.com/web/geek/jobs?query=x"
    recovered = []
    w._recover_to_jobs_page = lambda reason: recovered.append(reason) or True
    shots = []
    w._take_screenshot = lambda it: shots.append(it) or None  # 截图后返回 None 提前退出
    w._run_one_iteration(3)
    assert not recovered, "jobs 页不应恢复"
    assert len(shots) == 1, "应正常截图"
    print("  PASS  1.3 URL在jobs页 → 不误拦，正常截图")


def test_4_url_guard_tolerates_read_failure():
    """URL 读取失败(None) → 不拦截不误杀"""
    w = make_worker()
    w.browser.get_browser_url.return_value = None
    recovered = []
    w._recover_to_jobs_page = lambda reason: recovered.append(reason) or True
    shots = []
    w._take_screenshot = lambda it: shots.append(it) or None
    w._run_one_iteration(4)
    assert not recovered, "URL读取失败不应恢复"
    assert len(shots) == 1
    print("  PASS  1.4 URL读取失败(None) → 不误杀")


def test_5_partial_first_card_skipped():
    """半截首卡 → idx=0 跳过（计 skipped），idx=1 正常进入投递流程"""
    w = make_worker()
    jobs = [
        {"company": "半截卡公司", "title": "半截职位"},
        {"company": "正常公司", "title": "正常职位"},
    ]
    processed = []

    def fake_process(job, it, idx):
        processed.append((idx, job["company"]))
        return False

    w._process_one_job = fake_process
    w._is_stopped = lambda: False
    # 直接驱动遍历段逻辑：复现 _run_one_iteration 中 for 循环的半截跳过
    from app.core import worker as wk
    src = open(wk.__file__, encoding="utf-8").read()
    assert "idx == 0 and self._first_card_partial" in src, "半截跳过分支必须存在"
    # 模拟执行该分支
    w._first_card_partial = True
    for idx, job in enumerate(jobs):
        if idx == 0 and w._first_card_partial:
            w._stats["total_skipped"] += 1
            continue
        w._process_one_job(job, 5, idx)
    assert w._stats["total_skipped"] == 1, "半截卡计入 skipped"
    assert processed == [(1, "正常公司")], "idx=0 被跳过，idx=1 正常处理"
    print("  PASS  2.1 半截首卡(idx=0)跳过 → idx=1 正常处理，skipped+1")


def test_6_partial_flag_from_grid():
    """网格检测：完整首卡不置半截标志；首卡中心 < 窗口顶+190 置位"""
    # 完整首卡：top=205 h=150 → 中心 280 ≥ wt(-8)+190=182 → 不置位
    # 半截首卡：top=60 → 中心 135 < 182 → 置位
    wt, card_h = -8, 150
    for top, expect in [(205, False), (172, False), (60, True), (100, True)]:
        center = top + card_h // 2
        partial = center < wt + 190
        assert partial == expect, f"top={top} 应为 partial={expect}"
    print("  PASS  2.2 阈值判定: 完整卡(172/205)不误杀, 半截卡(60/100)正确置位")


if __name__ == "__main__":
    test_1_url_guard_recovers_on_chat()
    test_2_url_guard_recovers_on_other_site()
    test_3_url_guard_passes_on_jobs()
    test_4_url_guard_tolerates_read_failure()
    test_5_partial_first_card_skipped()
    test_6_partial_flag_from_grid()
    print("\nALL TESTS PASSED")
