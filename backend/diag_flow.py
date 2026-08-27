"""端到端点击流程诊断

模拟 worker 三步流程，每步打印坐标 + 保存截图，排查「消息没发送」根因：
  1. 截图职位列表 → VLM recognize_jobs → 第一个职位 card_center
  2. 点击卡片 → 截图详情页 → VLM find_button「立即沟通」
  3. 点击立即沟通 → 截图弹窗 → VLM find_button「现在沟通」/「留在此页」
  4. 不自动点弹窗按钮，仅打印坐标，让用户观察弹窗是否出现

用 E:\\envs\\boss_auto\\python.exe 运行。
"""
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
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from app.core.browser import get_default_browser
from app.core.vlm import get_default_engine
from app.core.ocr import get_default_ocr
from app.core.action import ActionExecutor


def step(msg):
    print(f"\n===== {msg} =====")


def main():
    b = get_default_browser()
    vlm = get_default_engine()
    ocr = get_default_ocr()
    act = ActionExecutor(dry_run=False)
    print(f"VLM mode={vlm.mode}, OCR mode={ocr.mode}")

    if vlm.mode == "disabled":
        print("FAIL: VLM disabled，无法测试")
        return

    # 前置窗口
    if not b.bring_to_front():
        print("FAIL: 无法前置 Boss 窗口")
        return
    time.sleep(1)

    # ---- Step 0: 确认在职位推荐页（导航栏「职位」为绿色 active）----
    step("Step0: 确认当前在职位推荐页")
    if not b.ensure_on_jobs_page(vlm, act):
        print("FAIL: 未能在职位推荐页确认，请手动切换到职位页后重试")
        return
    print("OK: 已确认在职位推荐页")

    # ---- Step 1: 职位列表 ----
    step("Step1: 截图职位列表 + VLM 识别")
    shot1 = b.take_window_screenshot(filename="diag_flow_list.png")
    print(f"list_screenshot = {shot1}")
    r1 = vlm.recognize_jobs(shot1)
    if "error" in r1:
        print(f"VLM recognize_jobs 失败: {r1['error']}")
        print(f"raw: {r1.get('raw','')[:200]}")
        return
    jobs = r1.get("jobs", []) or []
    print(f"识别到 {len(jobs)} 个职位")
    if not jobs:
        print("FAIL: 未识别到职位，请确认页面在职位推荐页")
        return
    for i, j in enumerate(jobs[:3]):
        print(f"  [{i}] {j.get('company','')} / {j.get('title','')} center={j.get('card_center')}")
    job = jobs[0]
    card = job.get("card_center")
    if not card or len(card) != 2:
        print(f"FAIL: 第一个职位无 card_center: {job}")
        return
    card_sx, card_sy = int(card[0]), int(card[1])
    card_x, card_y = b.screenshot_to_screen(card_sx, card_sy)
    print(f"第一个职位: {job.get('company','')} / {job.get('title','')}")
    print(f"  card_shot = ({card_sx},{card_sy})  -> screen = ({card_x},{card_y})")

    # ---- Step 2: 点击卡片 ----
    step("Step2: 点击职位卡片（进入详情）")
    ok = act.click(card_x, card_y, description=f"点击卡片({job.get('company','')})")
    print(f"click result = {ok}")
    print(">>> 等待 3s 详情页加载，请观察浏览器是否进入详情页")
    time.sleep(3)

    shot2 = b.take_window_screenshot(filename="diag_flow_detail.png")
    print(f"detail_screenshot = {shot2}")

    # ---- Step 3: VLM+OCR 找「立即沟通」----
    step("Step3: VLM+OCR 在详情页找「立即沟通」")
    r3 = vlm.find_button_accurate(shot2, "立即沟通", ocr_engine=ocr, crop_ratio=(0.5, 0, 1, 1))
    print(f"find_button_accurate(立即沟通) = {r3}")
    if not r3.get("found") or not r3.get("button_center"):
        print("FAIL: 未找到「立即沟通」按钮")
        print(">>> 可能原因: 1)详情页未加载 2)按钮文字不同 3)VLM 误判")
        print(">>> 请查看 diag_flow_detail.png 确认详情页内容")
        # 尝试 ESC 返回
        act.press_key("Escape")
        return
    btn_sx, btn_sy = int(r3["button_center"][0]), int(r3["button_center"][1])
    btn_x, btn_y = b.screenshot_to_screen(btn_sx, btn_sy)
    print(f"  btn_shot = ({btn_sx},{btn_sy})  -> screen = ({btn_x},{btn_y})  source={r3.get('source')}")

    # ---- Step 4: 点击立即沟通 ----
    step("Step4: 点击「立即沟通」")
    ok = act.click(btn_x, btn_y, description="立即沟通(诊断)")
    print(f"click result = {ok}")
    print(">>> 等待 2s 弹窗出现，请观察浏览器是否弹出「是否立即沟通」对话框")
    time.sleep(2)

    shot3 = b.take_window_screenshot(filename="diag_flow_popup.png")
    print(f"popup_screenshot = {shot3}")

    # ---- Step 5: VLM+OCR 找弹窗按钮 ----
    step("Step5: VLM+OCR 在弹窗截图找「现在沟通」和「留在此页」")
    r_now = vlm.find_button_accurate(shot3, "现在沟通", ocr_engine=ocr, crop_ratio=(1/3, 1/3, 2/3, 2/3))
    r_stay = vlm.find_button_accurate(shot3, "留在此页", ocr_engine=ocr, crop_ratio=(1/3, 1/3, 2/3, 2/3))
    print(f"find_button_accurate(现在沟通) = {r_now}")
    print(f"find_button_accurate(留在此页) = {r_stay}")

    if r_now.get("found") and r_now.get("button_center"):
        bx, by = int(r_now["button_center"][0]), int(r_now["button_center"][1])
        sx, sy = b.screenshot_to_screen(bx, by)
        print(f"  现在沟通: shot=({bx},{by}) -> screen=({sx},{sy})")
    if r_stay.get("found") and r_stay.get("button_center"):
        bx, by = int(r_stay["button_center"][0]), int(r_stay["button_center"][1])
        sx, sy = b.screenshot_to_screen(bx, by)
        print(f"  留在此页: shot=({bx},{by}) -> screen=({sx},{sy})")

    print("\n===== 诊断结束 =====")
    print("请查看以下截图对比：")
    print(f"  1. 列表页: {shot1}")
    print(f"  2. 详情页: {shot2}")
    print(f"  3. 弹窗页: {shot3}")
    print(">>> 关键判断：弹窗页(diag_flow_popup.png) 是否真的显示了弹窗？")
    print(">>> 若无弹窗 → 「立即沟通」未点到（VLM 坐标错 或 按钮在iframe）")
    print(">>> 若有弹窗但 VLM 未识别 → VLM 识别问题")
    print(">>> 弹窗未自动点击，请手动关闭或观察后处理")


if __name__ == "__main__":
    main()
