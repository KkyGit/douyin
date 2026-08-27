"""VLM / OCR 模型配置 API

对应前端「系统设置」页的模型配置模块。
OCR 路由提供 ollama/remote/local/disabled 四种模式配置。

路由：
- GET    /api/model/config    获取当前 VLM 配置
- PUT    /api/model/config    保存 VLM 配置（保存后重置引擎单例）
- POST   /api/model/test      基于当前已保存配置测试连接
- GET    /api/model/ocr       获取当前 OCR 配置
- PUT    /api/model/ocr       保存 OCR 配置（保存后重置 OCR 引擎单例）
- POST   /api/model/ocr/test  测试 OCR 连接
"""
from fastapi import APIRouter, HTTPException

from app.core.ocr import OCREngine, reset_default_ocr
from app.core.vlm import VLMEngine, reset_default_engine
from app.services.config_service import (
    load_model_config,
    load_ocr_config,
    save_model_config,
    save_ocr_config,
)

router = APIRouter(prefix="/model", tags=["model"])


@router.get("/config")
async def get_model_config() -> dict:
    """获取 VLM 配置

    返回 model_config.yaml 中 vlm 段的全部字段。
    若文件缺失，返回 mode=disabled 的默认结构。
    """
    return load_model_config()


@router.put("/config")
async def update_model_config(config: dict) -> dict:
    """保存 VLM 配置

    接收完整 vlm 配置对象，写入 model_config.yaml。
    保存后重置全局 VLM 引擎单例，下次调用自动用新配置重建。
    """
    if not isinstance(config, dict) or "mode" not in config:
        raise HTTPException(status_code=422, detail="配置必须包含 mode 字段")
    if config["mode"] not in ("ollama", "remote", "disabled"):
        raise HTTPException(status_code=422, detail=f"非法 mode: {config['mode']}")
    save_model_config(config)
    reset_default_engine()
    return {"success": True, "message": "VLM 配置已保存并重新加载"}


@router.post("/test")
async def test_model(config: dict | None = None) -> dict:
    """测试 VLM 配置的连接是否可用

    若请求体携带 config，则用其构造引擎（便于前端即时验证未保存的表单配置）；
    否则回退到已保存的 model_config.yaml。
    - ollama 模式：GET /api/tags 列出已安装模型，并校验配置的模型是否存在
    - remote 模式：发一条 ping 请求验证鉴权与可达性
    - disabled 模式：直接返回 success=True
    """
    cfg = config if config is not None else load_model_config()
    engine = VLMEngine(cfg)
    return engine.test_connection()


# ----------------- OCR 配置 -----------------


@router.get("/ocr")
async def get_ocr_config() -> dict:
    """获取 OCR 配置"""
    return load_ocr_config()


@router.put("/ocr")
async def update_ocr_config(config: dict) -> dict:
    """保存 OCR 配置

    保存后重置全局 OCR 引擎单例，下次调用自动用新配置重建。
    """
    if not isinstance(config, dict) or "mode" not in config:
        raise HTTPException(status_code=422, detail="配置必须包含 mode 字段")
    if config["mode"] not in ("disabled", "ollama", "remote", "local"):
        raise HTTPException(status_code=422, detail=f"非法 mode: {config['mode']}")
    save_ocr_config(config)
    reset_default_ocr()
    return {"success": True, "message": "OCR 配置已保存并重新加载"}


@router.post("/ocr/test")
async def test_ocr(config: dict | None = None) -> dict:
    """测试 OCR 配置的连接是否可用

    若请求体携带 config，则用其构造引擎（便于前端即时验证未保存的表单配置）；
    否则回退到已保存的 model_config.yaml。
    """
    cfg = config if config is not None else load_ocr_config()
    engine = OCREngine(cfg)
    return engine.test_connection()
