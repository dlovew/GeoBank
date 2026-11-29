@echo off
chcp 65001 >nul
cd /d "%~dp0"

if not defined GEOBANK_PORT set "GEOBANK_PORT=8000"
if not exist "data" mkdir "data"
set "GEOBANK_DATA_DIR=%CD%\data"

set "PY=%CD%\.tools\py\python.exe"
if not exist "%PY%" set "PY=python"

echo ============================================
echo  GeoBank 地理题库
echo  地址: http://127.0.0.1:%GEOBANK_PORT%/
echo  接口文档: http://127.0.0.1:%GEOBANK_PORT%/api/docs
echo  数据目录: %GEOBANK_DATA_DIR%
echo  按 Ctrl+C 停止服务
echo ============================================
echo.

"%PY%" -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port %GEOBANK_PORT%

echo.
echo 服务已停止。
pause
