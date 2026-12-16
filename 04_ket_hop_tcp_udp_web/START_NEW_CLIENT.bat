@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"

set "PY="
where py >nul 2>&1
if not errorlevel 1 (
  set "PY=py -3"
) else (
  where python >nul 2>&1
  if not errorlevel 1 set "PY=python"
)

if not defined PY (
  echo [LOI] Khong tim thay Python 3.
  pause
  exit /b 1
)

echo Dang mo them 1 cua so Client doc lap (cong HTTP tu dong 8766+)...
%PY% -X utf8 app.py --new-instance --tab=group
pause
