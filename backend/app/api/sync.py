"""多机数据汇总接口

从机各自运行抖音点击任务，定时把本地增量事件/私信记录上报到主电脑，
主电脑按 sync_key = machine_id:table:remote_id 幂等合并，
历史、今日统计、报表直接读取合并后的主库。
"""
import os
from typing import Any

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from app.models.database import get_cursor, use_remote_db
from app.utils.logger import get_logger

router = APIRouter(prefix="/sync", tags=["sync"])
logger = get_logger(__name__)

_EVENT_COLUMNS = (
    "account", "username", "normalized_username", "avatar_x", "avatar_y",
    "comment_text", "source", "status", "skip_reason", "click_time",
    "video_index", "intent_keyword", "template_name",
)
_MESSAGE_COLUMNS = (
    "click_event_id", "account", "username", "normalized_username",
    "panel_username", "message", "status", "skip_reason", "source",
    "send_time", "video_index", "intent_keyword", "template_name",
    "replied", "converted", "conversion_note", "updated_at",
)


class SyncPayload(BaseModel):
    machine_id: str = Field(..., min_length=1, max_length=64)
    events: list[dict[str, Any]] = Field(default_factory=list)
    messages: list[dict[str, Any]] = Field(default_factory=list)


def _check_token(x_sync_token: str | None) -> None:
    expected = os.environ.get("SYNC_TOKEN", "").strip()
    if expected and x_sync_token != expected:
        raise HTTPException(status_code=401, detail="SYNC_TOKEN 校验失败")


def _insert_rows(
    cur, table: str, columns: tuple[str, ...], rows: list[dict], machine_id: str
) -> tuple[int, dict[str, int]]:
    """按 sync_key 幂等插入，返回 (新增行数, 从机id -> 主机id 映射)"""
    inserted = 0
    id_map: dict[str, int] = {}
    sql = (
        f"INSERT OR IGNORE INTO {table} (sync_key, {', '.join(columns)}) "
        f"VALUES ({', '.join(['?'] * (len(columns) + 1))})"
    )
    for idx, row in enumerate(rows):
        remote_id = row.get("id")
        key = f"{machine_id}:{table}:{remote_id if remote_id is not None else idx}"
        values = [key] + [row.get(col) for col in columns]
        cur.execute(sql, values)
        if cur.rowcount:
            inserted += 1
            if remote_id is not None and cur.lastrowid:
                id_map[str(remote_id)] = cur.lastrowid
        else:
            cur.execute(f"SELECT id FROM {table} WHERE sync_key = ?", (key,))
            existing = cur.fetchone()
            if existing and remote_id is not None:
                id_map[str(remote_id)] = existing[0]
    return inserted, id_map


@router.post("/ingest")
def sync_ingest(
    payload: SyncPayload,
    x_sync_token: str | None = Header(default=None, alias="X-Sync-Token"),
) -> dict:
    """接收从机增量数据并幂等合并到主库（仅本地 SQLite 汇总模式使用）"""
    if use_remote_db():
        return {"success": False, "error": "中心库模式下各机直接写入主库，无需本地汇总上报"}
    _check_token(x_sync_token)
    machine_id = payload.machine_id.strip()
    if not machine_id:
        raise HTTPException(status_code=400, detail="machine_id 不能为空")
    if len(payload.events) > 1000 or len(payload.messages) > 1000:
        raise HTTPException(status_code=400, detail="单次上报最多 1000 条")

    with get_cursor() as cur:
        ev_inserted, ev_id_map = _insert_rows(
            cur, "douyin_click_events", _EVENT_COLUMNS, payload.events, machine_id
        )
        # 从机 click_event_id 映射到主机自增 id，保持点击与私信记录的关联
        messages = []
        for row in payload.messages:
            item = dict(row)
            old_id = item.get("click_event_id")
            if old_id is not None:
                item["click_event_id"] = ev_id_map.get(str(old_id))
            messages.append(item)
        msg_inserted, _ = _insert_rows(
            cur, "douyin_messages", _MESSAGE_COLUMNS, messages, machine_id
        )
    logger.info(
        "多机汇总 %s: 事件 +%d/%d, 私信 +%d/%d",
        machine_id, ev_inserted, len(payload.events),
        msg_inserted, len(payload.messages),
    )
    return {
        "success": True,
        "machine_id": machine_id,
        "inserted_events": ev_inserted,
        "inserted_messages": msg_inserted,
        "duplicate": (len(payload.events) - ev_inserted)
        + (len(payload.messages) - msg_inserted),
    }


@router.get("/status")
def sync_status(
    x_sync_token: str | None = Header(default=None, alias="X-Sync-Token"),
) -> dict:
    """查看各从机已汇总的记录数"""
    _check_token(x_sync_token)
    with get_cursor() as cur:
        cur.execute(
            """SELECT substr(sync_key, 1, instr(sync_key, ':') - 1) AS machine,
                      COUNT(*) AS total
               FROM douyin_messages
               WHERE sync_key IS NOT NULL
               GROUP BY machine ORDER BY total DESC"""
        )
        machines = [dict(r) for r in cur.fetchall()]
    return {"machines": machines}
