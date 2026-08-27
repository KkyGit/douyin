@echo off
:: build/build_exe.bat - 打包后端为 EXE
cd /d "%~dp0\..\backend"
call E:\Miniconda3\Scripts\conda.bat activate E:\envs\boss_auto
if errorlevel 1 (
    echo [ERROR] 激活 conda 环境失败
    exit /b 1
)
pyinstaller ..\build\boss_auto.spec --distpath ..\dist --workpath ..\build\temp --clean
if errorlevel 1 (
    echo [ERROR] 后端打包失败
    exit /b 1
)
echo [OK] 后端打包完成
