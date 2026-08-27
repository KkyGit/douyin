"""投递统计 API

提供：
- GET /api/stats/today         今日统计概览
- GET /api/stats/applications   投递记录分页查询
- GET /api/stats/daily          多日统计（趋势报表用）

数据来自 SQLite 表 applications + daily_stats。
"""
from datetime import datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Query

from app.models.database import query_all, query_one

router = APIRouter(prefix="/stats", tags=["stats"])


def _today_str() -> str:
    return datetime.now().strftime("%Y-%m-%d")


# ----------------- 今日统计 -----------------


@router.get("/today")
async def get_today_stats() -> dict:
    """今日投递统计

    返回字段对应 daily_stats 表：
    - date / total_scanned / total_applied / total_skipped
    - blacklist_skipped / duplicate_skipped / low_score_skipped
    - limit_reached / start_time / end_time

    若今日尚未记录，返回零值结构。
    """
    today = _today_str()
    row = query_one("SELECT * FROM daily_stats WHERE date = ?", (today,))
    if not row:
        return {
            "date": today,
            "total_scanned": 0,
            "total_applied": 0,
            "total_skipped": 0,
            "blacklist_skipped": 0,
            "duplicate_skipped": 0,
            "low_score_skipped": 0,
            "limit_reached": 0,
            "start_time": None,
            "end_time": None,
        }
    # SQLite BOOLEAN 存的是 0/1，强制成 bool
    row["limit_reached"] = bool(row.get("limit_reached", 0))
    return row


# ----------------- 投递记录列表 -----------------


@router.get("/applications")
async def list_applications(
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    status: Optional[str] = Query(None, description="applied / skipped / failed"),
    date: Optional[str] = Query(None, description="YYYY-MM-DD"),
) -> dict:
    """分页查询投递记录

    支持按 status 和 date 过滤，按 apply_time 倒序返回。
    返回 { items: [...], total: N }
    """
    where_parts: list[str] = []
    params: list = []
    if status:
        where_parts.append("status = ?")
        params.append(status)
    if date:
        where_parts.append("date(apply_time, 'localtime') = ?")
        params.append(date)

    where_sql = (" WHERE " + " AND ".join(where_parts)) if where_parts else ""

    count_row = query_one(f"SELECT COUNT(*) AS c FROM applications{where_sql}", tuple(params))
    total = count_row["c"] if count_row else 0

    rows = query_all(
        f"""
        SELECT id, company_name, job_title, salary, city,
               job_score, score_reasons, apply_time, status, skip_reason
        FROM applications{where_sql}
        ORDER BY apply_time DESC
        LIMIT ? OFFSET ?
        """,
        tuple(params) + (limit, offset),
    )

    # score_reasons 是 JSON 字符串，保留原样让前端解析
    return {"items": rows, "total": total}


# ----------------- 多日统计 -----------------


@router.get("/daily")
async def get_daily_stats(
    days: int = Query(7, ge=1, le=90, description="最近 N 天"),
) -> list[dict]:
    """获取最近 N 天的每日统计（趋势图用）

    缺失的日期补零值，保证图表连续。
    """
    end_date = datetime.now().date()
    start_date = end_date - timedelta(days=days - 1)

    rows = query_all(
        """
        SELECT * FROM daily_stats
        WHERE date >= ? AND date <= ?
        ORDER BY date ASC
        """,
        (start_date.strftime("%Y-%m-%d"), end_date.strftime("%Y-%m-%d")),
    )

    # 按 date 索引，缺失日补零
    by_date = {r["date"]: r for r in rows}
    result: list[dict] = []
    cur = start_date
    while cur <= end_date:
        d = cur.strftime("%Y-%m-%d")
        if d in by_date:
            row = dict(by_date[d])
            row["limit_reached"] = bool(row.get("limit_reached", 0))
            result.append(row)
        else:
            result.append({
                "date": d,
                "total_scanned": 0,
                "total_applied": 0,
                "total_skipped": 0,
                "blacklist_skipped": 0,
                "duplicate_skipped": 0,
                "low_score_skipped": 0,
                "limit_reached": False,
                "start_time": None,
                "end_time": None,
            })
        cur += timedelta(days=1)

    return result
