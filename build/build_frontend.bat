@echo off
:: build/build_frontend.bat - 构建前端
cd /d "%~dp0\..\frontend"
call npm install
if errorlevel 1 (
    echo [ERROR] npm install 失败
    exit /b 1
)
call npm run build
if errorlevel 1 (
    echo [ERROR] 前端构建失败
    exit /b 1
)
echo [OK] 前端构建完成
