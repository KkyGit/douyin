"""配置管理 API

路由：
- GET  /api/config   获取当前配置
- PUT  /api/config   保存配置（必须包含 douyin 段）
"""
from fastapi import APIRouter, HTTPException

from app.services.config_service import load_default_config, save_default_config

config_router = APIRouter(prefix="/config", tags=["config"])


@config_router.get("")
async def get_config() -> dict:
    """获取当前抖音评论私信配置"""
    return load_default_config()


@config_router.put("")
async def update_config(config: dict) -> dict:
    """整体替换默认配置（保留 douyin 段）"""
    if not isinstance(config, dict):
        raise HTTPException(status_code=422, detail="配置必须为 JSON 对象")
    if "douyin" not in config:
        raise HTTPException(status_code=422, detail="缺少必需字段: douyin")
    save_default_config(config)
    return {"success": True, "message": "配置已保存"}
