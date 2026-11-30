@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
title 期货研判终端
set PYTHONUTF8=1

where python >nul 2>&1
if errorlevel 1 (
  echo [ERROR] 未找到 python，请先安装 Python 3.10+ 并勾选 Add to PATH。
  pause
  exit /b 1
)

echo 检查 8010 是否已有服务...
powershell -NoProfile -Command "try { $r=Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:8010/api/health' -TimeoutSec 2; if($r.StatusCode -eq 200){exit 0} } catch {}; exit 1" >nul 2>&1
if not errorlevel 1 (
  echo 服务已经在运行，直接打开浏览器。
  start "" "http://127.0.0.1:8010"
  powershell -NoProfile -Command "Start-Sleep -Milliseconds 800" >nul 2>&1
  exit /b 0
)

echo 启动服务，首次加载约 5-10 秒...
start "" /b powershell -NoProfile -WindowStyle Hidden -Command "$ok=$false; for($i=0; $i -lt 40; $i++){ try { $r=Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:8010/api/health' -TimeoutSec 2; if($r.StatusCode -eq 200){ Start-Process 'http://127.0.0.1:8010'; $ok=$true; break } } catch {}; Start-Sleep -Milliseconds 500 }"
python -u run.py
if errorlevel 1 (
  echo.
  echo [ERROR] 服务启动失败。常见原因：
  echo   1. 8010 端口被其他程序占用
  echo   2. 依赖未安装：pip install -r requirements.txt
  echo 请查看上面的错误信息。
)
pause
