@echo off
:: build/build_all.bat - 一键全量构建（前端 + 后端 + 安装包）

echo [1/4] 构建前端...
cd /d "%~dp0\..\frontend"
call npm install
call npm run build
if errorlevel 1 (
    echo [ERROR] 前端构建失败
    exit /b 1
)

echo [2/4] 打包后端...
cd /d "%~dp0\..\backend"
call E:\Miniconda3\Scripts\conda.bat activate E:\envs\douyin_comment_dm
pyinstaller ..\build\douyin_comment_dm.spec --distpath ..\dist --workpath ..\build\temp --clean --noconfirm
if errorlevel 1 (
    echo [ERROR] 后端打包失败
    exit /b 1
)

echo [3/4] 生成安装包...
cd /d "%~dp0\installer"
set "ISCC=C:\Users\q8775\AppData\Local\Programs\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" set "ISCC=C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" set "ISCC=C:\Program Files\Inno Setup 6\ISCC.exe"
if exist "%ISCC%" (
    "%ISCC%" douyin_comment_dm.iss
    if errorlevel 1 (
        echo [ERROR] 安装包生成失败
        exit /b 1
    )
    echo 安装包: %~dp0installer\DouyinCommentDM_Setup_3.3.9.exe
) else (
    echo [WARN] 未找到 Inno Setup，跳过安装包生成
    echo 可访问 https://jrsoftware.org/isdl.php 安装 Inno Setup 6
)

echo [4/4] 构建完成！
echo.
echo 产物位置:
echo   可执行文件: %~dp0..\dist\DouyinCommentDM\DouyinCommentDM.exe
echo   安装包:     %~dp0installer\DouyinCommentDM_Setup_3.3.9.exe
echo.
pause
