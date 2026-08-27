# -*- coding: utf-8 -*-
"""Y 坐标匹配测试：修复「网格幻影卡导致 idx 整体错位」（识别晔生科技点到易唐信）

复现 2026-08-27 实际日志场景：
  VLM 识别 5 个职位，网格检测 6 张卡（首卡 top=169 为幻影），
  位置索引对齐 → idx=3 晔生科技点击 grid[3]=595（易唐信的卡）。
Y 匹配修复后：晔生科技的 card_center 应匹配真实卡 top=747（grid#4）。
"""
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from unittest.mock import patch
from test_btn_verify import make_worker, _describe_clicks

# 复刻真实日志：窗口 rect=(2552,-8,4488,1040)，card_h=150，
# 网格 6 张卡（首卡 top=169 是幻影），真实卡片 top = [319,465,595,747,897]
PHANTOM_GRID = [169, 319, 465, 595, 747, 897]
CARD_H = 150
COMPANIES = ["与华共道", "未龙科技", "易唐信", "晔生科技", "天能电池"]


def make_y_match_worker():
    w = make_worker()
    w._card_tops = list(PHANTOM_GRID)
    w._card_height = CARD_H
    w._jobs_y_matchable = True
    return w


def make_job(idx: int) -> dict:
    """第 idx 个职位：card_center（裁剪图坐标）换算后中心 = 真实卡中心"""
    real_tops = [319, 465, 595, 747, 897]
    screen_center = real_tops[idx] + CARD_H // 2   # 屏幕 Y
    wt = -8                                          # 窗口顶
    crop_dy = 73                                      # 裁剪偏移（实测日志）
    vlm_center_y = screen_center - wt - crop_dy      # 反推 VLM 裁剪图坐标
    return {
        "company": COMPANIES[idx], "title": "AI工程师", "salary": "20-30K",
        "city": "深圳", "tags": ["大模型"],
        "card_center": [400, vlm_center_y],
        "_center_screen_y": screen_center,   # 主循环已标注的屏幕中心
    }


def test_y1_phantom_card_not_clicked():
    """幻影网格卡不参与点击：晔生科技(idx=3) 必须匹配真实卡 top=747 而非 grid[3]=595"""
    w = make_y_match_worker()
    with patch("app.core.worker.record_application"), \
         patch("app.core.worker.increment_daily_stat"):
        ret = w._process_one_job(make_job(3), iteration=1, idx=3)
    assert ret is False
    # 第一击是卡片点击，Y 必须落在真实卡 [747, 897] 的中心 822 附近（±2 随机偏移）
    card_click = w.action.click.call_args_list[0]
    x, y = card_click.args[0], card_click.args[1]
    assert "点击职位卡片(晔生科技" in card_click.kwargs.get("description", "")
    assert abs(y - (747 + CARD_H // 2)) <= 2, \
        f"晔生科技应点击 top=747 卡中心 822, 实际点击 y={y}（旧bug会点到595=易唐信的卡）"
    assert abs(x - 3137) <= 5
    print("  PASS  y1 幻影卡错位修复: idx=3 匹配 grid#4(top=747) 而非 grid[3](top=595)")


def test_y2_each_job_matches_own_card():
    """5 个职位各自匹配自己的卡（含 idx=0 首卡也匹配真实卡而非幻影）"""
    for idx in range(5):
        w = make_y_match_worker()
        with patch("app.core.worker.record_application"), \
             patch("app.core.worker.increment_daily_stat"):
            w._process_one_job(make_job(idx), iteration=1, idx=idx)
        card_click = w.action.click.call_args_list[0]
        y = card_click.args[1]
        real_tops = [319, 465, 595, 747, 897]
        expect = real_tops[idx] + CARD_H // 2
        assert abs(y - expect) <= 2, \
            f"{COMPANIES[idx]}(idx={idx}) 应点自己卡中心 {expect}, 实际 {y}"
    print("  PASS  y2 5个职位全部匹配各自真实卡片（首卡不落幻影 169）")


def test_y3_hallucination_job_skipped():
    """VLM 幻觉职位（center 远离所有网格卡）→ 匹配失败安全跳过，不点击"""
    w = make_y_match_worker()
    job = make_job(0)
    job["_center_screen_y"] = 2000   # 屏幕底部之外，无卡可匹配
    job["company"] = "幻觉公司"
    ret = w._process_one_job(job, iteration=1, idx=0)
    assert ret is False
    assert w.action.click.call_count == 0, "匹配失败绝不能点击"
    assert any(
        c.kwargs.get("skip_reason") == "no_position"
        for c in w._record_skip.call_args_list
    ), "必须记 no_position 跳过"
    print("  PASS  y3 幻觉职位: Y匹配失败 → no_position 跳过，零点击")


def test_y4_partial_matched_card_skipped():
    """匹配到的卡半截（中心落窗口顶部 UI 区）→ 跳过该职位"""
    w = make_y_match_worker()
    w._card_tops = [20, 319, 465, 595, 747, 897]   # 首卡 top=20 → 中心 95 < 182
    job = make_job(0)
    job["_center_screen_y"] = 95
    ret = w._process_one_job(job, iteration=1, idx=0)
    assert ret is False
    assert w.action.click.call_count == 0, "半截卡不可靠，不应点击"
    assert any(
        c.kwargs.get("skip_reason") == "no_position"
        for c in w._record_skip.call_args_list
    )
    print("  PASS  y4 匹配卡半截: 中心y=95 < 窗口顶+190 → 跳过")


def test_y5_positional_fallback_unchanged():
    """VLM 未返回 card_center（旧模式）→ 位置索引逻辑保持不变"""
    w = make_y_match_worker()
    w._jobs_y_matchable = False
    job = make_job(2)
    job.pop("card_center", None)
    job.pop("_center_screen_y", None)
    with patch("app.core.worker.record_application"), \
         patch("app.core.worker.increment_daily_stat"):
        w._process_one_job(job, iteration=1, idx=2)
    card_click = w.action.click.call_args_list[0]
    y = card_click.args[1]
    # 位置模式：idx=2 → grid[2]=465 → 中心 540
    assert abs(y - (465 + CARD_H // 2)) <= 2, f"位置模式 idx=2 应点 grid[2] 中心 540, 实际 {y}"
    print("  PASS  y5 无 card_center 时位置索引兜底逻辑不变（无回归）")


def test_y6_half_card_error_snaps():
    """VLM 半卡误差（y 落在两卡中心正中间，超容差但职位在网格内）→ 就近吸附继续投，不再误杀 no_position

    复现 2026-08-27 实际日志：中康数字 center_y=496，网格卡中心 [422, 572]，
    距离 74/76 均超容差 67.5 → 旧逻辑误记 no_position 跳过（职位是真的）
    """
    w = make_y_match_worker()
    w._card_tops = [197, 347, 497, 647, 797, 947]   # 复刻实际日志网格
    job = make_job(1)
    job["company"] = "中康数字科技有限公司"
    job["_center_screen_y"] = 496                    # 复刻实际日志：两卡中心正中间
    with patch("app.core.worker.record_application"), \
         patch("app.core.worker.increment_daily_stat"):
        ret = w._process_one_job(job, iteration=2, idx=1)
    assert ret is False
    # 不再记 no_position（半卡误差吸附继续投）
    assert not any(
        c.kwargs.get("skip_reason") == "no_position"
        for c in w._record_skip.call_args_list
    ), "半卡误差在网格内必须吸附继续投，不能记 no_position"
    card_click = w.action.click.call_args_list[0]
    y = card_click.args[1]
    # 就近吸附卡#1(top=347) → 中心 422（496 距 422 为 74，距 572 为 76）
    assert abs(y - (347 + CARD_H // 2)) <= 2, f"应吸附最近卡#1 中心 422, 实际 {y}"
    print("  PASS  y6 半卡误差吸附: y=496 落两卡中间 → 吸附卡#1(422) 继续投递")


def test_y7_true_hallucination_still_skipped():
    """真幻觉（y 超出网格范围）→ 仍然安全跳过 no_position"""
    w = make_y_match_worker()
    job = make_job(0)
    job["company"] = "真幻觉公司"
    job["_center_screen_y"] = 2000                    # 网格末卡底 897+150=1047 之外
    ret = w._process_one_job(job, iteration=2, idx=0)
    assert ret is False
    assert w.action.click.call_count == 0
    assert any(
        c.kwargs.get("skip_reason") == "no_position"
        for c in w._record_skip.call_args_list
    ), "网格外幻觉职位必须跳过"
    print("  PASS  y7 真幻觉: y=2000 超出网格 → no_position 跳过保留")


if __name__ == "__main__":
    test_y1_phantom_card_not_clicked()
    test_y2_each_job_matches_own_card()
    test_y3_hallucination_job_skipped()
    test_y4_partial_matched_card_skipped()
    test_y5_positional_fallback_unchanged()
    test_y6_half_card_error_snaps()
    test_y7_true_hallucination_still_skipped()
    print("\nALL Y-MATCH TESTS PASSED")
