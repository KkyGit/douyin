#!/usr/bin/env bash
# 一键清空抖音私信/点击/去重数据（中心库 + 本机 SQLite），双击即可运行
# 不清空 config_history 与任何配置文件；运行前要求没有正在执行的任务。
set -e
cd "$(dirname "$0")"

ROOT="$(pwd)"

# 读取 .env.local 中的 DATABASE_URL 等配置（不回显密钥）
if [ -f "$ROOT/.env.local" ]; then
  set -a
  # shellcheck disable=SC1091
  source "$ROOT/.env.local"
  set +a
fi

echo "===== 清空抖音私信/点击/去重数据 ====="

# 若后端在跑，检查是否有活跃任务
if curl -sf http://127.0.0.1:8088/api/task/status >/dev/null 2>&1; then
  STATUS="$(curl -sf http://127.0.0.1:8088/api/task/status)"
  if printf '%s' "$STATUS" | grep -q '"state":"running"'; then
    echo "[STOP] 当前有任务正在运行，请先在页面停止任务再清空。"
    exit 1
  fi
fi

python3 - <<'PY'
import sys
from pathlib import Path

backend = Path.cwd() / "backend"
sys.path.insert(0, str(backend))

from app.models import database as db  # noqa: E402

TABLES = ("douyin_messages", "douyin_click_events")


def clear_current(label: str) -> None:
    db.init_db()
    before = {t: db.query_one(f"SELECT COUNT(*) AS n FROM {t}")["n"] for t in TABLES}
    for t in TABLES:
        try:
            db.execute(f"TRUNCATE TABLE {t} RESTART IDENTITY")
        except Exception:
            db.execute(f"DELETE FROM {t}")
            try:
                db.execute("DELETE FROM sqlite_sequence WHERE name = ?", (t,))
            except Exception:
                pass
    after = {t: db.query_one(f"SELECT COUNT(*) AS n FROM {t}")["n"] for t in TABLES}
    print(f"[{label}] " + ", ".join(f"{t}: {before[t]} -> {after[t]}" for t in TABLES))


# 1) 当前配置指向的数据库（设置了 DATABASE_URL 即中心库）
clear_current("中心库" if db.use_remote_db() else "本机 SQLite")

# 2) 若当前走中心库，顺带清空本机 SQLite 遗留数据，避免切换配置后脏数据回来
if db.use_remote_db():
    saved_url = db.get_database_url()
    import os
    os.environ.pop("DATABASE_URL", None)
    db._engine = None
    db._engine_url = None
    try:
        clear_current("本机 SQLite")
    finally:
        os.environ["DATABASE_URL"] = saved_url
        db._engine = None
        db._engine_url = None
PY

if curl -sf http://127.0.0.1:8088/api/stats/today >/dev/null 2>&1; then
  echo "[验证] $(curl -sf http://127.0.0.1:8088/api/stats/today)"
fi
echo "[OK] 已清空，可以从 0 开始测试。"
