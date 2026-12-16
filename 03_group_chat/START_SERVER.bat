@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "LAB_PY=py -3"
where py >nul 2>&1
if errorlevel 1 set "LAB_PY=python"
%LAB_PY% -c "import sys; assert sys.version_info >= (3,11), 'Can Python 3.11 tro len'"
if errorlevel 1 (
 echo Bao giang vien neu may chua co Python 3.11. Khong tu cai lai trong gio.
 pause
 exit /b 1
)
%LAB_PY% -X utf8 server.py
pause
