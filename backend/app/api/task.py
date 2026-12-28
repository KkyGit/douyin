"""抖音评论私信任务控制 API

路由：
- POST /api/task/start   启动抖音私信任务（dry_run / max_iterations / message）
- POST /api/task/stop    请求停止任务
- GET  /api/task/status  查询当前任务状态
"""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.core.douyin_worker import (
    STATE_RUNNING,
    create_douyin_worker,
    get_active_douyin_worker,
    set_active_douyin_worker,
)
from app.utils.logger import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/task", tags=["task"])


# ----------------- 请求模型 -----------------


class TaskStartRequest(BaseModel):
    dry_run: bool = Field(
        default=False,
        description="dry_run 模式：不真实点击，仅记录日志和模拟流程",
    )
    max_iterations: int = Field(
        default=100,
        ge=1,
        le=500,
        description="最大循环轮数（达到 daily_limit 自动停止）",
    )
    message: str | None = Field(
        default=None,
        description="抖音私信内容；为空时使用配置中的 douyin.message",
    )
    search_keyword: str | None = Field(
        default=None,
        description="任务开始前先在抖音顶部搜索的关键词；不传则用配置默认值，显式传空串则不检索",
    )
    account: str = Field(
        ...,
        min_length=1,
        description="当前运行的抖音账号标识；去重与今日上限按账号隔离，为多账号矩阵预留",
    )


# ----------------- 内部 -----------------


def _current_worker():
    """返回当前活跃的抖音 worker（无运行任务时返回 None）"""
    worker = get_active_douyin_worker()
    if worker is not None and worker.status()["state"] != STATE_RUNNING:
        return None
    return worker


# ----------------- 接口 -----------------


@router.post("/start")
async def start_task(req: TaskStartRequest) -> dict:
    """启动抖音评论区批量私信任务"""
    active = _current_worker()
    if active is not None:
        raise HTTPException(status_code=409, detail="已有任务在运行中，请先停止再启动")

    worker = create_douyin_worker(
        dry_run=req.dry_run,
        max_iterations=req.max_iterations,
        message=req.message,
        search_keyword=req.search_keyword,
        account=req.account.strip(),
    )
    result = worker.start()
    if not result["success"]:
        raise HTTPException(status_code=409, detail=result["message"])
    set_active_douyin_worker(worker)
    logger.info(
        "抖音私信任务已启动: account=%s, dry_run=%s, max_iter=%d, message=%s, search_keyword=%s",
        req.account.strip(), req.dry_run, req.max_iterations, req.message, req.search_keyword,
    )
    return result


@router.post("/stop")
async def stop_task() -> dict:
    """请求停止当前任务（不立即中断，等当前步骤结束）"""
    worker = get_active_douyin_worker()
    if worker is None:
        return {"success": False, "message": "无运行中的任务"}
    return worker.stop()


@router.get("/status")
async def task_status() -> dict:
    """查询当前任务状态"""
    worker = get_active_douyin_worker()
    if worker is None:
        return {
            "state": "idle",
            "message": "无活跃任务",
            "dry_run": None,
            "stats": None,
            "platform": "douyin",
        }
    return worker.status()
