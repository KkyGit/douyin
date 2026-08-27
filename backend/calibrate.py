"""按钮坐标手动校准工具

第一次运行时使用，引导用户手动点击三个关键位置，记录屏幕绝对坐标。
后续投递直接用缓存坐标 + 5像素随机偏移，无需 OCR/VLM 定位按钮。

使用方法：
    cd backend
    python calibrate.py

校准流程：
    1. 打开 Boss 直聘，导航到职位列表页（https://www.zhipin.com/web/geek/jobs）
    2. 将鼠标移到第一个职位卡片上 → 按回车记录坐标
    3. 点击该卡片进入详情页 → 将鼠标移到「立即沟通」按钮上 → 按回车记录坐标
    4. 点击「立即沟通」弹出卡片 → 将鼠标移到「留在此页」按钮上 → 按回车记录坐标
    5. 坐标自动保存到 config/button_coords.yaml

后续投递会自动加载配置，无需再次校准（除非换屏幕/分辨率）。
"""
from __future__ import annotations

import sys
from pathlib import Path

# 确保能导入项目模块
sys.path.insert(0, str(Path(__file__).parent))

import pyautogui
import yaml

from app.utils.logger import get_logger
from app.utils.paths import get_config_dir

logger = get_logger(__name__)


def record_mouse_position(prompt: str) -> tuple[int, int]:
    """引导用户将鼠标移到目标位置，按回车记录坐标

    Args:
        prompt: 提示文案

    Returns:
        (x, y) 屏幕绝对坐标
    """
    print(f"\n{'='*60}")
    print(f"  {prompt}")
    print(f"{'='*60}")
    input("  鼠标移到目标位置后，按回车键记录坐标...")

    x, y = pyautogui.position()
    print(f"  ✓ 已记录坐标: ({x}, {y})")
    return x, y


def calibrate() -> None:
    """执行手动校准流程"""

    print("\n")
    print("╔══════════════════════════════════════════════════════════╗")
    print("║          Boss 直聘自动投递 - 按钮坐标手动校准            ║")
    print("╚══════════════════════════════════════════════════════════╝")
    print()
    print("  请先打开 Boss 直聘并导航到职位列表页：")
    print("  https://www.zhipin.com/web/geek/jobs")
    print()
    print("  接下来将引导您完成 3 个步骤，每步只需：")
    print("    1. 将鼠标移到指定位置")
    print("    2. 按回车键记录坐标")
    print()

    # Step 1: 职位卡片起点坐标
    print("\n【步骤 1/3】记录职位卡片起点坐标")
    print("  请将鼠标移到列表中第一个职位卡片的位置（卡片中心）。")
    print("  这个坐标作为职位列表的起点，辅助推算其他卡片的位置。")
    card_x, card_y = record_mouse_position("移到第一个职位卡片中心 → 按回车")

    # Step 2: 立即沟通按钮坐标
    print("\n【步骤 2/3】记录「立即沟通」按钮坐标")
    print("  请点击刚才的职位卡片进入详情页。")
    print("  在详情页右侧找到「立即沟通」按钮，将鼠标移到按钮上。")
    comm_x, comm_y = record_mouse_position("移到「立即沟通」按钮中心 → 按回车")

    # Step 3: 留在此页按钮坐标
    print("\n【步骤 3/3】记录「留在此页」按钮坐标")
    print("  请点击「立即沟通」按钮，会弹出一个卡片。")
    print("  卡片上有两个按钮：「现在沟通」和「留在此页」。")
    print("  将鼠标移到「留在此页」按钮上。")
    stay_x, stay_y = record_mouse_position("移到「留在此页」按钮中心 → 按回车")

    # 汇总确认
    print("\n")
    print("╔══════════════════════════════════════════════════════════╗")
    print("║                    校准结果汇总                          ║")
    print("╠══════════════════════════════════════════════════════════╣")
    print(f"║  职位卡片起点: ({card_x:>5}, {card_y:>5})                        ║")
    print(f"║  立即沟通按钮: ({comm_x:>5}, {comm_y:>5})                        ║")
    print(f"║  留在此页按钮: ({stay_x:>5}, {stay_y:>5})                        ║")
    print("╚══════════════════════════════════════════════════════════╝")
    print()

    confirm = input("确认保存？(Y/n): ").strip().lower()
    if confirm and confirm != "y":
        print("已取消，坐标未保存。")
        return

    # 保存到配置文件
    config = {
        "card_start": [card_x, card_y],
        "communicate_btn": [comm_x, comm_y],
        "stay_btn": [stay_x, stay_y],
        "calibrated_at": str(__import__("datetime").datetime.now()),
    }

    config_path = Path(get_config_dir()) / "button_coords.yaml"
    config_path.parent.mkdir(parents=True, exist_ok=True)

    with open(config_path, "w", encoding="utf-8") as f:
        yaml.dump(config, f, allow_unicode=True, default_flow_style=False)

    print(f"\n✓ 坐标已保存到: {config_path}")
    print("  后续投递将自动加载此配置，无需再次校准。")
    print("  如需重新校准（换屏幕/分辨率），再次运行 python calibrate.py 即可。")


if __name__ == "__main__":
    calibrate()
