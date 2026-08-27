# -*- coding: utf-8 -*-
"""卡片网格像素检测的分辨率无关性测试

用合成截图（不同窗口尺寸/卡片高度/缩放比例）验证 _detect_card_grid：
- 卡片高度 100~260px 全区间正确检测（覆盖 1080p/2K/4K缩放/笔记本125% 等）
- 点击中心全部落在真实卡片区间内
- 超出合理范围（<100px 超小窗口）→ 返回 None 安全回退校准逻辑
"""
import sys, os, random, tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image
from app.core.worker import DeliveryWorker


def make_synthetic(win_w, win_h, card_h, n_cards, first_top, card_x_band):
    """合成 Boss 列表截图（贴近真实 UI 特征）

    - 页面灰背景(235)，卡片白色带逐像素噪声(220~255) → 卡内基线能量
    - 首卡上方填充筛选栏区域(带噪声，真实 Boss 该区域有搜索框/筛选chips)
    - 卡内不规则文字行(暗色随机块) → 周期性重复内容
    - 卡片间 8px 纯背景间隙 → 能量低谷(分隔线，真实 Boss 为浅色间隙无边框)
    """
    import numpy as np
    rng = np.random.default_rng(7)
    arr = np.full((win_h, win_w), 235, dtype=np.uint8)
    x0, x1 = card_x_band
    # 首卡上方的筛选栏区域（energetic，防止纯背景低谷产生幻影网格点）
    if first_top > 0:
        bar_h = min(first_top, 130)
        arr[first_top - bar_h:first_top, x0:x1] = rng.integers(215, 256, size=(bar_h, x1 - x0))
        # 筛选 chips（暗色小块）
        for cy in range(first_top - bar_h + 10, first_top - 10, 28):
            cx = x0 + 10
            while cx < x1 - 60:
                wseg = int(rng.integers(30, 80))
                arr[cy:cy + 12, cx:min(cx + wseg, x1)] = rng.integers(120, 190, size=(12, min(wseg, x1 - cx)))
                cx += wseg + 15
    for c in range(n_cards):
        top = first_top + c * card_h
        b = min(top + card_h - 8, win_h)  # 8px 间隙
        t = max(top, 0)
        if t >= b:
            continue
        # 卡片白底 + 噪声
        arr[t:b, x0:x1] = rng.integers(220, 256, size=(b - t, x1 - x0))
        # 不规则文字行
        for tr in (0.12, 0.38, 0.50, 0.79):
            ty = int(top + tr * card_h)
            if t <= ty < b - 1:
                x = x0 + 20
                while x < x1 - 20:
                    wseg = int(rng.integers(15, 60))
                    xe = min(x + wseg, x1 - 20)
                    arr[ty, x:xe] = rng.integers(60, 130, size=xe - x)
                    x = xe + int(rng.integers(10, 40))
    return Image.fromarray(arr)


def run_case(name, ww, wh, ch, ft, cx, band):
    class FB:
        _cached_card_start = (2552 + cx, -8 + 100)  # 任意窗口原点+点击列
        _cached_card_height = 151
        def get_window_rect(self):
            return (2552, -8, 2552 + ww, -8 + wh)

    w = DeliveryWorker.__new__(DeliveryWorker)
    w.browser = FB()
    w._card_height = 151

    img = make_synthetic(ww, wh, ch, 8, ft, band)
    p = os.path.join(tempfile.gettempdir(), f"syn_{ch}_{wh}.png")
    img.save(p)
    # 模拟 VLM 识别数 = 真实可见卡片数（点击中心在窗口内）
    real_tops = [ft + i * ch for i in range(8) if ft + i * ch + ch // 2 <= -8 + wh]
    n_jobs = len(real_tops)
    tops = w._detect_card_grid(p, n_jobs=n_jobs)

    if ch < 100:
        # 卡高超出搜索范围下限 → 自相关锁到倍频(2ch)，检测数 < VLM 数
        # → 数量检查触发（网格漏检判定）→ None 回退校准逻辑
        assert tops is None, f"{name}: card_h={ch} 超下限应回退, 实际 {tops}"
        print(f"{name}: card_h={ch} < 100, 倍频被 VLM 数量检查拦截 -> None 回退 [PASS]")
        return "fallback"

    assert tops is not None, f"{name}: 检测失败"
    det_h = w._card_height
    assert abs(det_h - ch) <= 3, f"{name}: 高度检测 {det_h} != 真实 {ch}"

    for t in tops:
        # 核心安全属性：点击中心必须落在某张真实卡片内
        # （首部幻影点 top 可能偏离真实网格 up to tol，但其点击中心
        #   数学上必然落在第一张真实卡片内，见 worker 最长链条注释）
        c = t + det_h // 2
        assert any(rt <= c < rt + ch for rt in real_tops), f"{name}: 点击中心 {c} 不在真实卡片内"
    print(f"{name}: 窗口{ww}x{wh} 真实h={ch} -> 检测h={det_h}, {len(tops)}张卡, 点击中心全部落卡 [PASS]")
    return "ok"


if __name__ == "__main__":
    cases = [
        ("1080p 全屏",       1936, 1048, 150, 213, 585, (420, 760)),
        ("1080p 小窗口",     1400,  800, 118,  90, 400, (250, 580)),
        ("2K 全屏",          2560, 1392, 200, 280, 780, (560, 1020)),
        ("4K 缩放150%",      1280,  693, 100,  55, 370, (200, 540)),
        ("笔记本 125%",      1536,  864, 135, 100, 460, (300, 640)),
        ("超小窗口(越界回退)", 1000,  600,  80,  60, 300, (150, 480)),
    ]
    ok = sum(1 for c in cases if run_case(*c) == "ok")
    print()
    print(f"ALL PASS ({ok} 个分辨率场景 + 1 个回退场景)")
