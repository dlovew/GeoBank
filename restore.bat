@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PY=%CD%\.tools\py\python.exe"
if not exist "%PY%" set "PY=python"
if not defined GEOBANK_DATA_DIR set "GEOBANK_DATA_DIR=%CD%\data"
if "%~1"=="" (
  echo 用法：restore.bat 备份文件.zip
  echo 也可以把 zip 直接拖到这个 bat 上。
  pause
  exit /b 1
)
echo 请确认服务已停止（Ctrl+C 或 docker compose down）。
"%PY%" tools\restore.py --archive "%~1" --data-dir "%GEOBANK_DATA_DIR%" --force
pause
