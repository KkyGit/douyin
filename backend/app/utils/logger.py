"""日志配置

提供统一的 logger 工厂：
- 同时输出到控制台和按日期滚动的文件
- 文件位于 backend/logs/douyin_dm_YYYY-MM-DD.log
- SSE 推送由 services/task_service.py 单独维护内存日志缓冲
"""
import logging
import sys
from logging.handlers import TimedRotatingFileHandler

from app.utils.paths import get_log_dir

_CONFIGURED = False
_TRACE_CONFIGURED = False


def _configure_root() -> None:
    global _CONFIGURED
    if _CONFIGURED:
        return

    log_dir = get_log_dir()
    log_file = log_dir / "douyin_dm.log"

    formatter = logging.Formatter(
        fmt="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    root = logging.getLogger()
    root.setLevel(logging.INFO)

    # 控制台输出（uvicorn 已有自己的 handler，这里给应用层 logger 用）
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(formatter)
    root.addHandler(console)

    # 文件输出，按天滚动，保留 14 天
    file_handler = TimedRotatingFileHandler(
        filename=str(log_file),
        when="midnight",
        interval=1,
        backupCount=14,
        encoding="utf-8",
        delay=True,
    )
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)

    # 降低无关库的日志等级
    for noisy in ("httpx", "httpcore", "watchfiles", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    _CONFIGURED = True

    # 验证文件 handler 可写入
    root.info("日志系统初始化完成, log_dir=%s", log_dir)


def get_logger(name: str) -> logging.Logger:
    """获取统一配置的 logger"""
    _configure_root()
    return logging.getLogger(name)


def get_trace_logger(name: str = "action-trace") -> logging.Logger:
    """获取鼠标操作埋点 logger（独立文件 action_trace.log）

    与主日志完全隔离（propagate=False）：
    - 只写 logs/action_trace.log（按天滚动，保留 14 天），不上控制台、不进主日志
    - 专记录鼠标移动/点击/滚动的坐标埋点 + worker 的坐标计算链路
      （网格检测 → Y匹配 → 点击坐标 → 点击后实际鼠标位置），
      用于排查坐标计算类 bug；埋点量大，混入主日志会刷屏淹没业务日志
    """
    global _TRACE_CONFIGURED
    _configure_root()
    trace = logging.getLogger(name)
    if _TRACE_CONFIGURED:
        return trace

    log_dir = get_log_dir()
    trace_file = log_dir / "action_trace.log"
    handler = TimedRotatingFileHandler(
        filename=str(trace_file),
        when="midnight",
        interval=1,
        backupCount=14,
        encoding="utf-8",
        delay=True,
    )
    handler.setFormatter(logging.Formatter(
        fmt="%(asctime)s.%(msecs)03d %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    ))
    trace.addHandler(handler)
    trace.setLevel(logging.INFO)
    trace.propagate = False  # 不向 root 传播（不进主日志/控制台）
    _TRACE_CONFIGURED = True
    return trace
