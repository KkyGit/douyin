"""实时日志查询接口

从本地滚动日志文件尾部增量读取，供后台「实时日志」页面轮询展示。
- 只从文件尾 seek 读取，不加载整份历史日志（日志可达数百 MB）
- 通过字节 offset 增量拉取新行，不重复也不漏行
- 文件名白名单，避免路径穿越
"""
import re
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Query

from app.utils.logger import get_logger
from app.utils.paths import get_log_dir

router = APIRouter(prefix="/logs", tags=["logs"])
logger = get_logger(__name__)

_ALLOWED_FILES = {"douyin_dm.log", "action_trace.log"}
_CHUNK = 65536
_MAX_READ_BYTES = 8 * 1024 * 1024
_LEVEL_RE = re.compile(r"\[(INFO|WARNING|ERROR|DEBUG|CRITICAL)\]")


def _decode_lines(raw: bytes) -> list[str]:
    return [line.decode("utf-8", errors="replace") for line in raw.split(b"\n") if line]


def _read_tail(path: Path, max_lines: int) -> tuple[list[str], int]:
    """从文件尾倒读，返回最后 max_lines 行及下一轮的字节 offset。"""
    with path.open("rb") as f:
        size = f.seek(0, 2)
        pos = size
        data = b""
        while pos > 0 and data.count(b"\n") <= max_lines:
            step = min(_CHUNK, pos)
            pos -= step
            f.seek(pos)
            data = f.read(step) + data
        last_nl = data.rfind(b"\n")
        if last_nl < 0:
            return [], pos
        complete = data[: last_nl + 1]
        lines = _decode_lines(complete)
        return lines[-max_lines:], pos + last_nl + 1


def _read_from_offset(path: Path, offset: int) -> tuple[list[str], int]:
    """从指定字节位置增量读取已完成的行。"""
    with path.open("rb") as f:
        size = f.seek(0, 2)
        if offset > size or size - offset > _MAX_READ_BYTES:
            # 日志轮转/截断，或积压过多，改为从尾部取
            return _read_tail(path, 300)
        if offset >= size:
            return [], size
        f.seek(offset)
        data = f.read(size - offset)
    last_nl = data.rfind(b"\n")
    if last_nl < 0:
        return [], offset
    return _decode_lines(data[: last_nl + 1]), offset + last_nl + 1


def _filter_lines(
    lines: list[str], level: str = "", keyword: str = ""
) -> list[str]:
    level = level.strip().upper()
    keyword = keyword.strip().lower()
    out: list[str] = []
    for line in lines:
        if level:
            m = _LEVEL_RE.search(line)
            if not m or m.group(1) != level:
                continue
        if keyword and keyword not in line.lower():
            continue
        out.append(line)
    return out


@router.get("/tail")
def tail_logs(
    offset: Optional[int] = Query(None, ge=0, description="上次返回的 offset，增量拉取"),
    lines: int = Query(300, ge=1, le=1000, description="首次/回退时读取的行数"),
    level: str = Query("", description="级别过滤：INFO / WARNING / ERROR"),
    keyword: str = Query("", description="关键词过滤（不区分大小写）"),
    file: str = Query("douyin_dm.log", description="日志文件名"),
) -> dict:
    """获取日志尾部或 offset 之后的新行。"""
    if file not in _ALLOWED_FILES:
        return {"error": f"不允许读取该文件: {file}", "lines": []}
    path = get_log_dir() / file
    if not path.exists():
        return {"lines": [], "offset": 0, "size": 0, "file": file, "truncated": False}
    try:
        raw_lines, next_offset = (
            _read_from_offset(path, offset) if offset is not None else _read_tail(path, lines)
        )
        size = path.stat().st_size
        return {
            "lines": _filter_lines(raw_lines, level, keyword),
            "scanned": len(raw_lines),
            "offset": next_offset,
            "size": size,
            "file": file,
            "truncated": len(raw_lines) >= 1000,
        }
    except OSError as e:
        logger.warning("读取日志失败: %s", e)
        return {"error": str(e), "lines": [], "offset": offset or 0, "size": 0, "file": file}
