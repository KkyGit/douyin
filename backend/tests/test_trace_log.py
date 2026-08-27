# -*- coding: utf-8 -*-
"""鼠标操作埋点日志测试：action_trace.log 独立记录坐标计算+点击链路"""
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from unittest.mock import patch
from app.core.action import ActionExecutor, _cursor_pos
from app.utils.logger import get_trace_logger
from app.utils.paths import get_log_dir

TRACE_FILE = get_log_dir() / "action_trace.log"


def _read_trace_tail(n: int = 20) -> list[str]:
    if not TRACE_FILE.exists():
        return []
    with open(TRACE_FILE, "r", encoding="utf-8") as f:
        return [line.rstrip("\n") for line in f.readlines()[-n:]]


def test_t1_click_writes_trace():
    """click 埋点：含 target/actual/delta + 描述"""
    a = ActionExecutor(dry_run=True)
    a.click(100, 200, description="点击职位卡片(测试公司/AI工程师)")
    tail = _read_trace_tail()
    line = next((l for l in tail if "CLICK_DRYRUN" in l), "")
    assert "target=(100,200)" in line, f"target 缺失: {line}"
    assert "desc=点击职位卡片(测试公司/AI工程师)" in line
    assert "button=left" in line
    print("  PASS  t1 click 埋点: target/desc/button 齐全")


def test_t2_move_writes_trace():
    """move_to 埋点"""
    a = ActionExecutor(dry_run=True)
    a.move_to(3137, 344, description="移到第一个卡片")
    tail = _read_trace_tail()
    assert any("MOVE_DRYRUN" in l and "target=(3137,344)" in l for l in tail), \
        f"MOVE 埋点缺失: {tail[-3:]}"
    print("  PASS  t2 move 埋点: target 记录正确")


def test_t3_scroll_writes_trace():
    """scroll 埋点"""
    a = ActionExecutor(dry_run=True)
    a.scroll_down(clicks=7, description="iter-9-scroll")
    tail = _read_trace_tail()
    assert any("SCROLL_DRYRUN" in l and "clicks=-7" in l for l in tail), \
        f"SCROLL 埋点缺失: {tail[-3:]}"
    print("  PASS  t3 scroll 埋点: clicks 记录正确")


def test_t4_trace_not_in_root():
    """隔离性：埋点 logger propagate=False，不会刷进主日志"""
    trace = get_trace_logger("action-trace")
    assert trace.propagate is False, "必须 propagate=False 与主日志隔离"
    assert any("action_trace.log" in str(h.baseFilename) for h in trace.handlers), \
        "必须写入 action_trace.log 独立文件"
    print("  PASS  t4 独立文件 + propagate=False（不污染主日志）")


def test_t5_cursor_pos_readable():
    """_cursor_pos 在 Windows 上可读（actual 字段的数据源）"""
    pos = _cursor_pos()
    assert pos is not None and len(pos) == 2, f"GetCursorPos 失败: {pos}"
    print(f"  PASS  t5 真实鼠标位置可读: {pos}")


def test_t6_worker_calc_trace():
    """worker 坐标计算链路埋点：[YMATCH] + [CALC] 与点击 CLICK 同文件"""
    from test_y_match import make_y_match_worker, make_job

    w = make_y_match_worker()
    with patch("app.core.worker.record_application"), \
         patch("app.core.worker.increment_daily_stat"):
        w._process_one_job(make_job(3), iteration=1, idx=3)   # 晔生科技场景

    tail = _read_trace_tail(30)
    assert any("[YMATCH]" in l and "晔生科技" in l for l in tail), \
        f"[YMATCH] 埋点缺失: {tail[-5:]}"
    assert any("[CALC]" in l and "mode=ymatch" in l for l in tail), \
        f"[CALC] 埋点缺失: {tail[-5:]}"
    print("  PASS  t6 worker 计算链路: [YMATCH] + [CALC] mode=ymatch 均落盘")


if __name__ == "__main__":
    test_t1_click_writes_trace()
    test_t2_move_writes_trace()
    test_t3_scroll_writes_trace()
    test_t4_trace_not_in_root()
    test_t5_cursor_pos_readable()
    test_t6_worker_calc_trace()
    print("\nALL TRACE TESTS PASSED")
    print(f"trace 文件: {TRACE_FILE}")
