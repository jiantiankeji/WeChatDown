@echo off
chcp 65001 >nul
cd /d "%~dp0.."

if not exist "backend\.venv\Scripts\python.exe" (
    echo [错误] 未找到 backend\.venv，请先创建虚拟环境并安装依赖
    pause
    exit /b 1
)

backend\.venv\Scripts\python.exe scripts\build.py %*
set EXITCODE=%ERRORLEVEL%
if not "%EXITCODE%"=="0" (
    echo.
    echo [失败] 打包未完成，错误码 %EXITCODE%
    pause
    exit /b %EXITCODE%
)

echo.
echo [完成] 输出目录：dist-release
pause
