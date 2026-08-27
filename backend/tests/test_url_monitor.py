# -*- coding: utf-8 -*-
"""地址栏监听器测试：捕获/消费/互斥/检查点恢复/线程启停"""
import sys
import os
import time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import threading
from unittest.mock import MagicMock, patch
from app.core.worker import DeliveryWorker

JOBS_URL = "https://www.zhipin.com/web/geek/jobs?query=algo"
CHAT_URL = "https://www.zhipin.com/web/geek/chat"


def make_worker():
    with patch("app.core.worker.DeliveryWorker.__init__", lambda self: None):
        w = DeliveryWorker()
    w.browser = MagicMock()
    w.action = MagicMock()
    w.vlm = MagicMock()
    w.vlm.mode = "disabled"
    w.detector = MagicMock()
    w._lock = threading.Lock()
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
    w._skip_fp_check_next = False
    # 监听器字段
    w._wake = threading.Event()
    w._url_monitor_stop = threading.Event()
    w._page_violated = False
    w._violation_url = ""
    w._in_recovery = False
    w._url_monitor_thread = None
    w._monitor_interval = 0.05
    w.browser._cached_card_start = (3137, 344)
    w.browser._cached_card_height = 150
    w.browser._cached_source_switch_btn = (3582, 629)
    w.browser._cached_communicate_btn = (4012, 300)
    w.browser.get_window_rect.return_value = (2552, -8, 4488, 1040)
    w.browser.get_browser_url.return_value = JOBS_URL
    w._set_step = lambda s: None
    w._set_error = lambda e: setattr(w, "_error", e)
    return w


def test_1_monitor_once_flags_and_wakes():
    """监听单次检测：chat URL → 置 violation + 唤醒"""
    w = make_worker()
    w._monitor_once(CHAT_URL)
    assert w._page_violated and w._violation_url == CHAT_URL
    assert w._wake.is_set(), "必须唤醒投递线程"
    # jobs URL / 空 URL → 不置位
    w._page_violated = False
    w._violation_url = ""
    w._wake.clear()
    w._monitor_once(JOBS_URL)
    w._monitor_once("")
    w._monitor_once("https://other-site.com/page")  # 非 jobs 之外的站点也算
    # other-site 会被置位（这是预期：任何非 jobs 都拦）
    assert w._violation_url == "https://other-site.com/page"
    print("  PASS  1.1 单次检测: chat/外部站点置位并唤醒, jobs/空串不置位")


def test_2_consume_is_atomic():
    """消费原子性：取出即清零，二次消费为空"""
    w = make_worker()
    w._monitor_once(CHAT_URL)
    url = w._consume_page_violation()
    assert url == CHAT_URL
    assert not w._page_violated
    assert w._consume_page_violation() == ""
    print("  PASS  1.2 消费原子: 取出即清零, 不重复消费")


def test_3_silent_during_recovery():
    """恢复进行中监听器静默（防止读到恢复导航的中间状态）"""
    w = make_worker()
    w._in_recovery = True
    w._monitor_once(CHAT_URL)
    assert not w._page_violated, "恢复期间不应置位"
    w._in_recovery = False
    # 已有未消费事件 → 不覆盖
    w._monitor_once("https://a.com")
    w._monitor_once("https://b.com")
    assert w._violation_url == "https://a.com", "已有事件不被覆盖"
    print("  PASS  1.3 恢复互斥: 恢复中静默, 已有事件不被覆盖")


def test_4_checkpoint_recovers():
    """检查点：有事件 → 执行恢复返回 True；无事件 → False"""
    w = make_worker()
    recovered = []
    w._recover_to_jobs_page = lambda r: recovered.append(r) or True
    assert w._check_violation_and_recover("测试点") is False
    assert not recovered
    w._monitor_once(CHAT_URL)
    assert w._check_violation_and_recover("测试点") is True
    assert len(recovered) == 1 and "监听器-测试点" in recovered[0]
    print("  PASS  1.4 检查点: 有事件恢复并返回True, 无事件静默False")


def test_5_recovery_swallows_event_and_mutex():
    """恢复流程：吞掉残留事件；进行中重复调用被互斥拦截"""
    w = make_worker()
    # 真实 _recover_to_jobs_page（导航+坐标5 都 mock 掉）
    nav_calls = []
    w.browser._navigate_via_address_bar = lambda action, url="": nav_calls.append(url)
    # 恢复前监听器已有残留事件 → 进入恢复时应吞掉
    w._monitor_once(CHAT_URL)
    ok = w._recover_to_jobs_page("测试互斥")
    assert ok and len(nav_calls) == 1
    assert not w._page_violated, "恢复进入时应吞掉残留事件"
    assert not w._in_recovery, "恢复结束后互斥标志必须复位"
    # 模拟并发：恢复进行中再次调用 → 被拦截，不产生第二次导航
    w._in_recovery = True
    ok2 = w._recover_to_jobs_page("并发重复触发")
    assert ok2 is False and len(nav_calls) == 1, "恢复中重复调用必须被拦截"
    print("  PASS  1.5 恢复互斥: 吞残留事件, 并发重复调用被拦截")


def test_6_monitor_thread_lifecycle():
    """线程生命周期：启动→检测到chat→置位→停止（快速退出）"""
    w = make_worker()
    w._monitor_interval = 0.02
    w.browser.get_browser_url = lambda: CHAT_URL  # 线程每次都读到 chat
    w._start_url_monitor()
    assert w._url_monitor_thread and w._url_monitor_thread.is_alive()
    # 等监听器捕获（<0.5s）
    deadline = time.time() + 2
    while not w._page_violated and time.time() < deadline:
        time.sleep(0.02)
    assert w._page_violated and w._violation_url == CHAT_URL
    assert w._wake.is_set()
    # 幂等启动
    t1 = w._url_monitor_thread
    w._start_url_monitor()
    assert w._url_monitor_thread is t1, "重复启动不应新建线程"
    # 停止：快速退出（wait 语义而非 sleep）
    w._stop_url_monitor()
    assert not w._url_monitor_thread.is_alive()
    # 再次启动可复用（stop 已 clear）
    w.browser.get_browser_url = lambda: JOBS_URL
    w._start_url_monitor()
    assert w._url_monitor_thread.is_alive()
    w._stop_url_monitor()
    print("  PASS  1.6 线程生命周期: 启动→捕获→幂等→停止快速退出→可重启")


def test_7_read_exception_tolerated():
    """URL 读取异常 → 跳过本次轮询不误杀"""
    w = make_worker()
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] % 2 == 1:
            raise RuntimeError("COM busy")
        return CHAT_URL

    w.browser.get_browser_url = flaky
    w._monitor_interval = 0.02
    w._start_url_monitor()
    deadline = time.time() + 2
    while not w._page_violated and time.time() < deadline:
        time.sleep(0.02)
    w._stop_url_monitor()
    assert w._page_violated, "偶发异常后仍应捕获到 chat"
    print("  PASS  1.7 读取异常容错: 偶发异常不误杀, 下一轮继续捕获")


def test_8_iteration_start_checkpoint():
    """集成：轮开始时监听器已有事件 → 恢复并作废本轮（不截图）"""
    w = make_worker()
    nav_calls = []
    w.browser._navigate_via_address_bar = lambda action, url="": nav_calls.append(url)
    # 场景：直接读 URL 失败（空串），但监听器先前已捕获 chat
    w.browser.get_browser_url = lambda: ""
    w._monitor_once(CHAT_URL)
    shots = []
    w._take_screenshot = lambda it: shots.append(it) or None
    w._run_one_iteration(1)
    assert len(nav_calls) == 1, "监听器事件必须在轮开始触发恢复"
    assert not shots, "本轮应作废，不截图"
    print("  PASS  1.8 集成: 直接读失败时监听器事件兜底恢复, 本轮作废")


if __name__ == "__main__":
    test_1_monitor_once_flags_and_wakes()
    test_2_consume_is_atomic()
    test_3_silent_during_recovery()
    test_4_checkpoint_recovers()
    test_5_recovery_swallows_event_and_mutex()
    test_6_monitor_thread_lifecycle()
    test_7_read_exception_tolerated()
    test_8_iteration_start_checkpoint()
    print("\nALL TESTS PASSED")
