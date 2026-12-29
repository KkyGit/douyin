"""实时日志接口测试：尾部读取、增量 offset、过滤与文件白名单。"""
from pathlib import Path

from fastapi.testclient import TestClient

from app.api.logs import _read_from_offset, _read_tail
from app.main import app

client = TestClient(app)


def test_read_tail_and_incremental_offset(tmp_path: Path):
    log = tmp_path / "douyin_dm.log"
    log.write_text("A1\nA2\nA3\n", encoding="utf-8")
    lines, offset = _read_tail(log, 2)
    assert lines == ["A2", "A3"]
    assert offset == log.stat().st_size

    # 无新增内容
    assert _read_from_offset(log, offset) == ([], offset)

    with log.open("a", encoding="utf-8") as f:
        f.write("B1\nB2\n")
    new_lines, new_offset = _read_from_offset(log, offset)
    assert new_lines == ["B1", "B2"]
    assert new_offset == log.stat().st_size

    # 正在写入的不完整行不返回，下一轮补齐
    with log.open("a", encoding="utf-8") as f:
        f.write("C1")
    lines, off = _read_from_offset(log, new_offset)
    assert lines == []
    assert off == new_offset
    with log.open("a", encoding="utf-8") as f:
        f.write("\n")
    lines, off = _read_from_offset(log, off)
    assert lines == ["C1"]


def test_tail_endpoint_filters_and_whitelist(monkeypatch, tmp_path: Path):
    log = tmp_path / "douyin_dm.log"
    log.write_text(
        "2026-12-29 16:00:01 [INFO] app: 正常一步\n"
        "2026-12-29 16:00:21 [WARNING] app.core.vlm: VLM 调用失败 Read timed out\n"
        "2026-12-29 16:00:22 [ERROR] app: 失败\n",
        encoding="utf-8",
    )
    monkeypatch.setattr("app.api.logs.get_log_dir", lambda: tmp_path)

    resp = client.get("/api/logs/tail", params={"lines": 10})
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["lines"]) == 3
    assert data["size"] == log.stat().st_size

    only_warn = client.get("/api/logs/tail", params={"lines": 10, "level": "WARNING"})
    assert len(only_warn.json()["lines"]) == 1
    assert "Read timed out" in only_warn.json()["lines"][0]

    only_kw = client.get("/api/logs/tail", params={"lines": 10, "keyword": "timed out"})
    assert len(only_kw.json()["lines"]) == 1

    bad = client.get("/api/logs/tail", params={"file": "../secret.txt"})
    assert "error" in bad.json()

    # 用 offset 增量读取
    inc = client.get("/api/logs/tail", params={"offset": data["offset"]})
    assert inc.json()["lines"] == []
