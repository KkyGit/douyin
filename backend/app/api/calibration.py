"""新机屏幕自适应自检接口

截一张当前抖音窗口图，跑一遍所有关键像素检测器，输出命中数与建议，
用于新机迁移时快速确认分辨率/缩放/DPI 是否适配，而不用先跑真实任务。
"""
from pathlib import Path

import numpy as np
from fastapi import APIRouter
from PIL import Image

from app.core.browser import BrowserController, _CANONICAL_WIDTH
from app.core.douyin_worker import DouyinWorker
from app.core.vlm import VLMEngine
from app.services.config_service import load_model_config
from app.utils.logger import get_logger

router = APIRouter(prefix="/calibration", tags=["calibration"])
logger = get_logger(__name__)


@router.post("/check")
def check_calibration() -> dict:
    """截取当前抖音窗口并输出关键像素检测命中报告（不点击；必要时还原最小化的窗口）"""
    browser = BrowserController()
    browser.bring_douyin_to_front()
    shot = browser.take_douyin_screenshot(filename="dy_calibration.png")
    if not shot or not Path(shot).exists():
        return {"ok": False, "error": "未找到抖音窗口或截图失败，请确认抖音已打开且窗口未最小化"}

    worker = DouyinWorker(
        vlm=VLMEngine(load_model_config()), browser=browser, dry_run=True
    )
    try:
        with Image.open(shot) as img:
            arr = np.asarray(img.convert("RGB"))
        h, w = arr.shape[:2]
        crop_path, _ox, _oy = worker._crop(shot, tuple(worker.crop["comment_panel"]))
        with Image.open(crop_path) as cimg:
            carr = np.asarray(cimg.convert("RGB"))
        avatars = worker._detect_comment_avatars_arr(carr)
        links = worker._detect_comment_expand_links_arr(carr, avatars)
        state = worker._classify_pixel_state_arr(arr)
        feed_icon = worker._detect_feed_comment_icon(shot)
        dm_input_send = worker._detect_dm_input_send(shot)
        fail_excl = worker._detect_dm_send_failure_arr(arr)
    except Exception as e:
        logger.warning("屏幕自检失败: %s", e)
        return {"ok": False, "error": f"检测异常: {e}", "screenshot": shot}

    rect = browser.get_douyin_window_rect()
    detections = {
        "pixel_state": state or "未命中(需 VLM)",
        "feed_comment_icon": list(feed_icon) if feed_icon else None,
        "comment_avatars": len(avatars),
        "expand_links": len(links),
        "dm_input_send_detected": dm_input_send is not None,
        "send_failure_exclamation": bool(fail_excl),
    }
    rect = browser.get_douyin_window_rect()
    rect_h = (rect[3] - rect[1]) if rect else 0
    window_health = "normal" if h >= 500 and rect_h >= 400 else "minimized_or_abnormal"
    hints: list[str] = []
    if window_health != "normal":
        hints.append(
            f"窗口高度异常（窗口矩形 {list(rect) if rect else None}，归一化截图 {w}x{h}）："
            "抖音窗口很可能被最小化，请先点任务栏抖音图标还原并最大化后重新自检"
        )
    if w != _CANONICAL_WIDTH:
        hints.append(f"截图已等比归一化到 {w}px（基准 {_CANONICAL_WIDTH}px），坐标会自动换算")
    if state == "comments" and not avatars:
        hints.append("评论区未检出头像：检查窗口是否最大化、显示缩放是否 100%、评论面板是否加载完成")
    if state == "feed" and not feed_icon:
        hints.append("视频页未检出右侧评论图标：检查窗口尺寸/缩放，或确认界面是否为视频流")
    if fail_excl and state == "dm":
        hints.append("检测到发送失败红色感叹号：当前私信发送未成功")
    if not state:
        hints.append("像素状态未命中，将回退远端 VLM；若频繁超时请检查网络")

    return {
        "ok": True,
        "screenshot": shot,
        "window_rect": list(rect) if rect else None,
        "screenshot_size": [w, h],
        "canonical_width": _CANONICAL_WIDTH,
        "coordinate_scale": browser._calibrated_scale,
        "window_health": window_health,
        "detections": detections,
        "hints": hints,
    }
