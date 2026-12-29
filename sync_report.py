#!/usr/bin/env python3
"""从机数据上报脚本（仅用标准库，Python 3.10+）

从机各自运行抖音点击任务，本脚本定时把本地 boss_auto.db 中的增量事件和私信
上报到主电脑的 /api/sync/ingest，主电脑按 machine_id 幂等合并。

用法：
  python sync_report.py --server http://192.168.1.200:8088 --machine-id mac-02 --once
  python sync_report.py --server http://192.168.1.200:8088 --machine-id mac-02 --interval 60

可选鉴权：主电脑设置 SYNC_TOKEN 环境变量后，从机传 --token 或设 SYNC_TOKEN。
"""
import argparse
import json
import os
import socket
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BATCH = 1000


def log(msg: str) -> None:
    print(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}", flush=True)


def load_state(path: Path) -> dict:
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"last_event_id": 0, "last_message_id": 0}


def save_state(path: Path, state: dict) -> None:
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def fetch_rows(db_path: Path, table: str, after_id: int) -> list[dict]:
    if not db_path.exists():
        log(f"本地数据库不存在: {db_path}，等待任务产生数据")
        return []
    conn = sqlite3.connect(str(db_path), timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        cur = conn.execute(
            f"SELECT * FROM {table} WHERE id > ? ORDER BY id LIMIT ?",
            (after_id, BATCH),
        )
        return [dict(row) for row in cur.fetchall()]
    finally:
        conn.close()


def post_batch(server: str, machine_id: str, payload: dict, token: str) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Sync-Token"] = token
    req = urllib.request.Request(
        f"{server.rstrip('/')}/api/sync/ingest", data=data, headers=headers, method="POST"
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def report_once(server: str, db_path: Path, state_path: Path,
                machine_id: str, token: str) -> bool:
    state = load_state(state_path)
    changed = False
    while True:
        events = fetch_rows(db_path, "douyin_click_events", int(state["last_event_id"]))
        messages = fetch_rows(db_path, "douyin_messages", int(state["last_message_id"]))
        if not events and not messages:
            if not changed:
                log("无新增记录")
            return True
        try:
            result = post_batch(
                server, machine_id,
                {"machine_id": machine_id, "events": events, "messages": messages},
                token,
            )
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            log(f"上报失败（下轮重试）: {e}")
            return False
        if events:
            state["last_event_id"] = max(int(r["id"]) for r in events)
        if messages:
            state["last_message_id"] = max(int(r["id"]) for r in messages)
        save_state(state_path, state)
        changed = True
        ev_new = result.get("inserted_events", 0)
        msg_new = result.get("inserted_messages", 0)
        log(
            f"上报成功: 事件 +{ev_new}(重复 {len(events) - ev_new}), "
            f"私信 +{msg_new}(重复 {len(messages) - msg_new})"
        )
        if len(events) < BATCH and len(messages) < BATCH:
            return True


def main() -> int:
    parser = argparse.ArgumentParser(description="抖音多机数据汇总上报脚本")
    parser.add_argument("--server", default="http://192.168.1.200:8088",
                        help="主电脑后端地址，如 http://192.168.1.200:8088")
    parser.add_argument("--db", default=str(ROOT / "backend" / "data" / "boss_auto.db"),
                        help="本机 SQLite 数据库路径")
    parser.add_argument("--state", default=str(ROOT / "sync_state.json"),
                        help="上报游标文件（记录已上报的最大 id）")
    parser.add_argument("--machine-id", default=socket.gethostname(),
                        help="从机唯一标识，建议填易记名称，如 mac-02 / win-01")
    parser.add_argument("--interval", type=int, default=60, help="轮询间隔秒数（默认 60）")
    parser.add_argument("--once", action="store_true", help="只上报一次后退出")
    parser.add_argument("--token", default=os.environ.get("SYNC_TOKEN", ""),
                        help="主电脑设置的 SYNC_TOKEN（也可通过环境变量传入）")
    args = parser.parse_args()

    log(f"从机={args.machine_id} 主服务={args.server} 数据库={args.db}")
    if args.once:
        return 0 if report_once(args.server, Path(args.db), Path(args.state),
                                args.machine_id, args.token) else 1

    while True:
        report_once(args.server, Path(args.db), Path(args.state),
                    args.machine_id, args.token)
        time.sleep(max(5, args.interval))


if __name__ == "__main__":
    sys.exit(main())
