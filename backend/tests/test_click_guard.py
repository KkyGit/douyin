# -*- coding: utf-8 -*-
"""点击落点守卫测试：假投递根治（2026-08-27 事件回归）

场景：用户点「停止」后手在鼠标上 → 程序点击被拖走（delta 175px）
     → 旧版记「投递成功」= 假投递。
修复：action.click 落点校验 + 重试；worker 步骤2 失败记 click_failed。
"""
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.action import ActionExecutor


def test_1_click_drift_retry_then_fail():
    """落点持续被拖走：重试一次仍漂移 → 返回 False（不记成功）"""
    a = ActionExecutor(dry_run=False)
    calls = {"n": 0}

    def fake_pos():
        # 每次读位置都返回远离目标的坐标（模拟用户手拖住鼠标）
        calls["n"] += 1
        return (1000, 2000)

    with patch("app.core.action._cursor_pos", side_effect=fake_pos), \
         patch("app.core.action._win32_click") as wc, \
         patch("app.core.action.logger"):
        ok = a.click(4420, 764, description="立即沟通-已验证(中科智城)")
    assert ok is False, "重试后仍漂移必须返回 False"
    assert wc.call_count == 2, "必须自动重试一次"
    print("  PASS  1 持续漂移: 重试1次后返回False，不产生假成功")


def test_2_click_drift_once_then_recover():
    """首次漂移但重试时稳住：返回 True（重试成功）"""
    a = ActionExecutor(dry_run=False)
    seq = [(4245, 840), (4420, 764)]  # 第一次被拖走，重试时鼠标归位

    with patch("app.core.action._cursor_pos", side_effect=lambda: seq.pop(0) if seq else (4420, 764)), \
         patch("app.core.action._win32_click") as wc, \
         patch("app.core.action.logger"):
        ok = a.click(4420, 764, description="立即沟通")
    assert ok is True
    assert wc.call_count == 2, "漂移后应重试"
    print("  PASS  2 漂移后恢复: 重试成功返回True")


def test_3_click_normal():
    """正常点击（无漂移）不受影响，单次点击"""
    a = ActionExecutor(dry_run=False)
    with patch("app.core.action._cursor_pos", return_value=(4420, 764)), \
         patch("app.core.action._win32_click") as wc, \
         patch("app.core.action.logger"):
        ok = a.click(4420, 764, description="立即沟通")
    assert ok is True
    assert wc.call_count == 1, "无漂移不应重试"
    print("  PASS  3 正常点击: 单次执行无重试")


def test_4_worker_click_failed_not_recorded_as_applied():
    """集成：步骤2 点击失败 → 记 click_failed 跳过，不写投递成功"""
    from tests.test_btn_verify import make_worker, JOB, _describe_clicks

    w = make_worker()
    # 无缓存坐标 → VLM 兜底定位路径 → action.click 落点漂移失败
    w.browser._cached_communicate_btn = None
    w.browser.take_window_screenshot.return_value = "detail.png"
    w.vlm.find_button_accurate.return_value = {"found": True, "button_center": [100, 100]}
    w.browser.screenshot_to_screen.return_value = (4420, 764)
    skips = []
    w._record_skip = lambda *args, **kw: skips.append(kw.get("skip_reason"))

    with patch.object(w.action, "click", return_value=False) as mc, \
         patch("app.core.worker.record_application") as ra, \
         patch("app.core.worker.increment_daily_stat"):
        w._process_one_job(dict(JOB), iteration=1, idx=0)

    assert mc.called, "步骤2 必须执行点击"
    assert ra.call_count == 0, "点击失败绝不能写投递记录（防假投递）"
    assert skips == ["click_failed"], f"应记 click_failed 跳过，实际 {skips}"
    print("  PASS  4 假投递根治: 点击失败→click_failed跳过，record_application零调用")


def test_5_doc_exists():
    """基本流程文档已建立（用户要求：改投递相关代码前先看一眼）"""
    doc = Path(__file__).resolve().parents[2] / "docs" / "basic_flow.md"
    assert doc.exists(), "docs/basic_flow.md 必须存在"
    text = doc.read_text(encoding="utf-8")
    assert "三步投递基本法" in text
    assert "click_failed" in text
    assert "返回值必须接收" in text
    print("  PASS  5 基本流程文档存在且包含铁律")


if __name__ == "__main__":
    test_1_click_drift_retry_then_fail()
    test_2_click_drift_once_then_recover()
    test_3_click_normal()
    test_4_worker_click_failed_not_recorded_as_applied()
    test_5_doc_exists()
    print("\nALL CLICK-GUARD TESTS PASSED")
