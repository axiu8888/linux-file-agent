@echo off
title Linux 文件助手 - 一键打包
cd /d "%~dp0"
set "PY=.venv\Scripts\python.exe"

echo.
echo ============================================
echo   Linux 文件助手 - 一键打包
echo ============================================
echo.

echo [1/4] 检查虚拟环境...
if not exist "%PY%" (
    echo   未找到 .venv，正在创建虚拟环境...
    python -m venv .venv
    if errorlevel 1 (
        echo.
        echo [错误] 创建虚拟环境失败，请确认已安装 Python 并加入 PATH。
        goto :fail
    )
) else (
    echo   已存在 .venv，跳过创建。
)

echo [2/4] 安装依赖 paramiko...
"%PY%" -m pip install -r requirements.txt
if errorlevel 1 (
    echo.
    echo [错误] 依赖安装失败，请检查网络连接。
    goto :fail
)

echo [3/4] 安装打包工具 pyinstaller...
"%PY%" -m pip install pyinstaller
if errorlevel 1 (
    echo.
    echo [错误] pyinstaller 安装失败，请检查网络。
    goto :fail
)

echo [4/4] 开始打包（约 1-2 分钟，请耐心等待）...
"%PY%" -m PyInstaller --noconfirm --clean build.spec
if errorlevel 1 (
    echo.
    echo [错误] 打包失败，请把上方日志发给助手排查。
    goto :fail
)

echo.
if not exist "dist\Linux文件助手.exe" (
    echo [错误] 打包失败，没有生成 exe。
    goto :fail
)

echo   正在复制成品到当前目录...
copy /Y "dist\Linux文件助手.exe" "Linux文件助手.exe" >nul
if errorlevel 1 (
    echo.
    echo [错误] 复制失败，请确认根目录下的 Linux文件助手.exe 没有被占用（正在运行）。
    goto :fail
)

echo.
echo [成功] 打包完成！
echo   dist 里：dist\Linux文件助手.exe
echo   当前目录：Linux文件助手.exe
echo.
pause
exit /b 0

:fail
echo.
echo 打包未完成，请把上面的日志截图发给助手。
echo.
pause
exit /b 1
