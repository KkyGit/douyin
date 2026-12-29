# -*- coding: utf-8 -*-
"""抖音统计 API 聚合测试（临时 SQLite，不依赖真实数据）"""
import asyncio
import shutil
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app.api.stats as stats_api
import app.models.database as db


@pytest.fixture
def temp_db(monkeypatch):
    """把数据库指向临时文件并建表（不依赖 pytest tmp_path，避免沙箱限制）"""
    td = tempfile.mkdtemp(prefix="dy_stats_")
    db_path = Path(td) / "stats_test.db"
    monkeypatch.setattr(db, "get_db_path", lambda: db_path)
    monkeypatch.setattr(stats_api, "get_douyin_params", lambda: {"daily_limit": 5})
    db.init_db()
    yield db_path
    shutil.rmtree(td, ignore_errors=True)


def _ts(days_ago: int) -> str:
    return (datetime.now() - timedelta(days=days_ago)).strftime("%Y-%m-%d %H:%M:%S")


def _seed_today():
    """2 次点击（1 sent / 1 clicked）+ 1 次重复跳过 + 1 条私信"""
    e1 = db.execute(
        """INSERT INTO douyin_click_events
           (username, normalized_username, avatar_x, avatar_y, comment_text, source,
            status, click_time)
           VALUES (?, ?, ?, ?, ?, 'comments', ?, ?)""",
        ("koi", "koi", 100, 200, "你好呀", "sent", _ts(0)),
    )
    e2 = db.execute(
        """INSERT INTO douyin_click_events
           (username, normalized_username, avatar_x, avatar_y, status, skip_reason, click_time)
           VALUES (?, ?, ?, ?, 'skipped', ?, ?)""",
        ("alice", "alice", 100, 300, "重复用户", _ts(0)),
    )
    db.execute(
        """INSERT INTO douyin_messages
           (click_event_id, username, normalized_username, panel_username, message,
            status, source, send_time)
           VALUES (?, ?, ?, ?, ?, 'sent', 'comments', ?)""",
        (e1, "koi", "koi", "koi.🐰", "你好", _ts(0)),
    )
    db.execute(
        """INSERT INTO douyin_click_events
           (username, normalized_username, avatar_x, avatar_y, status, click_time)
           VALUES (?, ?, ?, ?, 'clicked', ?)""",
        ("bob", "bob", 100, 400, _ts(1)),
    )
    return e1, e2


def test_today_aggregation(temp_db):
    _seed_today()
    result = asyncio.run(stats_api.get_today_stats())
    assert result["sent_count"] == 1
    assert result["clicked_count"] == 1      # sent（skipped 不算）
    assert result["unique_users"] == 1
    assert result["scanned_count"] == 2      # 今日 2 条事件
    assert result["duplicate_skipped"] == 1
    assert result["total_skipped"] == 1
    assert result["limit_reached"] is False
    assert result["daily_limit"] == 5
    assert result["start_time"] and result["end_time"]


def test_events_filters_and_fields(temp_db):
    e1, _ = _seed_today()
    result = asyncio.run(stats_api.list_events(
        limit=10, offset=0, status="applied", date=None, username=None,
    ))
    assert result["total"] == 1
    item = result["items"][0]
    assert item["id"] == e1
    assert set((
        "username", "avatar_x", "avatar_y", "comment_text", "source", "status",
        "skip_reason", "clicked_at", "sent_content", "panel_username",
        "sent_at", "message_status",
    )) <= set(item)
    assert item["sent_content"] == "你好"
    assert item["panel_username"] == "koi.🐰"

    skipped = asyncio.run(stats_api.list_events(
        limit=10, offset=0, status="skipped", date=None, username=None,
    ))
    assert skipped["total"] == 1 and skipped["items"][0]["username"] == "alice"
    by_name = asyncio.run(stats_api.list_events(
        limit=10, offset=0, status=None, date=None, username="bob",
    ))
    assert by_name["total"] == 1 and by_name["items"][0]["username"] == "bob"


def test_daily_fills_missing_days(temp_db):
    _seed_today()
    result = asyncio.run(stats_api.get_daily_stats(days=3))
    assert len(result) == 3
    dates = [row["date"] for row in result]
    assert dates == sorted(dates)
    assert result[-1]["sent_count"] == 1
    assert result[-1]["clicked_count"] == 1
    assert result[0]["sent_count"] == 0
    assert result[0]["total_skipped"] == 0
    assert result[0]["daily_limit"] == 5


# ----------------- 截流获客：意向跳过 / 转化统计 / PATCH 接口 -----------------


def test_conversion_updates_stats(temp_db):
    """conversion 更新后 replied/converted 统计与事件明细同步"""
    from fastapi import HTTPException

    e1, _ = _seed_today()

    # 更新转化信息
    assert db.set_douyin_conversion(e1, replied=True, converted=False, note="已加微信") is True
    # 找不到消息返回 False
    assert db.set_douyin_conversion(99999, replied=True) is False

    result = asyncio.run(stats_api.get_today_stats())
    assert result["replied_count"] == 1
    assert result["converted_count"] == 0

    # 再次更新 converted
    assert db.set_douyin_conversion(e1, converted=True) is True
    result = asyncio.run(stats_api.get_today_stats())
    assert result["replied_count"] == 1
    assert result["converted_count"] == 1

    # 多日统计也带新字段
    daily = asyncio.run(stats_api.get_daily_stats(days=1))
    assert daily[-1]["replied_count"] == 1
    assert daily[-1]["converted_count"] == 1

    # 事件明细新增字段
    events = asyncio.run(stats_api.list_events(
        limit=10, offset=0, status="applied", date=None, username=None,
    ))
    item = events["items"][0]
    for key in ("video_index", "intent_keyword", "template_name",
                "replied", "converted", "conversion_note", "updated_at"):
        assert key in item, f"missing event field: {key}"
    assert item["replied"] == 1
    assert item["converted"] == 1
    assert item["conversion_note"] == "已加微信"
    assert item["updated_at"]

    # PATCH 接口：成功 / 404
    resp = asyncio.run(stats_api.update_conversion(
        e1, stats_api.ConversionUpdate(replied=True, converted=True, note="成交"),
    ))
    assert resp == {"success": True, "message": "已更新"}
    with pytest.raises(HTTPException) as exc:
        asyncio.run(stats_api.update_conversion(
            99999, stats_api.ConversionUpdate(replied=True),
        ))
    assert exc.value.status_code == 404


def test_intent_skipped_stat(temp_db):
    """click_events 的意向跳过计入 today/daily 的 intent_skipped"""
    db.execute(
        """INSERT INTO douyin_click_events
           (username, normalized_username, avatar_x, avatar_y, status, skip_reason, click_time)
           VALUES (?, ?, ?, ?, 'skipped', ?, ?)""",
        ("nointent", "nointent", 100, 500, "未命中意向关键词:想学", _ts(0)),
    )
    result = asyncio.run(stats_api.get_today_stats())
    assert result["intent_skipped"] == 1

    daily = asyncio.run(stats_api.get_daily_stats(days=1))
    assert daily[-1]["intent_skipped"] == 1


def test_profile_filter_skipped_stat(temp_db):
    """click_events 的主页身份跳过计入 today/daily 的 profile_filter_skipped"""
    db.execute(
        """INSERT INTO douyin_click_events
           (username, normalized_username, avatar_x, avatar_y, status, skip_reason, click_time)
           VALUES (?, ?, ?, ?, 'skipped', ?, ?)""",
        ("peer", "peer", 100, 700, "主页身份不符:作品数5<=20", _ts(0)),
    )
    result = asyncio.run(stats_api.get_today_stats())
    assert result["profile_filter_skipped"] == 1
    assert result["total_skipped"] == 1

    daily = asyncio.run(stats_api.get_daily_stats(days=1))
    assert daily[-1]["profile_filter_skipped"] == 1


def test_video_intent_event_filters(temp_db):
    """events 支持 video_index / intent_only 过滤"""
    e3 = db.execute(
        """INSERT INTO douyin_click_events
           (username, normalized_username, avatar_x, avatar_y, status, click_time,
            video_index, intent_keyword, template_name)
           VALUES (?, ?, ?, ?, 'clicked', ?, ?, ?, ?)""",
        ("video_user", "video_user", 100, 600, _ts(0), 3, "咨询", "模板A"),
    )
    by_video = asyncio.run(stats_api.list_events(
        limit=10, offset=0, status=None, date=None, username=None,
        video_index=3, intent_only=False,
    ))
    assert by_video["total"] == 1 and by_video["items"][0]["id"] == e3
    assert by_video["items"][0]["video_index"] == 3
    assert by_video["items"][0]["intent_keyword"] == "咨询"
    assert by_video["items"][0]["template_name"] == "模板A"

    by_intent = asyncio.run(stats_api.list_events(
        limit=10, offset=0, status=None, date=None, username=None,
        video_index=None, intent_only=True,
    ))
    assert by_intent["total"] == 1 and by_intent["items"][0]["id"] == e3


def test_account_scoped_dedup_and_daily_count(temp_db):
    """同一账号内去重，不同账号之间可重复私信同一用户；今日上限也按账号隔离"""
    db.record_douyin_message("a用户", "你好", status="sent", account="account_a")
    assert db.is_douyin_user_messaged_recently("a用户", 30, account="account_a") is True
    assert db.is_douyin_user_messaged_recently("a用户.🐰", 30, account="account_a") is True
    assert db.is_douyin_user_messaged_recently("a用户", 30, account="account_b") is False
    assert db.is_douyin_user_messaged_recently("a用户.🐰", 30, account="account_b") is False
    assert db.get_douyin_today_count("account_a") == 1
    assert db.get_douyin_today_count("account_b") == 0
    assert db.get_douyin_today_count() == 1


def test_click_events_record_account_and_filter(temp_db):
    """点击事件带账号落库，events 接口可按账号过滤并返回账号字段"""
    e1 = db.record_douyin_click("a用户", 100, 200, account="account_a")
    db.record_douyin_click("b用户", 100, 300, account="account_b")

    res = asyncio.run(stats_api.list_events(
        limit=10, offset=0, status=None, date=None, username=None,
        video_index=None, intent_only=False, account="account_a",
    ))
    assert res["total"] == 1
    assert res["items"][0]["id"] == e1
    assert res["items"][0]["account"] == "account_a"


def test_today_stats_account_filter(temp_db):
    """今日统计按账号过滤，limit_reached 也只按当前账号的发送数判断"""
    db.record_douyin_click("a用户", 100, 200, account="account_a")
    db.record_douyin_message("a用户", "你好", status="sent", account="account_a")
    e2 = db.record_douyin_click("b用户", 100, 300, account="account_b")
    db.record_douyin_message("b用户", "你好", status="sent",
                             click_event_id=e2, account="account_b")
    db.set_douyin_conversion(e2, replied=True, converted=True)

    only_a = asyncio.run(stats_api.get_today_stats(account="account_a"))
    assert only_a["sent_count"] == 1
    assert only_a["clicked_count"] == 1
    assert only_a["replied_count"] == 0
    assert only_a["converted_count"] == 0
    assert only_a["limit_reached"] is False

    only_b = asyncio.run(stats_api.get_today_stats(account="account_b"))
    assert only_b["sent_count"] == 1
    assert only_b["clicked_count"] == 1
    assert only_b["replied_count"] == 1
    assert only_b["converted_count"] == 1

    all_accounts = asyncio.run(stats_api.get_today_stats())
    assert all_accounts["sent_count"] == 2



def test_account_stats_breakdown(temp_db):
    """按账号汇总返回今日活跃账号数与每个账号明细，合计等于全账号统计"""
    db.record_douyin_click("a用户", 100, 200, account="account_a")
    db.record_douyin_message("a用户", "你好", status="sent", account="account_a")
    db.record_douyin_click("b用户", 100, 300, account="account_b")
    db.record_douyin_click("b2用户", 100, 400, account="account_b")
    db.record_douyin_message("b用户", "你好", status="sent", account="account_b")

    res = asyncio.run(stats_api.get_account_stats())
    assert res["account_count"] == 2
    assert res["accounts"] == ["account_a", "account_b"]
    assert res["total"]["sent_count"] == 2
    assert res["total"]["clicked_count"] == 3
    by_account = {item["account"]: item for item in res["items"]}
    assert by_account["account_a"]["sent_count"] == 1
    assert by_account["account_b"]["sent_count"] == 1
    assert by_account["account_b"]["clicked_count"] == 2

def test_machine_role_from_env(monkeypatch):
    """ROLE=host 标记主机，未设置默认从机；仅影响前端视图"""
    from app.api import router as api_router
    monkeypatch.setattr(api_router, "get_app_root", lambda: Path(tempfile.mkdtemp(prefix="dy_role_")))
    monkeypatch.delenv("ROLE", raising=False)
    assert api_router.get_machine_role() == "slave"
    assert asyncio.run(api_router.health())["role"] == "slave"
    monkeypatch.setenv("ROLE", "host")
    assert api_router.get_machine_role() == "host"
    assert asyncio.run(api_router.health())["role"] == "host"
