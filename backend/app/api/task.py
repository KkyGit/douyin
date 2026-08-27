"""投递任务控制 API

对应方案第十二节「投递主循环」+ 第十一节任务控制接口。

路由：
- POST /api/task/start   启动投递任务（支持 dry_run）
- POST /api/task/stop    请求停止任务
- GET  /api/task/status  查询当前任务状态
"""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.core.worker import (
    STATE_RUNNING,
    create_worker,
    get_active_worker,
    reset_active_worker,
    set_active_worker,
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
        le=200,
        description="最大循环轮数（达到 daily_limit 自动停止）",
    )


# ----------------- 接口 -----------------


@router.post("/start")
async def start_task(req: TaskStartRequest) -> dict:
    """启动投递任务

    - dry_run=True  : 不调用真实 pyautogui，仅记录日志和模拟流程；前置检测也跳过
    - dry_run=False : 真实执行投递流程
    """
    active = get_active_worker()
    if active is not None and active.status()["state"] == STATE_RUNNING:
        raise HTTPException(
            status_code=409,
            detail="已有投递任务在运行中，请先停止再启动",
        )

    # 创建新 Worker
    worker = create_worker(
        dry_run=req.dry_run,
        max_iterations=req.max_iterations,
    )
    result = worker.start()
    if not result["success"]:
        raise HTTPException(status_code=409, detail=result["message"])

    set_active_worker(worker)
    logger.info(
        "投递任务已启动: dry_run=%s, max_iter=%d",
        req.dry_run, req.max_iterations,
    )
    return result


@router.post("/stop")
async def stop_task() -> dict:
    """请求停止当前投递任务（不立即中断，等当前轮结束）"""
    worker = get_active_worker()
    if worker is None:
        return {"success": False, "message": "无运行中的任务"}
    return worker.stop()


@router.get("/status")
async def task_status() -> dict:
    """查询当前任务状态"""
    worker = get_active_worker()
    if worker is None:
        return {
            "state": "idle",
            "message": "无活跃任务",
            "dry_run": None,
            "stats": None,
        }
    return worker.status()
