"""按钮坐标校准 API

校准方式：连续监听 5 次鼠标点击，记录点击坐标并自动保存。
用户在 Boss 直聘窗口直接操作，无需每步回到前端点「下一步」。

流程：
  前端点「开始校准」→ POST /record_all
  → 后端连续监听 5 次鼠标点击：
    第1次点击：第一个职位卡片（进入详情页）→ card_start
    第2次点击：第二个职位卡片（计算卡片高度）→ card_height = y2 - y1
    第3次点击：「立即沟通」按钮（弹出卡片）→ communicate_btn
    第4次点击：「留在此页」按钮（关闭弹窗）→ stay_btn
    第5次点击：「最新职位」Tab 按钮（职位来源切换）→ source_switch_btn
  → 自动计算 scroll_x（= card_start.x，左侧列表区域的 X 坐标）
  → 保存到 config/button_coords.yaml
"""
from __future__ import annotations

import ctypes
import time
from datetime import datetime
from pathlib import Path

import pyautogui
import yaml
from fastapi import APIRouter
from pydantic import BaseModel

from app.utils.logger import get_logger
from app.utils.paths import get_config_dir

logger = get_logger(__name__)

router = APIRouter(prefix="/calibrate", tags=["calibrate"])

_user32 = ctypes.windll.user32
_MK_LBUTTON = 0x01


class RecordAllRequest(BaseModel):
    timeout_per_step: int = 30
    interval: float = 1.5


class SaveRequest(BaseModel):
    card_start: list[int]
    communicate_btn: list[int]
    stay_btn: list[int]


def _wait_for_click(timeout: int) -> tuple[int, int] | None:
    """等待鼠标左键点击，返回点击坐标。超时返回 None。"""
    while _user32.GetAsyncKeyState(_MK_LBUTTON) & 0x8000:
        time.sleep(0.01)
    start = time.time()
    while time.time() - start < timeout:
        if _user32.GetAsyncKeyState(_MK_LBUTTON) & 0x8000:
            time.sleep(0.05)
            x, y = pyautogui.position()
            while _user32.GetAsyncKeyState(_MK_LBUTTON) & 0x8000:
                time.sleep(0.01)
            return x, y
        time.sleep(0.02)
    return None


@router.get("/status")
async def calibrate_status() -> dict:
    """检查是否已校准"""
    config_path = Path(get_config_dir()) / "button_coords.yaml"
    if config_path.exists():
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f)
            return {"calibrated": True, "config": data, "config_path": str(config_path)}
        except Exception as e:
            return {"calibrated": False, "error": str(e)}
    return {"calibrated": False, "config_path": str(config_path)}


@router.post("/record_all")
async def record_all_clicks(req: RecordAllRequest) -> dict:
    """连续监听 4 次鼠标点击，记录坐标并自动保存

    用户在前端点「开始校准」后，切到 Boss 直聘窗口依次操作：
      1. 点击列表中第一个职位卡片（进入详情页）
      2. 点击列表中第二个职位卡片（计算卡片高度，同时切换详情）
      3. 点击右侧「立即沟通」按钮（弹出卡片）
      4. 点击弹窗中「留在此页」按钮（关闭弹窗）

    校准完成后自动计算：
      - card_height = |y2 - y1|（卡片高度，用于推算其他卡片位置）
      - scroll_x = card_start.x（左侧列表区域 X 坐标，滚动时鼠标停这里）
    """
    steps = [
        ("card_start", "第一个职位卡片", "点击列表中第一个职位卡片"),
        ("card_second", "第二个职位卡片", "点击列表中第二个职位卡片（用于计算卡片高度）"),
        ("communicate_btn", "立即沟通", "在右侧详情页点击「立即沟通」按钮"),
        ("stay_btn", "留在此页", "弹窗出现后，点击「留在此页」按钮关闭弹窗"),
        ("source_switch_btn", "求职意向Tab", "点击职位列表上方第二个Tab（你的第一个求职意向，非「推荐」Tab），用于推荐到头时切换来源"),
    ]

    logger.info("===== 开始连续点击校准（5步）=====")
    raw_coords: dict[str, list[int]] = {}

    for i, (key, name, desc) in enumerate(steps):
        logger.info("校准步骤 %d/5: %s — 等待点击（超时 %ds）", i + 1, name, req.timeout_per_step)
        result = _wait_for_click(req.timeout_per_step)
        if result is None:
            logger.warning("步骤 %d/5(%s) 超时未点击", i + 1, name)
            return {
                "success": False,
                "error": f"步骤{i+1}「{name}」超时未点击",
                "step": i + 1,
                "coords_so_far": raw_coords,
            }
        raw_coords[key] = [result[0], result[1]]
        logger.info("✓ 步骤 %d/5(%s) 已记录: (%d, %d)", i + 1, name, result[0], result[1])
        # 不再 sleep，_wait_for_click 内部已等待按键释放，用户可以连续点击

    # 计算卡片高度
    card_start = raw_coords["card_start"]
    card_second = raw_coords["card_second"]
    card_height = abs(card_second[1] - card_start[1])
    if card_height < 50 or card_height > 500:
        logger.warning("卡片高度异常: %d，使用默认值 120", card_height)
        card_height = 120

    # scroll_x = card_start 的 X 坐标（左侧列表区域）
    scroll_x = card_start[0]

    logger.info("卡片高度: %d 像素, 滚动位置 X: %d", card_height, scroll_x)

    # 保存配置
    config_path = Path(get_config_dir()) / "button_coords.yaml"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config = {
        "card_start": card_start,
        "card_height": card_height,
        "scroll_x": scroll_x,
        "communicate_btn": raw_coords["communicate_btn"],
        "stay_btn": raw_coords["stay_btn"],
        "source_switch_btn": raw_coords.get("source_switch_btn"),
        "calibrated_at": datetime.now().isoformat(timespec="seconds"),
    }
    with open(config_path, "w", encoding="utf-8") as f:
        yaml.dump(config, f, allow_unicode=True, default_flow_style=False)

    logger.info(
        "===== 校准完成: card_start=%s, height=%d, scroll_x=%d, comm=%s, stay=%s, source=%s =====",
        card_start, card_height, scroll_x,
        raw_coords["communicate_btn"], raw_coords["stay_btn"],
        raw_coords.get("source_switch_btn"),
    )

    return {"success": True, "config": config, "config_path": str(config_path)}


@router.post("/save")
async def save_button_coords(req: SaveRequest) -> dict:
    """手动保存校准坐标"""
    config_path = Path(get_config_dir()) / "button_coords.yaml"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config = {
        "card_start": req.card_start,
        "communicate_btn": req.communicate_btn,
        "stay_btn": req.stay_btn,
        "calibrated_at": datetime.now().isoformat(timespec="seconds"),
    }
    try:
        with open(config_path, "w", encoding="utf-8") as f:
            yaml.dump(config, f, allow_unicode=True, default_flow_style=False)
        return {"success": True, "config_path": str(config_path), "config": config}
    except Exception as e:
        return {"success": False, "error": str(e)}
