"""多机数据汇总接口测试：幂等合并、事件关联与令牌校验。"""
from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app
from app.models.database import init_db

client = TestClient(app)


def _setup_db(monkeypatch, tmp_path: Path) -> Path:
    db = tmp_path / "boss_auto.db"
    monkeypatch.setattr("app.models.database.get_db_path", lambda: db)
    init_db()
    return db


def test_sync_ingest_is_idempotent_and_maps_click_event_id(monkeypatch, tmp_path: Path):
    _setup_db(monkeypatch, tmp_path)
    payload = {
        "machine_id": "mac-02",
        "events": [{
            "id": 11, "account": "account_b", "username": "峰爸",
            "status": "clicked", "click_time": f"{datetime.now():%Y-%m-%d} 10:00:00",
        }],
        "messages": [{
            "id": 22, "click_event_id": 11, "account": "account_b",
            "username": "峰爸", "message": "你好", "status": "sent",
            "send_time": f"{datetime.now():%Y-%m-%d} 10:00:10",
        }],
    }
    r1 = client.post("/api/sync/ingest", json=payload)
    assert r1.status_code == 200
    assert r1.json()["inserted_events"] == 1
    assert r1.json()["inserted_messages"] == 1

    r2 = client.post("/api/sync/ingest", json=payload)
    assert r2.json()["inserted_events"] == 0
    assert r2.json()["inserted_messages"] == 0
    assert r2.json()["duplicate"] == 2

    today = client.get("/api/stats/today", params={"account": "account_b"}).json()
    assert today["sent_count"] == 1
    assert today["clicked_count"] == 1

    status = client.get("/api/sync/status").json()
    assert status["machines"] == [{"machine": "mac-02", "total": 1}]


def test_sync_requires_token_when_configured(monkeypatch, tmp_path: Path):
    _setup_db(monkeypatch, tmp_path)
    monkeypatch.setenv("SYNC_TOKEN", "secret-token")
    payload = {"machine_id": "win-01", "events": [], "messages": []}

    assert client.post("/api/sync/ingest", json=payload).status_code == 401
    ok = client.post(
        "/api/sync/ingest", json=payload, headers={"X-Sync-Token": "secret-token"}
    )
    assert ok.status_code == 200
