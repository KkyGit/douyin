#!/bin/bash
# macOS 双击启动前端 5173（独立终端常驻；Homebrew Node 避免旧版 Node 报错）
export PATH="/opt/homebrew/bin:$PATH"
exec npm --prefix "/Users/kky/Desktop/公司项目/auto_click/frontend" run dev -- --host 127.0.0.1
