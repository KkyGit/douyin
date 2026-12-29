"""抖音评论点击 / 私信统计 API

路由：
- GET /api/stats/today    今日统计概览
- GET /api/stats/events   点击事件 + 私信内容明细（分页）
- PATCH /api/stats/events/{event_id}/conversion  更新私信转化标记
- GET /api/stats/daily    最近 N 天统计（趋势图用）

数据来自 SQLite 表 douyin_click_events + douyin_messages，时间按本地日期聚合。
"""
from datetime import datetime, timedelta
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.models.database import (
    douyin_usernames_match,
    query_all,
    query_one,
    set_douyin_conversion,
)
from app.services.config_service import get_douyin_params

router = APIRouter(prefix="/stats", tags=["stats"])


def _today_str() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _daily_limit() -> int:
    try:
        value = int((get_douyin_params() or {}).get("daily_limit", 150) or 150)
    except Exception:
        value = 150
    return max(1, value)


def _unique_sent_users(date_str: str, account: Optional[str] = None) -> int:
    """当日成功私信的去重用户数（昵称模糊匹配，与去重逻辑一致）"""
    sql = """
        SELECT username, panel_username FROM douyin_messages
        WHERE status = 'sent' AND date(send_time) = ?
    """
    params: tuple = (date_str,)
    if account:
        sql += " AND account = ?"
        params = (date_str, account)
    rows = query_all(sql, params)
    unique: list[str] = []
    for row in rows:
        name = str(row.get("panel_username") or row.get("username") or "").strip()
        if not name:
            continue
        if not any(douyin_usernames_match(name, seen) for seen in unique):
            unique.append(name)
    return len(unique)


def _stats_for_date(
    date_str: str, daily_limit: int, account: Optional[str] = None,
) -> dict:
    """按本地日期聚合一天的数据，缺失日自动补零；传入 account 时只统计该账号"""
    account_sql = " AND account = ?" if account else ""
    account_params: tuple = (account,) if account else ()
    click = query_one(
        """
        SELECT
            COUNT(*) AS total_events,
            SUM(CASE WHEN status IN ('clicked', 'sent', 'failed') THEN 1 ELSE 0 END) AS clicked_count,
            SUM(CASE WHEN status = 'skipped' AND skip_reason LIKE '%重复%' THEN 1 ELSE 0 END) AS duplicate_skipped,
            SUM(CASE WHEN skip_reason LIKE '%不匹配%' THEN 1 ELSE 0 END) AS mismatch_skipped,
            SUM(CASE WHEN status = 'failed'
                     AND (skip_reason IS NULL OR skip_reason NOT LIKE '%不匹配%')
                     THEN 1 ELSE 0 END) AS failed_skipped,
            SUM(CASE WHEN skip_reason LIKE '%未命中意向关键词%' THEN 1 ELSE 0 END) AS intent_skipped,
            SUM(CASE WHEN skip_reason LIKE '%主页身份%' THEN 1 ELSE 0 END) AS profile_filter_skipped,
            SUM(CASE WHEN status IN ('skipped', 'failed') THEN 1 ELSE 0 END) AS total_skipped,
            MIN(click_time) AS first_click,
            MAX(click_time) AS last_click
        FROM douyin_click_events
        WHERE date(click_time) = ?{account_sql}
        """.replace("{account_sql}", account_sql),
        (date_str,) + account_params,
    ) or {}
    msg = query_one(
        """
        SELECT COUNT(*) AS sent_count,
               SUM(CASE WHEN replied = 1 THEN 1 ELSE 0 END) AS replied_count,
               SUM(CASE WHEN converted = 1 THEN 1 ELSE 0 END) AS converted_count,
               MIN(send_time) AS first_send,
               MAX(send_time) AS last_send
        FROM douyin_messages
        WHERE status = 'sent' AND date(send_time) = ?{account_sql}
        """.replace("{account_sql}", account_sql),
        (date_str,) + account_params,
    ) or {}

    sent_count = int(msg.get("sent_count") or 0)
    starts = [v for v in (click.get("first_click"), msg.get("first_send")) if v]
    ends = [v for v in (click.get("last_click"), msg.get("last_send")) if v]
    return {
        "date": date_str,
        "account": account or "",
        "clicked_count": int(click.get("clicked_count") or 0),
        "sent_count": sent_count,
        "unique_users": _unique_sent_users(date_str, account),
        "scanned_count": int(click.get("total_events") or 0),
        "duplicate_skipped": int(click.get("duplicate_skipped") or 0),
        "mismatch_skipped": int(click.get("mismatch_skipped") or 0),
        "failed_skipped": int(click.get("failed_skipped") or 0),
        "intent_skipped": int(click.get("intent_skipped") or 0),
        "profile_filter_skipped": int(click.get("profile_filter_skipped") or 0),
        "total_skipped": int(click.get("total_skipped") or 0),
        "replied_count": int(msg.get("replied_count") or 0),
        "converted_count": int(msg.get("converted_count") or 0),
        "limit_reached": sent_count >= daily_limit,
        "daily_limit": daily_limit,
        "start_time": min(starts) if starts else None,
        "end_time": max(ends) if ends else None,
    }


# ----------------- 今日统计 -----------------


@router.get("/today")
async def get_today_stats(
    account: Optional[str] = Query(None, description="按账号标识过滤；留空统计全部账号"),
) -> dict:
    """今日抖音评论点击 / 私信统计"""
    if not isinstance(account, str):
        account = None
    return _stats_for_date(_today_str(), _daily_limit(), account)


# ----------------- 按账号汇总 -----------------


@router.get("/accounts")
async def get_account_stats(
    date: Optional[str] = Query(None, description="YYYY-MM-DD（本地日期），默认今日"),
) -> dict:
    """指定日期各账号汇总：主机查看今天哪些账号跑了、各发多少；从机查看今日活跃账号数"""
    if not isinstance(date, str) or not date.strip():
        date = _today_str()
    limit = _daily_limit()
    rows = query_all(
        """
        SELECT account FROM (
            SELECT account FROM douyin_click_events WHERE date(click_time) = ?
            UNION
            SELECT account FROM douyin_messages WHERE date(send_time) = ?
        )
        """,
        (date, date),
    )
    accounts = sorted({str(r.get("account") or "").strip() for r in rows if str(r.get("account") or "").strip()})
    items = [_stats_for_date(date, limit, acc) for acc in accounts]
    items.sort(key=lambda x: (-x["sent_count"], -x["clicked_count"], x["account"]))
    return {
        "date": date,
        "account_count": len(accounts),
        "accounts": accounts,
        "items": items,
        "total": _stats_for_date(date, limit, None),
    }


# ----------------- 事件明细 -----------------


@router.get("/events")
async def list_events(
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    status: Optional[str] = Query(None, description="clicked / sent / skipped / failed（applied 兼容为 sent）"),
    date: Optional[str] = Query(None, description="YYYY-MM-DD（本地日期）"),
    username: Optional[str] = Query(None, description="按昵称模糊过滤"),
    video_index: Optional[int] = Query(None, ge=1, description="按视频序号过滤"),
    intent_only: bool = Query(False, description="仅返回命中意向关键词的事件"),
    account: Optional[str] = Query(None, description="按账号标识过滤"),
) -> dict:
    """分页查询点击事件及关联的私信内容，按点击时间倒序"""
    # 单测直接调用时未传的可选参数会是 Query 对象，先归一化为默认值
    if not isinstance(video_index, int):
        video_index = None
    if not isinstance(account, str):
        account = None
    if not isinstance(intent_only, bool):
        intent_only = False

    where: list[str] = []
    params: list = []

    if status:
        mapped = "sent" if status.strip().lower() == "applied" else status.strip().lower()
        if mapped in ("sent", "clicked", "skipped", "failed"):
            if mapped == "sent":
                where.append("(e.status = 'sent' OR m.status = 'sent')")
            else:
                where.append("e.status = ?")
                params.append(mapped)
    if date:
        where.append("date(e.click_time) = ?")
        params.append(date)
    if username:
        term = f"%{username.strip()}%"
        where.append(
            "(e.username LIKE ? OR e.normalized_username LIKE ? OR m.panel_username LIKE ?)"
        )
        params.extend([term, f"%{username.strip().casefold()}%", term])
    if video_index is not None:
        where.append("e.video_index = ?")
        params.append(video_index)
    if account and account.strip():
        where.append("e.account = ?")
        params.append(account.strip())
    if intent_only:
        where.append("(e.intent_keyword IS NOT NULL AND e.intent_keyword != '')")

    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    join_sql = """
        FROM douyin_click_events e
        LEFT JOIN douyin_messages m ON m.click_event_id = e.id
    """
    count_row = query_one(f"SELECT COUNT(*) AS c {join_sql}{where_sql}", tuple(params))
    total = int(count_row["c"]) if count_row else 0

    rows = query_all(
        f"""
        SELECT e.id, e.account, e.username, e.avatar_x, e.avatar_y, e.comment_text, e.source,
               e.status, e.skip_reason, e.click_time AS clicked_at,
               e.video_index, e.intent_keyword, e.template_name,
               m.message AS sent_content, m.panel_username,
               m.send_time AS sent_at, m.status AS message_status,
               m.replied, m.converted, m.conversion_note, m.updated_at
        {join_sql}{where_sql}
        ORDER BY e.click_time DESC, e.id DESC
        LIMIT ? OFFSET ?
        """,
        tuple(params) + (limit, offset),
    )
    return {"items": rows, "total": total}


# ----------------- 转化标记 -----------------


class ConversionUpdate(BaseModel):
    replied: Optional[bool] = Field(default=None, description="是否已回复；null 表示不修改")
    converted: Optional[bool] = Field(default=None, description="是否已转化；null 表示不修改")
    note: Optional[str] = Field(default=None, description="转化备注；null 表示不修改")


@router.patch("/events/{event_id}/conversion")
async def update_conversion(event_id: int, payload: ConversionUpdate) -> dict:
    """按点击事件 id 更新关联私信的转化标记（replied/converted/note）"""
    ok = set_douyin_conversion(
        event_id,
        replied=payload.replied,
        converted=payload.converted,
        note=payload.note,
    )
    if not ok:
        raise HTTPException(status_code=404, detail="未找到对应的私信记录")
    return {"success": True, "message": "已更新"}


# ----------------- 多日统计 -----------------


@router.get("/daily")
async def get_daily_stats(
    days: int = Query(7, ge=1, le=90, description="最近 N 天"),
    account: Optional[str] = Query(None, description="按账号标识过滤；留空统计全部账号"),
) -> list[dict]:
    """最近 N 天的统计，缺失日补零，按日期升序"""
    if not isinstance(account, str):
        account = None
    limit = _daily_limit()
    end_date = datetime.now().date()
    start_date = end_date - timedelta(days=days - 1)
    result: list[dict] = []
    cur = start_date
    while cur <= end_date:
        result.append(_stats_for_date(cur.strftime("%Y-%m-%d"), limit, account))
        cur += timedelta(days=1)
    return result
