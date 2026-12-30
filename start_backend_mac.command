#!/bin/bash
# macOS 双击启动后端 8088（独立终端常驻）
cd "/Users/kky/Desktop/公司项目/auto_click" || exit 1
exec env HOST=0.0.0.0 ./start_server.sh start
