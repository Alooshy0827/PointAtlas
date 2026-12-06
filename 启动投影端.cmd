@echo off
chcp 936 >nul 2>nul
rem ============================================================
rem 编码约定：本文件必须保存为 GBK(ANSI) 编码，且 chcp 必须在任何中文之前。
rem 若用 UTF-8 存 + chcp 65001，cmd.exe 会错位解析后面的行（choice/echo 被劈开、
rem 半行文字被当成命令执行），现象就是双击后窗口一闪、什么都不发生。
rem ============================================================
setlocal EnableExtensions
title PointAtlas 投影端

rem 脚本自身目录当根：换机、挪目录都不用改
set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
set "PY=%ROOT%\.venv\Scripts\python.exe"

cd /d "%ROOT%"

if not exist "%PY%" (
    echo [错误] 找不到虚拟环境 Python：
    echo        %PY%
    echo 请用记事本打开本文件，修改 PY 这一行。
    pause
    exit /b 1
)

if not exist "%ROOT%\run_projector.py" (
    echo [错误] 当前目录找不到 run_projector.py：
    echo        %ROOT%
    pause
    exit /b 1
)

echo [1/2] 检查后端...
powershell -NoProfile -Command "try { $r = Invoke-RestMethod http://127.0.0.1:8000/api/health -TimeoutSec 2; if (-not $r.ok) { exit 1 } } catch { exit 1 }"
if not errorlevel 1 goto backend_ok

echo [提示] 后端 127.0.0.1:8000 没在运行。
echo        先在另一个窗口运行 run_web.py，否则识别和语音不可用。
set "ANS="
set /p "ANS=仍然启动投影端？(Y/N) "
if /i "%ANS%"=="Y" goto backend_ok
echo 已取消。
pause
exit /b 1

:backend_ok
echo [2/2] 启动投影端：扩展屏显示 1、摄像头 1
echo       退出：ESC 或 Q
echo.
"%PY%" -u run_projector.py

set "CODE=%ERRORLEVEL%"
echo.
echo 投影端已退出（代码 %CODE%）。
if not "%CODE%"=="0" echo 若上面有报错，请把窗口内容截图发我。
pause
