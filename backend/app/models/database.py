"""SQLite 数据库操作

提供：
- init_db() 初始化所有表
- get_connection() 获取连接（调用方负责 with 关闭）
- 通用 CRUD 辅助函数

表结构见方案第十四节。
"""
import json
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Iterator, Optional

from app.utils.paths import get_db_path
from app.utils.logger import get_logger

logger = get_logger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS applications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_name TEXT NOT NULL,
    job_title TEXT,
    salary TEXT,
    city TEXT,
    job_score INTEGER,
    score_reasons TEXT,
    apply_time DATETIME DEFAULT CURRENT_TIMESTAMP,
    status TEXT DEFAULT 'applied',
    skip_reason TEXT
);

CREATE TABLE IF NOT EXISTS daily_stats (
    date TEXT PRIMARY KEY,
    total_scanned INTEGER DEFAULT 0,
    total_applied INTEGER DEFAULT 0,
    total_skipped INTEGER DEFAULT 0,
    blacklist_skipped INTEGER DEFAULT 0,
    duplicate_skipped INTEGER DEFAULT 0,
    low_score_skipped INTEGER DEFAULT 0,
    salary_skipped INTEGER DEFAULT 0,
    headhunter_skipped INTEGER DEFAULT 0,
    agent_skipped INTEGER DEFAULT 0,
    city_skipped INTEGER DEFAULT 0,
    limit_reached BOOLEAN DEFAULT 0,
    start_time DATETIME,
    end_time DATETIME
);

CREATE TABLE IF NOT EXISTS config_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    config_json TEXT,
    changed_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    changed_by TEXT DEFAULT 'web'
);

CREATE TABLE IF NOT EXISTS preflight_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    check_time DATETIME DEFAULT CURRENT_TIMESTAMP,
    browser_running BOOLEAN,
    on_boss_page BOOLEAN,
    logged_in BOOLEAN,
    resume_uploaded BOOLEAN,
    resume_completeness TEXT,
    has_direction BOOLEAN,
    screenshot_path TEXT,
    errors TEXT
);

CREATE INDEX IF NOT EXISTS idx_applications_company ON applications(company_name);
CREATE INDEX IF NOT EXISTS idx_applications_apply_time ON applications(apply_time);
CREATE INDEX IF NOT EXISTS idx_applications_status ON applications(status);
"""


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


def _migrate_schema(cur) -> None:
    """数据库迁移：为已有表补充新列（CREATE TABLE IF NOT EXISTS 不会改已存在的表）"""
    # daily_stats.salary_skipped（薪资过滤统计）
    cur.execute("PRAGMA table_info(daily_stats)")
    cols = [row[1] for row in cur.fetchall()]
    if "salary_skipped" not in cols:
        cur.execute("ALTER TABLE daily_stats ADD COLUMN salary_skipped INTEGER DEFAULT 0")
        logger.info("迁移: daily_stats 增加 salary_skipped 列")
    # 猎头/代招/城市过滤统计
    for col in ("headhunter_skipped", "agent_skipped", "city_skipped"):
        if col not in cols:
            cur.execute(f"ALTER TABLE daily_stats ADD COLUMN {col} INTEGER DEFAULT 0")
            logger.info("迁移: daily_stats 增加 %s 列", col)

    # apply_time 时区修正（一次性）：历史记录走列默认值 CURRENT_TIMESTAMP
    # 生成的是 UTC，前端按本地时区解析显示早 8 小时。按本机时区偏移把
    # 历史值 +offset 修正为本地时间。user_version 标记防止重复执行。
    ver = cur.execute("PRAGMA user_version").fetchone()[0]
    if ver < 1:
        offset_sec = -time.timezone if time.localtime().tm_isdst == 0 else -time.altzone
        offset_min = int(round(offset_sec / 60))
        if offset_min:
            cur.execute(
                "UPDATE applications SET apply_time = datetime(apply_time, ?)",
                (f"+{offset_min} minutes",),
            )
        cur.execute("PRAGMA user_version = 1")
        logger.info("迁移: apply_time 历史UTC时间已修正为本地时间(+%d分钟)", offset_min)


def init_db() -> None:
    """初始化数据库（幂等）"""
    db_path = get_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with get_cursor() as cur:
        cur.executescript(_SCHEMA)
        _migrate_schema(cur)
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


# ----------------- 业务便捷函数 -----------------


def record_application(
    company_name: str,
    job_title: str = "",
    salary: str = "",
    city: str = "",
    job_score: Optional[int] = None,
    score_reasons: Optional[list] = None,
    status: str = "applied",
    skip_reason: Optional[str] = None,
) -> int:
    """记录一条投递/跳过事件"""
    reasons_json = json.dumps(score_reasons, ensure_ascii=False) if score_reasons else None
    # 显式写本地时间：列默认值 CURRENT_TIMESTAMP 生成 UTC，前端按本地
    # 时区解析导致显示比实际早 8 小时（daily_stats 同样用本地时间保持一致）
    apply_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return execute(
        """
        INSERT INTO applications
            (company_name, job_title, salary, city, job_score, score_reasons, status, skip_reason, apply_time)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (company_name, job_title, salary, city, job_score, reasons_json, status, skip_reason, apply_time),
    )


def is_company_applied_recently(company_name: str, days: int = 3) -> bool:
    """检查指定公司 N 天内是否已投递过（去重）"""
    row = query_one(
        """
        SELECT 1 FROM applications
        WHERE company_name = ?
          AND status = 'applied'
          AND apply_time >= datetime('now', 'localtime', ?)
        LIMIT 1
        """,
        (company_name, f"-{days} days"),
    )
    return row is not None


def ensure_daily_stats(date_str: Optional[str] = None) -> str:
    """确保某日的统计行存在，返回日期字符串"""
    if not date_str:
        date_str = datetime.now().strftime("%Y-%m-%d")
    execute(
        """
        INSERT OR IGNORE INTO daily_stats (date, start_time) VALUES (?, ?)
        """,
        (date_str, datetime.now().isoformat(timespec="seconds")),
    )
    return date_str


def increment_daily_stat(date_str: str, column: str, delta: int = 1) -> None:
    """安全自增 daily_stats 的某一列"""
    allowed = {
        "total_scanned", "total_applied", "total_skipped",
        "blacklist_skipped", "duplicate_skipped", "low_score_skipped",
        "salary_skipped", "headhunter_skipped", "agent_skipped", "city_skipped",
    }
    if column not in allowed:
        raise ValueError(f"非法字段: {column}")
    ensure_daily_stats(date_str)
    with get_cursor() as cur:
        cur.execute(
            f"UPDATE daily_stats SET {column} = {column} + ? WHERE date = ?",
            (delta, date_str),
        )


def get_today_stats() -> dict:
    """获取今日统计"""
    date_str = datetime.now().strftime("%Y-%m-%d")
    ensure_daily_stats(date_str)
    row = query_one("SELECT * FROM daily_stats WHERE date = ?", (date_str,))
    return dict(row) if row else {"date": date_str}


def set_limit_reached(date_str: Optional[str] = None) -> None:
    """标记某日已达到投递上限"""
    if not date_str:
        date_str = datetime.now().strftime("%Y-%m-%d")
    ensure_daily_stats(date_str)
    execute(
        "UPDATE daily_stats SET limit_reached = 1 WHERE date = ?",
        (date_str,),
    )
