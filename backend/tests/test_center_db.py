"""中心数据库（DATABASE_URL）路径测试：SQL 占位符转换、幂等建表与业务查询。"""
from datetime import datetime
from pathlib import Path

import pytest

from app.models import database as db


def test_to_sqlalchemy_sql_translates_placeholders():
    stmt, values = db._to_sqlalchemy_sql(
        "SELECT * FROM douyin_messages WHERE account = ? AND status = ?",
        ("account_a", "sent"),
    )
    assert str(stmt) == "SELECT * FROM douyin_messages WHERE account = :p0 AND status = :p1"
    assert values == {"p0": "account_a", "p1": "sent"}

    with pytest.raises(ValueError):
        db._to_sqlalchemy_sql("SELECT * FROM t WHERE a = ? AND b = ?", (1,))


def test_sqlite_date_functions_replaced_for_portable_db():
    """PostgreSQL 没有 date()/datetime('now','localtime',?)，需转成参数范围"""
    stmt, values = db._to_sqlalchemy_sql(
        "SELECT COUNT(*) FROM douyin_messages WHERE status = ? AND date(send_time) = ?",
        ("sent", "2026-12-28"),
    )
    text_sql = str(stmt)
    assert "date(" not in text_sql
    assert "send_time >= :p1 AND send_time < :p2" in text_sql
    assert values["p1"] == "2026-12-28 00:00:00"
    assert values["p2"] == "2026-12-29 00:00:00"

    stmt2, values2 = db._to_sqlalchemy_sql(
        "SELECT username FROM douyin_messages WHERE status = 'sent' "
        "AND send_time >= datetime('now', 'localtime', ?)",
        ("-30 days",),
    )
    assert "datetime(" not in str(stmt2)
    assert "send_time >= :p0" in str(stmt2)
    assert len(values2["p0"]) == 19

    # 今日计数不能用 SQLite 无参 date('now','localtime')
    stmt3, values3 = db._to_sqlalchemy_sql(
        "SELECT COUNT(*) AS n FROM douyin_messages WHERE date(send_time) = ? AND account = ?",
        ("2026-12-29", "account_a"),
    )
    assert "date(" not in str(stmt3)
    assert values3 == {
        "p0": "2026-12-29 00:00:00",
        "p1": "2026-12-30 00:00:00",
        "p2": "account_a",
    }


def test_center_db_via_database_url(monkeypatch, tmp_path: Path):
    """用 sqlite:/// 作为中心库替身，验证 SQLAlchemy DDL/CRUD 全链路"""
    url = f"sqlite:///{tmp_path / 'center.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    db._engine = None
    db._engine_url = ""
    try:
        assert db.use_remote_db() is True
        db.init_db()

        # 直接走 SQLAlchemy 分支验证翻译后的 SQL
        db.execute(
            "INSERT INTO douyin_click_events (account, username, status, click_time) "
            "VALUES (?, ?, ?, ?)",
            ("account_b", "峰爸", "clicked", f"{datetime.now():%Y-%m-%d} 10:00:00"),
        )
        db.execute(
            "INSERT INTO douyin_messages (account, username, message, status, send_time, click_event_id) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("account_b", "峰爸", "你好", "sent", f"{datetime.now():%Y-%m-%d} 10:00:10", 1),
        )
        row = db.query_one(
            "SELECT COUNT(*) AS c FROM douyin_messages WHERE status = ? AND account = ?",
            ("sent", "account_b"),
        )
        assert row["c"] == 1
        assert db.is_douyin_user_messaged_recently("峰爸", 30, account="account_b") is True
        assert db.get_douyin_today_count(account="account_b") >= 1

        # 业务写入需拿到有效自增 id，用于点击事件与私信记录关联
        event_id = db.record_douyin_click("小明", 100, 200, account="account_b")
        assert event_id > 0
        msg_id = db.record_douyin_message("小明", "你好", click_event_id=event_id, account="account_b")
        assert msg_id > 0
        assert db.set_douyin_conversion(event_id, replied=True, converted=True) is True
    finally:
        if db._engine:
            db._engine.dispose()
        db._engine = None
        db._engine_url = ""
        monkeypatch.delenv("DATABASE_URL", raising=False)
