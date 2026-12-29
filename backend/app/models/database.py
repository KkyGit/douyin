"""SQLite 数据库操作

只保留抖音评论点击/私信维度的数据：

- douyin_click_events : 评论区头像点击事件（含未点击原因）
- douyin_messages     : 私信发送记录（可关联点击事件）
- config_history      : 配置变更历史

提供：
- init_db()        幂等初始化（含老库迁移）
- get_connection() 获取连接（调用方负责 with 关闭）
- 通用 CRUD 辅助 + 抖音业务便捷函数
"""
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from typing import Iterator, Optional

from app.utils.paths import get_db_path
from app.utils.logger import get_logger

logger = get_logger(__name__)

_SCHEMA_TABLES = """
CREATE TABLE IF NOT EXISTS config_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    config_json TEXT,
    changed_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    changed_by TEXT DEFAULT 'web'
);

-- 评论区头像点击事件（clicked / sent / skipped / failed）
CREATE TABLE IF NOT EXISTS douyin_click_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account TEXT DEFAULT '',
    username TEXT NOT NULL,
    normalized_username TEXT,
    avatar_x INTEGER,
    avatar_y INTEGER,
    comment_text TEXT,
    source TEXT DEFAULT 'comments',
    status TEXT DEFAULT 'clicked',
    skip_reason TEXT,
    click_time DATETIME DEFAULT CURRENT_TIMESTAMP,
    video_index INTEGER DEFAULT 1,
    intent_keyword TEXT,
    template_name TEXT
);

-- 私信发送记录（status 通常为 sent，也可记录 skipped/failed）
CREATE TABLE IF NOT EXISTS douyin_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    click_event_id INTEGER,
    account TEXT DEFAULT '',
    username TEXT NOT NULL,
    normalized_username TEXT,
    panel_username TEXT,
    message TEXT,
    status TEXT DEFAULT 'sent',
    skip_reason TEXT,
    source TEXT,
    send_time DATETIME DEFAULT CURRENT_TIMESTAMP,
    video_index INTEGER DEFAULT 1,
    intent_keyword TEXT,
    template_name TEXT,
    replied BOOLEAN DEFAULT 0,
    converted BOOLEAN DEFAULT 0,
    conversion_note TEXT,
    updated_at DATETIME
);
"""

_SCHEMA_INDEXES = """
CREATE INDEX IF NOT EXISTS idx_douyin_click_events_normalized_username
    ON douyin_click_events(normalized_username);
CREATE INDEX IF NOT EXISTS idx_douyin_click_events_click_time
    ON douyin_click_events(click_time);
CREATE INDEX IF NOT EXISTS idx_douyin_click_events_status
    ON douyin_click_events(status);
CREATE INDEX IF NOT EXISTS idx_douyin_click_events_video_index
    ON douyin_click_events(video_index);

CREATE INDEX IF NOT EXISTS idx_douyin_messages_normalized_username
    ON douyin_messages(normalized_username);
CREATE INDEX IF NOT EXISTS idx_douyin_messages_send_time
    ON douyin_messages(send_time);
CREATE INDEX IF NOT EXISTS idx_douyin_messages_status
    ON douyin_messages(status);
CREATE INDEX IF NOT EXISTS idx_douyin_messages_click_event_id
    ON douyin_messages(click_event_id);
CREATE INDEX IF NOT EXISTS idx_douyin_messages_video_index
    ON douyin_messages(video_index);
CREATE INDEX IF NOT EXISTS idx_douyin_messages_replied
    ON douyin_messages(replied);
CREATE INDEX IF NOT EXISTS idx_douyin_messages_converted
    ON douyin_messages(converted);
CREATE INDEX IF NOT EXISTS idx_douyin_click_events_account
    ON douyin_click_events(account);
CREATE INDEX IF NOT EXISTS idx_douyin_messages_account
    ON douyin_messages(account);
-- 多机汇总幂等键：本机数据 sync_key 为 NULL，从机上报按 machine_id:table:remote_id 去重
CREATE UNIQUE INDEX IF NOT EXISTS idx_douyin_click_events_sync_key
    ON douyin_click_events(sync_key) WHERE sync_key IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_douyin_messages_sync_key
    ON douyin_messages(sync_key) WHERE sync_key IS NOT NULL;
"""

# 老版本 douyin_click_events 缺少的列 -> SQLite 列定义
_DOUYIN_CLICK_MIGRATION_COLUMNS = {
    "sync_key": "TEXT",
    "account": "TEXT DEFAULT ''",
    "video_index": "INTEGER DEFAULT 1",
    "intent_keyword": "TEXT",
    "template_name": "TEXT",
}

# 老版本 douyin_messages 缺少的列 -> SQLite 列定义
_DOUYIN_MESSAGE_MIGRATION_COLUMNS = {
    "sync_key": "TEXT",
    "account": "TEXT DEFAULT ''",
    "click_event_id": "INTEGER",
    "normalized_username": "TEXT",
    "panel_username": "TEXT",
    "skip_reason": "TEXT",
    "source": "TEXT",
    "video_index": "INTEGER DEFAULT 1",
    "intent_keyword": "TEXT",
    "template_name": "TEXT",
    "replied": "BOOLEAN DEFAULT 0",
    "converted": "BOOLEAN DEFAULT 0",
    "conversion_note": "TEXT",
    "updated_at": "DATETIME",
}


def get_connection() -> sqlite3.Connection:
    """获取 SQLite 连接，启用外键与 WAL"""
    conn = sqlite3.connect(str(get_db_path()), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


@contextmanager
def get_cursor() -> Iterator[sqlite3.Cursor]:
    """上下文管理游标，自动提交/回滚"""
    conn = get_connection()
    try:
        cur = conn.cursor()
        yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _migrate_schema(cur: sqlite3.Cursor) -> None:
    """幂等迁移：补列 + 清理已废弃的 Boss 表（不动 config_history）"""
    # 老库可能缺少新增列，逐列 ALTER 补齐（不删已有数据）
    for table, columns in (
        ("douyin_messages", _DOUYIN_MESSAGE_MIGRATION_COLUMNS),
        ("douyin_click_events", _DOUYIN_CLICK_MIGRATION_COLUMNS),
    ):
        cur.execute(f"PRAGMA table_info({table})")
        existing = {row[1] for row in cur.fetchall()}
        for col, col_type in columns.items():
            if col not in existing:
                cur.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_type}")
                logger.info("迁移: %s 增加 %s 列", table, col)

    # 用户明确要求去掉 Boss 投递逻辑：清理旧表（幂等）
    for table in ("applications", "daily_stats", "preflight_log"):
        cur.execute(f"DROP TABLE IF EXISTS {table}")


def init_db() -> None:
    """初始化数据库（幂等）"""
    db_path = get_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with get_cursor() as cur:
        cur.executescript(_SCHEMA_TABLES)
        _migrate_schema(cur)
        # 索引必须在迁移补列之后创建（老库可能还没有 normalized_username 等列）
        cur.executescript(_SCHEMA_INDEXES)
    logger.info("数据库已初始化: %s", db_path)


# ----------------- 通用辅助 -----------------


def query_all(sql: str, params: tuple = ()) -> list[dict]:
    with get_cursor() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall()
    return [dict(r) for r in rows]


def query_one(sql: str, params: tuple = ()) -> Optional[dict]:
    with get_cursor() as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
    return dict(row) if row else None


def execute(sql: str, params: tuple = ()) -> int:
    """执行单条语句，返回 lastrowid"""
    with get_cursor() as cur:
        cur.execute(sql, params)
        return cur.lastrowid


# ----------------- 抖音点击事件 -----------------


def normalize_douyin_username(username: str) -> str:
    """抖音用户名去重归一化：保留字母/数字/汉字并小写，忽略空格、标点与表情差异。

    VLM 对同一用户可能返回「ming.🐰」「ming 🐰」「ming🐰」等变体，归一化后均为「ming」。
    """
    return "".join(ch for ch in (username or "").casefold() if ch.isalnum())


def record_douyin_click(
    username: str,
    avatar_x: int,
    avatar_y: int,
    comment_text: str = "",
    source: str = "comments",
    *,
    account: str = "",
    video_index: int = 1,
    intent_keyword: str = "",
    template_name: str = "",
) -> int:
    """记录一次评论区头像点击事件，返回事件 id（dry_run 不要调用）"""
    click_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return execute(
        """
        INSERT INTO douyin_click_events
            (account, username, normalized_username, avatar_x, avatar_y, comment_text,
             source, status, click_time, video_index, intent_keyword, template_name)
        VALUES (?, ?, ?, ?, ?, ?, ?, 'clicked', ?, ?, ?, ?)
        """,
        (
            account or "",
            username,
            normalize_douyin_username(username),
            int(avatar_x),
            int(avatar_y),
            comment_text or "",
            source,
            click_time,
            int(video_index),
            intent_keyword or "",
            template_name or "",
        ),
    )


def update_douyin_click_result(
    click_event_id: int,
    status: str,
    skip_reason: Optional[str] = None,
    panel_username: Optional[str] = None,
    *,
    template_name: Optional[str] = None,
    intent_keyword: Optional[str] = None,
    video_index: Optional[int] = None,
) -> None:
    """更新点击事件结果（sent/failed/skipped），可选同步关联私信记录的面板昵称"""
    if not click_event_id:
        return
    sets = ["status = ?"]
    params: list = [status]
    if skip_reason is not None:
        sets.append("skip_reason = ?")
        params.append(skip_reason)
    if template_name is not None:
        sets.append("template_name = ?")
        params.append(template_name)
    if intent_keyword is not None:
        sets.append("intent_keyword = ?")
        params.append(intent_keyword)
    if video_index is not None:
        sets.append("video_index = ?")
        params.append(int(video_index))
    params.append(click_event_id)
    execute(
        f"UPDATE douyin_click_events SET {', '.join(sets)} WHERE id = ?",
        tuple(params),
    )
    if panel_username:
        # 面板昵称在点击事件里没有独立列；有发送记录时同步到该记录上，
        # 便于统计里展示会话对象与去重核对。
        execute(
            """
            UPDATE douyin_messages
            SET panel_username = ?, normalized_username = ?
            WHERE click_event_id = ? AND (panel_username IS NULL OR panel_username = '')
            """,
            (panel_username, normalize_douyin_username(panel_username), click_event_id),
        )


# ----------------- 抖音私信 -----------------


def record_douyin_message(
    username: str,
    message: str = "",
    status: str = "sent",
    *,
    click_event_id: Optional[int] = None,
    panel_username: Optional[str] = None,
    normalized_username: Optional[str] = None,
    skip_reason: Optional[str] = None,
    source: Optional[str] = None,
    account: str = "",
    video_index: int = 1,
    intent_keyword: str = "",
    template_name: str = "",
) -> int:
    """记录一条抖音私信，保留旧调用签名并支持点击事件关联等可选字段"""
    send_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return execute(
        """
        INSERT INTO douyin_messages
            (click_event_id, account, username, normalized_username, panel_username,
             message, status, skip_reason, source, send_time,
             video_index, intent_keyword, template_name, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            click_event_id,
            account or "",
            username,
            normalized_username or normalize_douyin_username(username),
            panel_username or "",
            message or "",
            status,
            skip_reason,
            source,
            send_time,
            int(video_index),
            intent_keyword or "",
            template_name or "",
            send_time,
        ),
    )


def set_douyin_conversion(
    click_event_id: int,
    replied: Optional[bool] = None,
    converted: Optional[bool] = None,
    note: Optional[str] = None,
) -> bool:
    """按 click_event_id 更新私信记录的转化信息（replied/converted/note）。

    同时刷新 updated_at；找不到关联消息返回 False。
    """
    if not click_event_id:
        return False
    sets = ["updated_at = ?"]
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    params: list = [now]
    if replied is not None:
        sets.append("replied = ?")
        params.append(1 if replied else 0)
    if converted is not None:
        sets.append("converted = ?")
        params.append(1 if converted else 0)
    if note is not None:
        sets.append("conversion_note = ?")
        params.append(note)
    params.append(click_event_id)
    with get_cursor() as cur:
        cur.execute(
            f"UPDATE douyin_messages SET {', '.join(sets)} WHERE click_event_id = ?",
            tuple(params),
        )
        if cur.rowcount == 0:
            return False
    return True


def get_douyin_conversion_counts() -> tuple[int, int]:
    """返回 (已回复数, 已转化数)，从私信记录的手动标记统计。"""
    row = query_one(
        """
        SELECT
            SUM(CASE WHEN replied = 1 THEN 1 ELSE 0 END) AS replied_count,
            SUM(CASE WHEN converted = 1 THEN 1 ELSE 0 END) AS converted_count
        FROM douyin_messages
        WHERE status = 'sent'
        """
    ) or {}
    return int(row.get("replied_count") or 0), int(row.get("converted_count") or 0)


# VLM 对昵称的 OCR 噪音（如 zuohaozi ji198711 被读成 zuohaozi198711 /
# zuohaoziil198711），归一化后仍不相等。用相似度阈值统一判定"同一用户"，
# 既用于去重，也用于发送前核对会话对象，避免同人被当成不同人反复点击/拦截。
DOUYIN_NAME_SIMILARITY = 0.75


def douyin_usernames_match(a: str, b: str) -> bool:
    """判断两个抖音昵称是否指向同一用户（容忍 VLM 的 OCR 噪音变体）。

    归一化相等直接命中；否则用 SequenceMatcher 相似度，阈值 0.75。
    实测：噪音变体 ~0.93，真正不同用户 0~0.29，区分度足够。
    """
    na, nb = normalize_douyin_username(a), normalize_douyin_username(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    # 长度相差过大不可能是同一昵称的噪音变体，先排除避免短名误匹配长名
    if abs(len(na) - len(nb)) > max(2, int(max(len(na), len(nb)) * 0.25)):
        return False
    from difflib import SequenceMatcher
    return SequenceMatcher(None, na, nb).ratio() >= DOUYIN_NAME_SIMILARITY


def is_douyin_user_messaged_recently(
    username: str, days: int = 30, account: Optional[str] = None,
) -> bool:
    """检查用户 N 天内是否已私信过（按账号隔离，模糊匹配容忍昵称变体）。

    传入 account 时只查该账号的发送记录，因此不同账号之间可以重复触达同一用户；
    account 为空时查全表，兼容历史调用口径。
    """
    if not normalize_douyin_username(username):
        return False
    sql = """
        SELECT username FROM douyin_messages
        WHERE status = 'sent'
          AND send_time >= datetime('now', 'localtime', ?)
    """
    params: list = [f"-{days} days"]
    if account:
        sql += " AND account = ?"
        params.append(account)
    rows = query_all(sql, tuple(params))
    return any(douyin_usernames_match(r.get("username", ""), username) for r in rows)


def get_douyin_today_count(account: Optional[str] = None) -> int:
    """获取今日已发送私信数（本地日期）；传入 account 时只统计该账号"""
    sql = """
        SELECT COUNT(*) AS n FROM douyin_messages
        WHERE status = 'sent'
          AND date(send_time) = date('now', 'localtime')
    """
    params: tuple = ()
    if account:
        sql += " AND account = ?"
        params = (account,)
    row = query_one(sql, params)
    return int(row["n"]) if row else 0
