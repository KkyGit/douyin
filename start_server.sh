#!/usr/bin/env bash
# 启动/停止/查看 抖音评论私信自动化后端服务（端口 8088）
# 用法：
#   ./start_server.sh start    启动
#   ./start_server.sh stop     停止
#   ./start_server.sh status   查看状态
#
# 密钥与中心库地址不写入本脚本：优先读环境变量；
# 没有则尝试读取同目录的 .env.local（格式：KEY=value，不会提交到 git）；
# API Key 再没有则交互式输入（不回显）。
# DATABASE_URL 指向主电脑 Docker 中心库时，各机共用同一份去重/上限/历史数据。

set -e
cd "$(dirname "$0")/backend"

PORT=8088

read_env_value() {
  local key="$1" val=""
  [ -f "../.env.local" ] || return 0
  # 只读取指定键，避免执行 .env.local 中的其他内容
  val="$(grep -E "^${key}=" ../.env.local | head -1 | cut -d= -f2-)"
  val="${val%\"}"; val="${val#\"}"
  val="${val%\'}"; val="${val#\'}"
  printf '%s' "$val"
}

load_config() {
  if [ -z "${DEEPSEEK_API_KEY:-}" ]; then
    export DEEPSEEK_API_KEY="$(read_env_value DEEPSEEK_API_KEY)"
  fi
  if [ -z "${DATABASE_URL:-}" ]; then
    export DATABASE_URL="$(read_env_value DATABASE_URL)"
  fi
  if [ -z "${DEEPSEEK_API_KEY:-}" ]; then
    read -r -s -p "请输入 DEEPSEEK_API_KEY: " DEEPSEEK_API_KEY
    echo
    export DEEPSEEK_API_KEY
  fi
  if [ -n "${DATABASE_URL:-}" ]; then
    echo "中心数据库: ${DATABASE_URL##*@}"
  else
    echo "数据库: 本机 SQLite"
  fi
}

case "${1:-start}" in
  start)
    if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN -t >/dev/null 2>&1; then
      echo "端口 $PORT 已被占用，当前监听进程："
      lsof -nP -iTCP:"$PORT" -sTCP:LISTEN || true
      echo "如需重启，请先执行: ./start_server.sh stop"
      exit 1
    fi
    load_config
    HOST="${HOST:-127.0.0.1}"  # 需要局域网访问后台时设 HOST=0.0.0.0
    echo "启动后端服务（http://$HOST:$PORT）..."
    exec python -m uvicorn app.main:app --host "$HOST" --port "$PORT"
    ;;
  stop)
    PIDS="$(lsof -nP -iTCP:"$PORT" -sTCP:LISTEN -t 2>/dev/null || true)"
    if [ -z "$PIDS" ]; then
      echo "端口 $PORT 无监听进程"
      exit 0
    fi
    echo "停止监听 $PORT 的进程: $PIDS"
    echo "$PIDS" | xargs kill
    sleep 1
    if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN -t >/dev/null 2>&1; then
      echo "仍有残留，强制结束"
      echo "$PIDS" | xargs kill -9 2>/dev/null || true
    fi
    echo "已停止"
    ;;
  status)
    echo "监听进程："
    lsof -nP -iTCP:"$PORT" -sTCP:LISTEN 2>/dev/null || echo "  无"
    echo "接口状态："
    curl -s "http://127.0.0.1:$PORT/api/task/status" || echo "  服务未响应"
    echo
    ;;
  *)
    echo "用法: $0 {start|stop|status}"
    exit 1
    ;;
esac
