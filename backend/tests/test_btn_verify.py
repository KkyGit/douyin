# -*- coding: utf-8 -*-
"""盲点投递流程测试：坐标=免判断，兜底=监听器+点击后检测

设计哲学（docs/basic_flow.md 第〇节）：
- 「立即沟通」「留在此页」用缓存坐标闭眼点，不判断按钮文本
- 幽灵职位由点击后 is_on_chat_page 检测兜底（记 duplicate 并恢复）
- 唯一保留的判断：点击有没有落在职位卡片上（指纹比对）
"""
import sys
import os
import threading
import time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from unittest.mock import MagicMock, patch, call
from app.core.worker import DeliveryWorker


def make_worker():
    with patch("app.core.worker.DeliveryWorker.__init__", lambda self: None):
        w = DeliveryWorker()
    w.browser = MagicMock()
    w.action = MagicMock()
    w.vlm = MagicMock()
    w.ocr = MagicMock()
    w.ocr.mode = "ollama"
    w.filter = MagicMock()
    w.scorer = MagicMock()
    w.detector = MagicMock()
    w._lock = threading.Lock()
    w._stats = {
        "total_scanned": 0, "total_skipped": 0, "total_applied": 0,
        "duplicate_skipped": 0, "no_position_skipped": 0,
    }
    # 筛选/评分通过
    w.filter.check.return_value = {"should_skip": False}
    w.scorer.score_job.return_value = {
        "score": 60, "should_apply": True, "excluded": False, "reasons": [],
    }
    # 卡片网格定位
    w._card_tops = [200, 350, 500, 650, 800]
    w._card_height = 150
    w.browser._cached_card_start = (3137, 344)
    w.browser._cached_card_height = 150
    w.browser._cached_communicate_btn = (4012, 300)
    w.browser._cached_source_switch_btn = (3582, 629)
    w.browser._cached_stay_btn = (3582, 629)
    w.browser.get_window_rect.return_value = (2552, -8, 4488, 1040)
    w.browser.is_on_chat_page.return_value = False
    w.browser.click_cached_button.return_value = True
    # 指纹验证：面板切换（前后不同）
    w._capture_detail_fp = MagicMock(side_effect=[b"fp-before", b"fp-after"])
    w._detail_same = lambda a, b: False
    # 监听器字段
    w._wake = threading.Event()
    w._url_monitor_stop = threading.Event()
    w._page_violated = False
    w._violation_url = ""
    w._in_recovery = False
    w._url_monitor_thread = None
    w._monitor_interval = 1.5
    w._stop_requested = False
    w._skip_fp_check_next = False
    w.dry_run = False
    w._record_skip = MagicMock()
    w._set_step = lambda s: None
    w._check_violation_and_recover = lambda where: False
    w._recover_to_jobs_page = MagicMock()
    w._last_decisions = []
    # 拟投计划（悬浮窗列表）字段：click_failed 等路径显式调 _update_plan
    w._current_plan = []
    # 成功路径的 DB 调用在模块命名空间 patch（见各集成测试）
    return w


JOB = {"company": "测试公司", "title": "算法工程师", "salary": "20-30K",
       "city": "深圳", "tags": ["大模型"]}


def _describe_clicks(w):
    return [c.kwargs.get("description", "") for c in w.action.click.call_args_list]


# ----------------- 盲点流程：无 OCR 判断 -----------------

def test_v1_no_ocr_during_delivery():
    """盲点铁律：投递全程零 OCR 调用（立即沟通/继续沟通不判断）"""
    w = make_worker()
    ocr_calls = []
    w.ocr.find_text = lambda *a, **k: ocr_calls.append(a) or {"found": False}
    with patch("app.core.worker.record_application"), \
         patch("app.core.worker.increment_daily_stat"):
        w._process_one_job(dict(JOB), iteration=9, idx=0)
    assert not ocr_calls, f"投递过程不应调用 OCR 判断: {ocr_calls}"
    print("  PASS  v1 盲点铁律: 投递全程零 OCR 调用")


def test_v2_button_method_deleted():
    """OCR 按钮验证方法已物理删除（防止复活）"""
    assert not hasattr(DeliveryWorker, "_verify_communicate_button"), \
        "_verify_communicate_button 必须删除（设计哲学：坐标=免判断）"
    assert not hasattr(DeliveryWorker, "_capture_button_region"), \
        "_capture_button_region 必须删除"
    print("  PASS  v2 OCR 按钮验证方法已删除，无法复活")


# ----------------- 集成：点击顺序 + 兜底 -----------------

def test_i1_card_click_always_precedes_communicate():
    """集成：正常投递路径的点击顺序 = 卡片 → 立即沟通（严格顺序）"""
    w = make_worker()
    with patch("app.core.worker.record_application"), \
         patch("app.core.worker.increment_daily_stat"):
        ret = w._process_one_job(dict(JOB), iteration=9, idx=0)
    assert ret is False
    clicks = _describe_clicks(w)
    # 去掉「留在此页」（click_cached_button 走 browser mock，不进 action.click）
    assert len(clicks) >= 1, f"至少卡片点击, got {clicks}"
    assert "点击职位卡片" in clicks[0], f"第一次点击必须是卡片: {clicks[0]}"
    # 立即沟通通过缓存坐标点击（盲点，无验证）
    btn_calls = [c for c in w.browser.click_cached_button.call_args_list
                 if c.args[1] == "communicate"]
    assert len(btn_calls) == 1, f"立即沟通必须用缓存坐标点击: {btn_calls}"
    print("  PASS  i1 点击顺序: 卡片(action) → 立即沟通(缓存坐标盲点)")


def test_i2_ghost_job_post_click_detection():
    """集成：幽灵职位盲点后跳 chat → is_on_chat_page 检测 → 记 duplicate + 恢复"""
    w = make_worker()
    w.browser.is_on_chat_page.return_value = True  # 点击后跳到 chat 页
    ret = w._process_one_job(dict(JOB), iteration=9, idx=1)
    assert ret is True, "跳 chat 后页面已重置，返回 True 让主循环丢弃旧识别"
    # 记录为 duplicate 跳过
    skip_calls = w._record_skip.call_args_list
    assert any(
        c.kwargs.get("skip_reason") == "duplicate" for c in skip_calls
    ), f"必须记 duplicate 跳过: {skip_calls}"
    assert w._stats["duplicate_skipped"] == 1
    # 统一恢复被调用
    assert w._recover_to_jobs_page.called, "跳 chat 后必须调用恢复"
    print("  PASS  i2 幽灵职位: 盲点→chat检测→记duplicate→恢复（兜底而非预判）")


def test_i3_scroll_scenario_first_job_full_pipeline():
    """集成：滚动后的第一次投递（idx=0，无恢复豁免）→ 指纹验证生效 + 点击顺序"""
    w = make_worker()
    with patch("app.core.worker.record_application"), \
         patch("app.core.worker.increment_daily_stat"):
        w._process_one_job(dict(JOB), iteration=10, idx=0)
    # 滚动后 idx=0：无 _skip_fp_check_next 豁免 → 指纹验证（2次截图）
    assert w._capture_detail_fp.call_count == 2, "滚动后第一个职位必须做点前/点后指纹比对"
    clicks = _describe_clicks(w)
    assert clicks[0].startswith("点击职位卡片"), "第一次动作是点卡片"
    print("  PASS  i3 滚动后首投: 指纹验证(2截图) + 点击顺序生效，无OCR延迟")


def test_i4_swallowed_click_skips_delivery():
    """集成：卡片点击被吞（指纹无变化）→ 重试一次仍无变化 → 跳过，不点立即沟通"""
    w = make_worker()
    w._capture_detail_fp = MagicMock(return_value=b"same-fp")
    w._detail_same = lambda a, b: True  # 面板始终无变化
    ret = w._process_one_job(dict(JOB), iteration=9, idx=2)
    assert ret is False
    clicks = _describe_clicks(w)
    # 卡片点击2次（初点+重试），之后立即停止
    assert len(clicks) == 2 and all("点击职位卡片" in c or "重试点击职位卡片" in c for c in clicks), \
        f"点击落空时应只重试卡片: {clicks}"
    # 立即沟通的缓存按钮一次都没点
    btn_calls = [c for c in w.browser.click_cached_button.call_args_list
                 if c.args[1] == "communicate"]
    assert len(btn_calls) == 0, "点击落空时不应点立即沟通"
    assert any(
        c.kwargs.get("skip_reason") == "no_position"
        for c in w._record_skip.call_args_list
    )
    print("  PASS  i4 点击被吞: 重试1次→仍无变化→记no_position跳过，不点立即沟通")


def test_i5_stay_button_blind_click():
    """集成：「留在此页」也用缓存坐标盲点，无任何验证"""
    w = make_worker()
    with patch("app.core.worker.record_application"), \
         patch("app.core.worker.increment_daily_stat"):
        w._process_one_job(dict(JOB), iteration=9, idx=0)
    stay_calls = [c for c in w.browser.click_cached_button.call_args_list
                  if c.args[1] == "stay"]
    assert len(stay_calls) == 1, "留在此页必须用缓存坐标点击一次"
    print("  PASS  i5 留在此页: 缓存坐标盲点，无验证")


if __name__ == "__main__":
    test_v1_no_ocr_during_delivery()
    test_v2_button_method_deleted()
    test_i1_card_click_always_precedes_communicate()
    test_i2_ghost_job_post_click_detection()
    test_i3_scroll_scenario_first_job_full_pipeline()
    test_i4_swallowed_click_skips_delivery()
    test_i5_stay_button_blind_click()
    print("\nALL TESTS PASSED")
