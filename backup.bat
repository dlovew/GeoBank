@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PY=%CD%\.tools\py\python.exe"
if not exist "%PY%" set "PY=python"
if not defined GEOBANK_DATA_DIR set "GEOBANK_DATA_DIR=%CD%\data"
echo 正在备份 %GEOBANK_DATA_DIR% ...
"%PY%" tools\backup.py --data-dir "%GEOBANK_DATA_DIR%" %*
pause
