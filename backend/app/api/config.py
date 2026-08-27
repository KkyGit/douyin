"""配置管理 + 评分预览 API

对应方案第十一节「配置管理」+「评分预览」。

路由：
- GET    /api/config            获取当前配置
- PUT    /api/config            保存配置
- GET    /api/config/presets    获取预设方向
- POST   /api/score/preview     评分预览
"""
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.core.filter import get_default_filter, reset_default_filter
from app.core.scorer import get_default_scorer, reset_default_scorer
from app.services.config_service import (
    load_default_config,
    save_default_config,
    load_presets,
)

config_router = APIRouter(prefix="/config", tags=["config"])
score_router = APIRouter(prefix="/score", tags=["score"])


# ----------------- 配置读写 -----------------


@config_router.get("")
async def get_config() -> dict:
    """获取当前投递配置"""
    return load_default_config()


@config_router.put("")
async def update_config(config: dict) -> dict:
    """整体替换默认配置

    保存后重置 scorer/filter 单例，下次调用自动重新加载。
    """
    if not isinstance(config, dict):
        raise HTTPException(status_code=422, detail="配置必须为 JSON 对象")
    for section in ("scoring", "delivery"):
        if section not in config:
            raise HTTPException(status_code=422, detail=f"缺少必需字段: {section}")
    save_default_config(config)
    reset_default_scorer()
    reset_default_filter()
    return {"success": True, "message": "配置已保存并重新加载"}


# ----------------- 预设方向 -----------------


@config_router.get("/presets")
async def get_presets() -> dict:
    """获取所有预设方向模板"""
    presets = load_presets()
    return {"presets": presets, "names": list(presets.keys())}


# ----------------- 评分预览 -----------------


class ScorePreviewRequest(BaseModel):
    job_title: str = Field(..., description="职位标题")
    job_desc: str = Field("", description="职位描述")
    company: str = Field("", description="公司名（用于黑名单/去重检查）")
    tags: list[str] = Field(default_factory=list, description="标签列表")


@score_router.post("/preview")
async def score_preview(req: ScorePreviewRequest) -> dict[str, Any]:
    """评分预览：综合调用 scorer + filter，返回完整决策依据

    前端「投递配置页」评分预览框调用此接口。
    """
    scorer = get_default_scorer()
    flt = get_default_filter()

    score_result = scorer.score(req.job_title, req.job_desc, req.tags)
    filter_result = flt.check({"company": req.company})

    should_apply = (not filter_result["should_skip"]) and score_result["should_apply"]

    return {
        "input": {
            "job_title": req.job_title,
            "job_desc": req.job_desc,
            "company": req.company,
            "tags": req.tags,
        },
        "score": score_result,
        "filter": filter_result,
        "should_apply": should_apply,
        "decision": _build_decision_text(score_result, filter_result, should_apply),
    }


def _build_decision_text(score: dict, flt: dict, should_apply: bool) -> str:
    """生成人类可读的决策说明"""
    if flt["should_skip"]:
        if flt["skip_reason"] == "blacklist":
            return f"❌ 跳过：命中黑名单（{flt['matched_keyword']}）"
        if flt["skip_reason"] == "duplicate":
            return "❌ 跳过：3 天内已投递过"
    if score["excluded"]:
        return f"❌ 跳过：排除关键词命中（{score['excluded_by']}）"
    if should_apply:
        return f"✅ 投递：总分 {score['score']} ≥ 阈值 {score['threshold']}"
    return f"⏭️ 跳过：总分 {score['score']} < 阈值 {score['threshold']}"
