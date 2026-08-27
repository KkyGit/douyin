"""坐标计算修复的单元测试

覆盖：
1. _auto_fit_card_height：卡片高度自愈修正（本机实测场景 + 移植场景）
2. _calc_scroll_clicks：滚动量计算（真实卡片数 × 卡片高度）
3. _is_pos_in_window：越界校验
4. 端到端推演：修正后 idx=0..4 的点击坐标全部落在窗口内

运行：cd backend && E:\envs\boss_auto\python.exe tests\test_coord_fix.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.worker import DeliveryWorker


class StubBrowser:
    """只提供坐标计算所需接口的桩"""

    def __init__(self, rect=None, card_start=None):
        self._rect = rect
        self._cached_card_start = card_start
        self._cached_card_height = None

    def get_window_rect(self):
        return self._rect


def make_worker(rect, card_start, card_height):
    w = DeliveryWorker.__new__(DeliveryWorker)  # 跳过重型 __init__
    w.browser = StubBrowser(rect, card_start)
    w._card_height = card_height
    return w


# 本机实测场景：win_rect=(2552,-8,4488,1040), card_start=(3137,344),
# 校准 card_height=193（失真），真实约 160（截图自相关实测），VLM 每轮识别 5 张卡
REAL_RECT = (2552, -8, 4488, 1040)
REAL_START = (3137, 344)
N_JOBS = 5

passed, failed = [], []


def check(name, cond, detail=""):
    if cond:
        passed.append(name)
        print(f"  PASS  {name} {detail}")
    else:
        failed.append(name)
        print(f"  FAIL  {name} {detail}")


print("== 1. _auto_fit_card_height 自愈修正 ==")

# 1.1 本机实测场景：193 → ~154
w = make_worker(REAL_RECT, REAL_START, 193)
w._auto_fit_card_height(N_JOBS)
est = (1040 - 344) / (N_JOBS - 0.5)
check("1.1 失真值被修正到实测附近",
      abs(w._card_height - est) < 1 and 150 <= w._card_height <= 158,
      f"193 → {w._card_height} (期望≈{est:.0f}, 实测真实值≈160)")
check("1.2 修正值写回缓存供后续轮复用",
      w.browser._cached_card_height == w._card_height)

# 1.2 只下调不上调：VLM 漏识别（4 张但实际 5 张）时估算偏大，不得上修
w = make_worker(REAL_RECT, REAL_START, 155)
w._auto_fit_card_height(4)  # est=(1040-344)/3.5≈199 > 155
check("1.3 VLM 漏识别时不反向放大", w._card_height == 155,
      f"保持 155（估算 199 被忽略）")

# 1.3 单调收敛：连续多轮只取最小，不震荡
w = make_worker(REAL_RECT, REAL_START, 193)
w._auto_fit_card_height(5)   # → 154
h1 = w._card_height
w._auto_fit_card_height(4)   # 估算 199 > 154，忽略
check("1.4 多轮单调收敛不震荡", w._card_height == h1,
      f"第2轮后仍为 {w._card_height}")

# 1.4 移植场景：不同分辨率/窗口大小
# 1920x1080 全屏窗口，card_start_y=280，可见 5 卡 → est=(1080-280)/4.5≈177
w = make_worker((0, 0, 1920, 1080), (400, 280), 200)
w._auto_fit_card_height(5)
check("1.5 1080p 全屏窗口正确修正", w._card_height == int(800 / 4.5),
      f"200 → {w._card_height}")

# 2K 屏窗口 (0,0,2560,1440)，card_start_y=350，可见 6 卡 → est=(1440-350)/5.5≈198
w = make_worker((0, 0, 2560, 1440), (500, 350), 230)
w._auto_fit_card_height(6)
check("1.6 2K 窗口正确修正", w._card_height == int(1090 / 5.5),
      f"230 → {w._card_height}")

# 小窗口：可见 3 卡，est=(600-200)/2.5=160
w = make_worker((0, 0, 1280, 600), (300, 200), 190)
w._auto_fit_card_height(3)
check("1.7 小窗口正确修正", w._card_height == 160, f"190 → {w._card_height}")

# 1.5 边界保护：估算异常时跳过（窗口过小 → est < 100）
w = make_worker((0, 0, 1280, 400), (300, 200), 155)
w._auto_fit_card_height(3)  # est=(400-200)/2.5=80 < 100
check("1.8 估算过小(80px)时跳过不修正", w._card_height == 155)

# VLM 幻觉多报卡片（报 8 张实际 5 张）→ est=(1040-344)/7.5≈93 < 100 → 跳过
w = make_worker(REAL_RECT, REAL_START, 155)
w._auto_fit_card_height(8)
check("1.9 VLM 多报卡片时跳过不修正", w._card_height == 155)

# 无 card_start / 无窗口矩形 → 跳过
w = make_worker(REAL_RECT, None, 193)
w._auto_fit_card_height(5)
check("1.10 无 card_start 时跳过", w._card_height == 193)
w = make_worker(None, REAL_START, 193)
w._auto_fit_card_height(5)
check("1.11 无窗口矩形时跳过", w._card_height == 193)
w = make_worker(REAL_RECT, REAL_START, 193)
w._auto_fit_card_height(1)
check("1.12 卡片数<2 时跳过", w._card_height == 193)

print("== 2. _calc_scroll_clicks 滚动量 ==")

# 2.1 本机场景：5 卡 × 154px = 770px → ceil(6.42)=7 clicks=840px
w = make_worker(REAL_RECT, REAL_START, 154)
c = w._calc_scroll_clicks(5, all_skipped=False)
check("2.1 修正后滚动量完整覆盖全部可见卡", c * 120 >= 5 * 154,
      f"{c} clicks = {c*120}px ≥ 5卡需 770px（旧算法 6 clicks=720px 不够）")

# 旧失真值 193 × 4 卡（被低估的可见数）= 772px → 6 clicks：数值巧合接近但
# 旧问题在于可见数 4 是用失真 card_h 算出来的；新算法两者联动一致
w = make_worker(REAL_RECT, REAL_START, 193)
c_old = w._calc_scroll_clicks(4, all_skipped=False)
check("2.2 旧失真值下滚动量同样可算（联动一致）", c_old >= 3, f"{c_old} clicks")

# 2.2 全部重复时 ×1.5
w = make_worker(REAL_RECT, REAL_START, 154)
c1 = w._calc_scroll_clicks(5, all_skipped=False)
c2 = w._calc_scroll_clicks(5, all_skipped=True)
check("2.3 全部重复时滚动量×1.5", abs(c2 - c1 * 1.5) <= 1,
      f"正常 {c1} → 重复 {c2}")

# 2.3 空列表兜底：至少 3 clicks
w = make_worker(REAL_RECT, REAL_START, 154)
c = w._calc_scroll_clicks(0, all_skipped=False)
check("2.4 卡片数为 0 时兜底 ≥3 clicks", c == max(3, round(0 * 154 / 120)))

print("== 3. _is_pos_in_window 越界校验 ==")

w = make_worker(REAL_RECT, REAL_START, 154)
check("3.1 窗口内坐标通过", w._is_pos_in_window(3137, 344))
check("3.2 窗口内末尾卡片通过", w._is_pos_in_window(3137, 960))
check("3.3 越出底部被拦截（旧 bug 场景 y=1116>1040）",
      not w._is_pos_in_window(3137, 1116))
check("3.4 越出左侧被拦截", not w._is_pos_in_window(100, 500))
check("3.5 窗口矩形不可用时放行（不阻塞流程）",
      make_worker(None, REAL_START, 154)._is_pos_in_window(3137, 1116))

print("== 4. 端到端推演：本机实测参数下全链路 ==")

# 模拟运行时序：校准 193 → 首轮自愈 154 → 点击推算 → 滚动
w = make_worker(REAL_RECT, REAL_START, 193)
w._auto_fit_card_height(N_JOBS)  # 首轮修正
h = w._card_height

all_in = all(w._is_pos_in_window(REAL_START[0], REAL_START[1] + i * h)
             for i in range(N_JOBS))
check("4.1 修正后 idx=0..4 全部落在窗口内", all_in,
      f"h={h}, idx4 y={REAL_START[1]+4*h} < 1040（旧 h=193 时 y=1116 越界）")

# 相邻卡片点击不串卡：相邻点击点间距应小于一张真实卡高(160px)
max_gap = h
check("4.2 推算间距不超过真实卡片高度（点击不串到下一张卡）",
      max_gap <= 160, f"h={h} ≤ 160 真实值")

clicks = w._calc_scroll_clicks(N_JOBS, all_skipped=False)
check("4.3 滚动量 ≥ 一屏卡片总高度", clicks * 120 >= N_JOBS * h,
      f"{clicks} clicks={clicks*120}px ≥ {N_JOBS}×{h}={N_JOBS*h}px")

print()
print(f"结果: {len(passed)} 通过, {len(failed)} 失败")
if failed:
    print("失败项:", failed)
    sys.exit(1)
print("ALL TESTS PASSED")
