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
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any, Iterator, Optional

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
    douyin_uid TEXT,
    avatar_sig TEXT,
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
    douyin_uid TEXT,
    avatar_sig TEXT,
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
CREATE INDEX IF NOT EXISTS idx_douyin_messages_uid
    ON douyin_messages(account, douyin_uid);
CREATE INDEX IF NOT EXISTS idx_douyin_messages_avatar_sig
    ON douyin_messages(account, avatar_sig);
CREATE INDEX IF NOT EXISTS idx_douyin_click_events_uid
    ON douyin_click_events(account, douyin_uid);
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
    "douyin_uid": "TEXT",
    "avatar_sig": "TEXT",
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
    "douyin_uid": "TEXT",
    "avatar_sig": "TEXT",
}


# ----------------- 中心数据库支持（PostgreSQL / MySQL） -----------------
# 默认仍使用本机 SQLite；设置 DATABASE_URL 后所有读写走中心库，
# 多台机器共用同一份去重/每日上限/历史数据（关键词仍由各机本地配置）。

_engine = None
_engine_url = ""


def get_database_url() -> str:
    return os.environ.get("DATABASE_URL", "").strip()


def use_remote_db() -> bool:
    """是否通过 DATABASE_URL 使用独立数据库（Docker PostgreSQL/MySQL 等）"""
    return bool(get_database_url())


def _get_engine():
    """按 DATABASE_URL 创建并缓存 SQLAlchemy 引擎"""
    global _engine, _engine_url
    url = get_database_url()
    if not url:
        return None
    from sqlalchemy import create_engine

    # requirements 装的是 psycopg 3 / pymysql，给未指定驱动的 URL 补上驱动前缀
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    elif url.startswith("postgres://"):
        url = "postgresql+psycopg://" + url[len("postgres://"):]
    elif url.startswith("mysql://"):
        url = "mysql+pymysql://" + url[len("mysql://"):]

    if _engine is None or _engine_url != url:
        try:
            _engine = create_engine(url, pool_pre_ping=True, future=True)
            _engine_url = url
        except ImportError as e:
            raise RuntimeError(
                "使用 DATABASE_URL 需要安装 sqlalchemy 与对应驱动："
                "PostgreSQL 装 psycopg[binary]，MySQL 装 pymysql"
            ) from e
    return _engine


# SQLite 专有日期表达式 → 通用参数化范围查询（PostgreSQL / MySQL 同样可用）
_SQLITE_DATE_EXPR = re.compile(
    r"date\(([A-Za-z_][\w.]*)\)\s*=\s*\?"
    r"|datetime\(\s*'now'\s*,\s*'localtime'\s*,\s*\?\s*\)",
    re.IGNORECASE,
)


def _expand_sqlite_datetime(sql: str, params: tuple | list = ()) -> tuple[str, list]:
    """改写 SQLite 的 date() 与 datetime('now','localtime',offset)，在 Python 侧算好边界"""
    values = list(params or ())
    pos = 0
    replacements: dict[int, list] = {}
    chunks: list[str] = []
    for match in _SQLITE_DATE_EXPR.finditer(sql):
        # 按 ? 在 SQL 中的实际位置取参数（日期表达式前可能还有其他占位符）
        idx = sql.count("?", 0, match.start())
        if idx >= len(values):
            raise ValueError("SQL 日期函数缺少对应参数")
        chunks.append(sql[pos:match.start()])
        raw = str(values[idx])
        if match.group(1):
            col = match.group(1)
            day = datetime.strptime(raw[:10], "%Y-%m-%d").date()
            chunks.append(f"({col} >= ? AND {col} < ?)")
            replacements[idx] = [
                day.strftime("%Y-%m-%d 00:00:00"),
                (day + timedelta(days=1)).strftime("%Y-%m-%d 00:00:00"),
            ]
        else:
            try:
                days = int(raw.split()[0]) if "day" in raw else 0
            except (ValueError, IndexError):
                days = 0
            cutoff = (datetime.now() + timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
            chunks.append("?")
            replacements[idx] = [cutoff]
        pos = match.end()
    chunks.append(sql[pos:])
    expanded: list = []
    for i, value in enumerate(values):
        expanded.extend(replacements.get(i, [value]))
    return "".join(chunks), expanded


def _to_sqlalchemy_sql(sql: str, params: tuple | list = ()):
    """把 SQLite 的 ? 占位符与日期函数转成 SQLAlchemy text() 的命名参数"""
    from sqlalchemy import text

    sql, values = _expand_sqlite_datetime(sql, params)
    parts = sql.split("?")
    if len(parts) - 1 != len(values):
        raise ValueError(f"SQL 占位符数量与参数不匹配: {len(parts) - 1} vs {len(values)}")
    out = parts[0]
    for i, part in enumerate(parts[1:]):
        out += f":p{i}" + part
    return text(out), {f"p{i}": v for i, v in enumerate(values)}


def _init_remote_db() -> None:
    """用 SQLAlchemy Metadata 在中心库幂等建表（兼容 PostgreSQL / MySQL）"""
    from sqlalchemy import (
        Column, DateTime, Index, Integer, MetaData, String, Table, Text, text,
    )

    engine = _get_engine()
    md = MetaData()
    Table(
        "config_history", md,
        Column("id", Integer, primary_key=True, autoincrement=True),
        Column("config_json", Text),
        Column("changed_at", DateTime, server_default=text("CURRENT_TIMESTAMP")),
        Column("changed_by", String(64), server_default=text("'web'")),
    )
    Table(
        "douyin_click_events", md,
        Column("id", Integer, primary_key=True, autoincrement=True),
        Column("sync_key", String(128), index=True, unique=True),
        Column("account", String(64), server_default=text("''")),
        Column("username", String(255), nullable=False),
        Column("normalized_username", String(255)),
        Column("douyin_uid", String(128)),
        Column("avatar_sig", String(128)),
        Column("avatar_x", Integer), Column("avatar_y", Integer),
        Column("comment_text", Text),
        Column("source", String(64), server_default=text("'comments'")),
        Column("status", String(32), server_default=text("'clicked'")),
        Column("skip_reason", Text),
        Column("click_time", DateTime, server_default=text("CURRENT_TIMESTAMP")),
        Column("video_index", Integer, server_default=text("1")),
        Column("intent_keyword", String(128)), Column("template_name", String(128)),
        Index("idx_dc_normalized_username", "normalized_username"),
        Index("idx_dc_click_time", "click_time"),
        Index("idx_dc_status", "status"),
        Index("idx_dc_video_index", "video_index"),
        Index("idx_dc_account", "account"),
    )
    Table(
        "douyin_messages", md,
        Column("id", Integer, primary_key=True, autoincrement=True),
        Column("sync_key", String(128), index=True, unique=True),
        Column("click_event_id", Integer),
        Column("account", String(64), server_default=text("''")),
        Column("username", String(255), nullable=False),
        Column("normalized_username", String(255)),
        Column("douyin_uid", String(128)),
        Column("avatar_sig", String(128)),
        Column("panel_username", String(255)),
        Column("message", Text),
        Column("status", String(32), server_default=text("'sent'")),
        Column("skip_reason", Text),
        Column("source", String(64)),
        Column("send_time", DateTime, server_default=text("CURRENT_TIMESTAMP")),
        Column("video_index", Integer, server_default=text("1")),
        Column("intent_keyword", String(128)), Column("template_name", String(128)),
        # 用 0/1 整数与 SQLite BOOLEAN 保持一致（统计 SQL 用 replied = 1 比较）
        Column("replied", Integer, server_default=text("0")),
        Column("converted", Integer, server_default=text("0")),
        Column("conversion_note", Text),
        Column("updated_at", DateTime),
        Index("idx_dm_normalized_username", "normalized_username"),
        Index("idx_dm_send_time", "send_time"),
        Index("idx_dm_status", "status"),
        Index("idx_dm_click_event_id", "click_event_id"),
        Index("idx_dm_video_index", "video_index"),
        Index("idx_dm_replied", "replied"),
        Index("idx_dm_account", "account"),
        Index("idx_dm_uid", "account", "douyin_uid"),
        Index("idx_dm_avatar_sig", "account", "avatar_sig"),
        Index("idx_dc_uid", "account", "douyin_uid"),
    )
    md.create_all(engine)
    # 已存在的中心库表补列 + 补索引（create_all 不会给老表加列）
    from sqlalchemy import inspect

    insp = inspect(engine)
    with engine.begin() as conn:
        for table, cols in (
            ("douyin_messages", _DOUYIN_MESSAGE_MIGRATION_COLUMNS),
            ("douyin_click_events", _DOUYIN_CLICK_MIGRATION_COLUMNS),
        ):
            if not insp.has_table(table):
                continue
            existing = {c["name"] for c in insp.get_columns(table)}
            for col in cols:
                if col not in existing:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col} TEXT"))
                    logger.info("中心库迁移: %s 增加 %s 列", table, col)
        for stmt in (
            "CREATE INDEX IF NOT EXISTS idx_dm_uid ON douyin_messages(account, douyin_uid)",
            "CREATE INDEX IF NOT EXISTS idx_dm_avatar_sig ON douyin_messages(account, avatar_sig)",
            "CREATE INDEX IF NOT EXISTS idx_dc_uid ON douyin_click_events(account, douyin_uid)",
        ):
            try:
                conn.execute(text(stmt))
            except Exception as e:
                logger.warning("中心库索引创建跳过: %s", e)
    logger.info("中心数据库已初始化: %s", get_database_url().split("@")[-1])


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
    """初始化数据库（幂等）：DATABASE_URL 指向中心库时建中心表，否则本机 SQLite"""
    if use_remote_db():
        _init_remote_db()
        return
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
    if use_remote_db():
        stmt, values = _to_sqlalchemy_sql(sql, params)
        with _get_engine().connect() as conn:
            rows = conn.execute(stmt, values).mappings().all()
        return [dict(r) for r in rows]
    with get_cursor() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall()
    return [dict(r) for r in rows]


def query_one(sql: str, params: tuple = ()) -> Optional[dict]:
    if use_remote_db():
        stmt, values = _to_sqlalchemy_sql(sql, params)
        with _get_engine().connect() as conn:
            row = conn.execute(stmt, values).mappings().first()
        return dict(row) if row else None
    with get_cursor() as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
    return dict(row) if row else None


def execute(sql: str, params: tuple = ()) -> int:
    """执行单条语句，返回自增 id"""
    if use_remote_db():
        engine = _get_engine()
        is_insert = sql.lstrip().upper().startswith("INSERT")
        if is_insert and engine.dialect.name == "postgresql" and "RETURNING" not in sql.upper():
            sql = sql.rstrip().rstrip(";") + " RETURNING id"
        stmt, values = _to_sqlalchemy_sql(sql, params)
        with engine.begin() as conn:
            result = conn.execute(stmt, values)
            if is_insert and engine.dialect.name == "postgresql":
                return int(result.scalar() or 0)
            try:
                return int(result.lastrowid or 0)
            except (AttributeError, NotImplementedError):
                return 0
    with get_cursor() as cur:
        cur.execute(sql, params)
        return cur.lastrowid


# ----------------- 抖音点击事件 -----------------


def normalize_douyin_username(username: str) -> str:
    """抖音用户名去重归一化：保留字母/数字/汉字并小写，忽略空格、标点与表情差异。

    VLM 对同一用户可能返回「ming.🐰」「ming 🐰」「ming🐰」等变体，归一化后均为「ming」。
    纯表情/符号昵称没有字母数字时，退化为「去空白与变体符的符号序列」作为精确身份键，
    避免归一化为空串导致所有去重短路（如「👈👉」）。
    """
    raw = (username or "").casefold()
    alnum = "".join(ch for ch in raw if ch.isalnum())
    if alnum:
        return alnum
    return "".join(
        ch for ch in raw
        if not ch.isspace() and ch not in "\ufe0f\u200b\u200c\u200d"
    )


def normalize_douyin_uid(uid: str) -> str:
    """抖音号归一化：只保留字母数字并大写，去除空格与「抖音号：」等前缀。

    带「万/千/k/w」等数量单位的是粉丝/获赞数而非抖音号，直接拒绝，
    避免 VLM 把统计数字误当身份主键污染去重。
    """
    raw = str(uid or "").strip()
    if "：" in raw:
        raw = raw.split("：", 1)[-1]
    if ":" in raw:
        raw = raw.split(":", 1)[-1]
    if any(ch in raw for ch in "万千kwKW."):
        return ""
    return "".join(ch for ch in raw.upper() if ch.isalnum())


def normalize_avatar_sig(sig: Optional[str]) -> str:
    """头像缩略图签名归一化（去空白，限制长度）"""
    return "".join(str(sig or "").split())[:128]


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
    douyin_uid: str = "",
    avatar_sig: Optional[str] = None,
) -> int:
    """记录一次评论区头像点击事件，返回事件 id（dry_run 不要调用）"""
    click_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return execute(
        """
        INSERT INTO douyin_click_events
            (account, username, normalized_username, douyin_uid, avatar_sig,
             avatar_x, avatar_y, comment_text,
             source, status, click_time, video_index, intent_keyword, template_name)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'clicked', ?, ?, ?, ?)
        """,
        (
            account or "",
            username,
            normalize_douyin_username(username),
            normalize_douyin_uid(douyin_uid),
            normalize_avatar_sig(avatar_sig),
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
    douyin_uid: str = "",
    avatar_sig: Optional[str] = None,
) -> int:
    """记录一条抖音私信，保留旧调用签名并支持 uid/头像身份与事件关联"""
    send_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return execute(
        """
        INSERT INTO douyin_messages
            (click_event_id, account, username, normalized_username, douyin_uid,
             avatar_sig, panel_username, message, status, skip_reason, source, send_time,
             video_index, intent_keyword, template_name, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            click_event_id,
            account or "",
            username,
            normalized_username or normalize_douyin_username(username),
            normalize_douyin_uid(douyin_uid),
            normalize_avatar_sig(avatar_sig),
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
    if use_remote_db():
        stmt, values = _to_sqlalchemy_sql(
            f"UPDATE douyin_messages SET {', '.join(sets)} WHERE click_event_id = ?",
            tuple(params),
        )
        with _get_engine().begin() as conn:
            result = conn.execute(stmt, values)
            return result.rowcount > 0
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
    # 纯符号昵称只做精确匹配，避免不同表情组合被模糊相似度误合并
    if not any(ch.isalnum() for ch in na) or not any(ch.isalnum() for ch in nb):
        return False
    # 长度相差过大不可能是同一昵称的噪音变体，先排除避免短名误匹配长名
    if abs(len(na) - len(nb)) > max(2, int(max(len(na), len(nb)) * 0.25)):
        return False
    from difflib import SequenceMatcher
    return SequenceMatcher(None, na, nb).ratio() >= DOUYIN_NAME_SIMILARITY


def is_douyin_uid_messaged_recently(
    uid: str, days: int = 30, account: Optional[str] = None,
) -> bool:
    """按抖音号精确判断 N 天内是否已私信过（身份主键，不受昵称变化影响）。"""
    norm = normalize_douyin_uid(uid)
    if not norm:
        return False
    sql = """
        SELECT 1 AS ok FROM douyin_messages
        WHERE status = 'sent'
          AND douyin_uid = ?
          AND send_time >= datetime('now', 'localtime', ?)
    """
    params: list = [norm, f"-{days} days"]
    if account:
        sql += " AND account = ?"
        params.append(account)
    return bool(query_one(sql + " LIMIT 1", tuple(params)))


def is_douyin_avatar_messaged_recently(
    avatar_sig: Optional[str], days: int = 30, account: Optional[str] = None,
) -> bool:
    """按头像签名判断 N 天内是否已私信过（抖音号不可读时的兜底）。"""
    sig = normalize_avatar_sig(avatar_sig)
    if not sig:
        return False
    sql = """
        SELECT 1 AS ok FROM douyin_messages
        WHERE status = 'sent'
          AND avatar_sig = ?
          AND send_time >= datetime('now', 'localtime', ?)
    """
    params: list = [sig, f"-{days} days"]
    if account:
        sql += " AND account = ?"
        params.append(account)
    return bool(query_one(sql + " LIMIT 1", tuple(params)))


def is_douyin_user_messaged_recently(
    username: str, days: int = 30, account: Optional[str] = None,
    *, uid: str = "", avatar_sig: Optional[str] = None,
) -> bool:
    """检查用户 N 天内是否已私信过（按账号隔离）。

    优先级：抖音号精确匹配 → 头像签名 → 昵称归一化/模糊匹配。
    纯表情/符号昵称退化为符号身份键，不再因归一化为空而短路。
    """
    if uid and is_douyin_uid_messaged_recently(uid, days, account):
        return True
    if avatar_sig and is_douyin_avatar_messaged_recently(avatar_sig, days, account):
        return True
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
          AND date(send_time) = ?
    """
    params: list = [datetime.now().strftime("%Y-%m-%d")]
    if account:
        sql += " AND account = ?"
        params.append(account)
    row = query_one(sql, tuple(params))
    return int(row["n"]) if row else 0
