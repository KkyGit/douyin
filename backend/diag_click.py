"""点击坐标诊断脚本

排查「点留在此页但消息没发送」问题：
1. 检查 DPI awareness 是否生效（截图尺寸 vs 窗口 rect 尺寸）
2. 验证 screenshot_to_screen 坐标转换
3. 模拟一次点击流程并打印每步坐标
"""
# 必须最先设置 DPI awareness（模拟后端进程启动）
try:
    import ctypes
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
except Exception:
    pass

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from app.core.browser import get_default_browser
from PIL import Image


def main():
    b = get_default_browser()

    # 1. 窗口检测
    hwnd = b.find_boss_window()
    print(f"[1] hwnd = {hwnd}")
    if not hwnd:
        print("FAIL: 未找到 Boss 窗口")
        return
    title = b.get_window_title()
    print(f"[1] title = {title!r}")

    # 2. 窗口 rect
    rect = b.get_window_rect()
    print(f"[2] window_rect = {rect}  (left,top,right,bottom)")
    if not rect:
        print("FAIL: 获取窗口 rect 失败")
        return
    w_logical = rect[2] - rect[0]
    h_logical = rect[3] - rect[1]
    print(f"[2] window_logical_size = {w_logical} x {h_logical}")

    # 3. DPI scale
    scale = b._get_dpi_scale()
    print(f"[3] dpi_scale = {scale}  (1.0 = 96dpi, 1.25 = 120dpi, 1.5 = 144dpi)")

    # 4. 截图
    shot = b.take_window_screenshot(filename="diag_click.png")
    img = Image.open(shot)
    print(f"[4] screenshot_size = {img.size}  (物理像素)")
    w_shot, h_shot = img.size

    # 5. 关键判断：截图尺寸 vs 窗口 rect 尺寸
    # DPI-aware: 两者应一致
    # 非 DPI-aware: 截图(物理) > rect(逻辑)，比值 = scale
    size_match = (w_shot == w_logical) and (h_shot == h_logical)
    ratio_w = w_shot / w_logical if w_logical else 0
    ratio_h = h_shot / h_logical if h_logical else 0
    print(f"[5] size_match = {size_match}")
    print(f"[5] screenshot/rect ratio = {ratio_w:.3f} x {ratio_h:.3f}")
    if size_match:
        print("[5] OK: DPI-aware 生效，截图与 rect 均为物理像素，坐标转换无需校正")
    else:
        print(f"[5] WARN: 尺寸不一致！截图是物理像素，rect 是逻辑像素")
        print(f"[5]       screenshot_to_screen 的 scale={scale} 兜底校正将生效")

    # 6. 坐标转换验证：窗口中心
    cx_shot = w_shot // 2
    cy_shot = h_shot // 2
    cx_screen, cy_screen = b.screenshot_to_screen(cx_shot, cy_shot)
    # 期望：rect 左上角 + 截图中心（若 scale 校正，需除以 scale）
    if size_match:
        expected = (rect[0] + cx_shot, rect[1] + cy_shot)
    else:
        expected = (rect[0] + int(cx_shot / scale), rect[1] + int(cy_shot / scale))
    print(f"[6] shot_center=({cx_shot},{cy_shot}) -> screen=({cx_screen},{cy_screen})")
    print(f"[6] expected_screen={expected}")
    print(f"[6] coord_match = {(cx_screen, cy_screen) == expected}")

    # 7. 输出 SetCursorPos 的实际目标（验证多屏负坐标）
    print(f"[7] SetCursorPos target = ({cx_screen}, {cy_screen})")
    print(f"[7] 多屏提示: 若为负数表示在左侧副屏，正常")


if __name__ == "__main__":
    main()
