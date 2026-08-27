"""配置服务

统一管理三类配置的读写：
- default.yaml      : 评分规则 + 投递参数 + 预设方向
- blacklist.yaml    : 外包公司黑名单
- model_config.yaml : VLM 模型配置

所有方法返回字典，调用方自行结构化。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from app.utils.logger import get_logger
from app.utils.paths import get_config_dir

logger = get_logger(__name__)


# ----------------- 内部工具 -----------------


def _read_yaml(filename: str) -> dict:
    """读取 config 目录下的 yaml 文件，文件不存在返回空字典"""
    path = get_config_dir() / filename
    if not path.exists():
        logger.warning("配置文件不存在: %s", path)
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
        return data or {}
    except Exception as e:
        logger.error("读取 %s 失败: %s", filename, e)
        return {}


def _write_yaml(filename: str, data: dict) -> Path:
    """写入 yaml，保留中文（allow_unicode）"""
    path = get_config_dir() / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        yaml.safe_dump(
            data,
            f,
            allow_unicode=True,
            sort_keys=False,
            default_flow_style=False,
        )
    logger.info("配置已保存: %s", path)
    return path


# ----------------- 默认配置 -----------------


def load_default_config() -> dict:
    """读取 default.yaml 全部内容"""
    return _read_yaml("default.yaml")


def save_default_config(config: dict) -> Path:
    """保存 default.yaml"""
    return _write_yaml("default.yaml", config)


# ----------------- 黑名单 -----------------


def load_blacklist() -> dict:
    """读取 blacklist.yaml"""
    return _read_yaml("blacklist.yaml").get("blacklist", {})


def get_blacklist_companies() -> list[str]:
    """便捷：获取黑名单公司列表"""
    return load_blacklist().get("companies", []) or []


def get_blacklist_keywords() -> list[str]:
    """便捷：获取黑名单关键词列表"""
    return load_blacklist().get("keywords", []) or []


# ----------------- 模型配置 -----------------


def load_model_config() -> dict:
    """读取 model_config.yaml 中的 vlm 段"""
    return _read_yaml("model_config.yaml").get("vlm", {"mode": "disabled"})


def save_model_config(vlm_config: dict) -> Path:
    """保存 model_config.yaml（仅 vlm 段）"""
    full = _read_yaml("model_config.yaml")
    full["vlm"] = vlm_config
    return _write_yaml("model_config.yaml", full)


def load_ocr_config() -> dict:
    """读取 model_config.yaml 中的 ocr 段"""
    return _read_yaml("model_config.yaml").get(
        "ocr", {"mode": "disabled"}
    )


def save_ocr_config(ocr_config: dict) -> Path:
    """保存 model_config.yaml（仅 ocr 段）"""
    full = _read_yaml("model_config.yaml")
    full["ocr"] = ocr_config
    return _write_yaml("model_config.yaml", full)


# ----------------- 预设方向 -----------------


def load_presets() -> dict:
    """读取预设方向模板"""
    return load_default_config().get("presets", {}) or {}


def get_preset(name: str) -> dict | None:
    """获取指定预设"""
    return load_presets().get(name)


# ----------------- 投递参数便捷访问 -----------------


def get_delivery_params() -> dict:
    """获取投递参数（每日上限/去重天数/批次间隔等）"""
    return load_default_config().get("delivery", {})


def get_scoring_config() -> dict:
    """获取评分配置（base_score/threshold/positive/negative）"""
    return load_default_config().get("scoring", {})
