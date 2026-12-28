#!/usr/bin/env bash
# build/build_macos.sh - 在 macOS 上一键打包 DouyinCommentDM.app
#
# 前置条件：
#   python3 >= 3.10，且已安装依赖：
#     python3 -m pip install -r backend/requirements.txt -r backend/requirements-dev.txt
#   若 frontend/dist/index.html 不存在，还需 node/npm 构建前端。
#
# 用法：
#   bash build/build_macos.sh
#
# 产物：dist/DouyinCommentDM.app

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
BACKEND_DIR="$ROOT_DIR/backend"
FRONTEND_DIR="$ROOT_DIR/frontend"
DIST_DIR="$ROOT_DIR/dist"
WORK_DIR="$ROOT_DIR/build/temp_macos"

echo "[1/5] 检查环境 ($(uname -m)) ..."
command -v python3 >/dev/null 2>&1 || { echo "[ERROR] 找不到 python3"; exit 1; }
python3 -c "import sys; assert sys.version_info >= (3, 10)" || {
  echo "[ERROR] 需要 Python 3.10 或更高版本"; exit 1;
}
if ! python3 -c "import PyInstaller, webview" >/dev/null 2>&1; then
  echo "[ERROR] 缺少打包依赖，请先执行："
  echo "  python3 -m pip install -r '$BACKEND_DIR/requirements.txt' -r '$BACKEND_DIR/requirements-dev.txt'"
  exit 1
fi
command -v sips >/dev/null 2>&1 && command -v iconutil >/dev/null 2>&1 || {
  echo "[ERROR] 需要 macOS 自带的 sips / iconutil 生成 .icns 图标"; exit 1;
}

echo "[2/5] 构建前端 ..."
if [ -f "$FRONTEND_DIR/dist/index.html" ]; then
  echo "  frontend/dist 已存在，跳过（如需重建请先删除该目录）"
else
  command -v npm >/dev/null 2>&1 || { echo "[ERROR] 找不到 npm"; exit 1; }
  (cd "$FRONTEND_DIR" && npm install && npm run build)
fi

echo "[3/5] 生成 macOS 图标 ..."
ICONSET="$SCRIPT_DIR/icon.iconset"
rm -rf "$ICONSET"
mkdir -p "$ICONSET"
for s in 16 32 128 256 512; do
  d=$((s * 2))
  sips -z "$s" "$s" "$SCRIPT_DIR/icon.png" --out "$ICONSET/icon_${s}x${s}.png" >/dev/null
  sips -z "$d" "$d" "$SCRIPT_DIR/icon.png" --out "$ICONSET/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$SCRIPT_DIR/icon.icns"
rm -rf "$ICONSET"

echo "[4/5] PyInstaller 打包（可能需要几分钟）..."
cd "$ROOT_DIR"
python3 -m PyInstaller "$SCRIPT_DIR/douyin_comment_dm_macos.spec" \
  --distpath "$DIST_DIR" \
  --workpath "$WORK_DIR" \
  --clean --noconfirm

# 本地构建通常没有隔离属性；若从压缩包解压则移除，避免“无法打开”提示
xattr -dr com.apple.quarantine "$DIST_DIR/DouyinCommentDM.app" 2>/dev/null || true

echo "[5/5] 完成"
echo "  App 位置: $DIST_DIR/DouyinCommentDM.app"
echo
echo "首次启动：在 Finder 中双击 DouyinCommentDM.app；如被系统拦截，右键 -> 打开。"
echo "请在 系统设置 -> 隐私与安全性 中，为 DouyinCommentDM 授予："
echo "  · 屏幕录制（截图识别卡片/按钮）"
echo "  · 辅助功能（鼠标点击与键盘输入）"
echo "  · 输入监控（部分 macOS 版本需要）"
echo "授权后需完全退出并重新打开 DouyinCommentDM.app 才会生效。"
