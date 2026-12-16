@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"

set "PY="
echo ====================================================================
echo BO LAB KET HOP BUOI 2 ^& BUOI 3 - TANG GIAO VAN (TCP/UDP) ^& SOCKET
echo ====================================================================

echo [1/4] Tim Python 3...
where py >nul 2>&1
if not errorlevel 1 (
  set "PY=py -3"
) else (
  where python >nul 2>&1
  if not errorlevel 1 set "PY=python"
)

if not defined PY (
  echo.
  echo [LOI] KHONG TIM THAY PYTHON 3.
  echo Hay cai Python 3 tu python.org va tick "Add Python to PATH".
  echo Sau do double-click START_LAB.bat lai.
  echo.
  pause
  exit /b 1
)

%PY% -c "import sys; assert sys.version_info.major==3; print('Python:', sys.version.split()[0]); print('Executable:', sys.executable)"
if errorlevel 1 (
  echo.
  echo [LOI] Lenh Python tim thay khong phai Python 3 hop le.
  pause
  exit /b 1
)

echo.
echo [2/4] Kiem tra pip...
%PY% -m pip --version >nul 2>&1
if errorlevel 1 (
  echo pip chua san sang. Dang thu khoi tao pip...
  %PY% -m ensurepip --upgrade
)
%PY% -m pip --version >nul 2>&1
if errorlevel 1 (
  echo.
  echo [LOI] Khong khoi tao duoc pip cho dung Python dang chay.
  pause
  exit /b 1
)

echo.
echo [3/4] Kiem tra thu vien am thanh sounddevice...
%PY% -c "import sounddevice as sd; print('sounddevice:', getattr(sd,'__version__','OK'))" >nul 2>&1
if errorlevel 1 (
  echo Lan dau su dung hoac thu vien bi thieu. Dang cai tu requirements.txt...
  %PY% -m pip install --user --disable-pip-version-check -r requirements.txt
  if errorlevel 1 (
    echo.
    echo [LOI] CAI THU VIEN KHONG THANH CONG.
    echo Kiem tra ket noi Internet roi chay lai START_LAB.bat.
    pause
    exit /b 1
  )
) else (
  echo Thu vien sounddevice da co san.
)

echo.
echo [4/4] Xac minh sounddevice bang CHINH Python se chay lab...
%PY% -c "import sounddevice as sd; print('sounddevice OK - version', getattr(sd,'__version__','unknown')); print('Audio devices:', len(sd.query_devices()))"
if errorlevel 1 (
  echo.
  echo [LOI] sounddevice van KHONG import/khoi tao duoc sau khi cai.
  echo Vẫn co the chay cac bai Text TCP/UDP, Chat 1:1, File Transfer va Group Chat WebAudio.
)

echo.
echo ====================================================================
echo SAN SANG. Dang mo giao dien Web Lab Ket Hop...
echo LUU Y: Khong dong cua so nay trong khi dang lam lab.
echo ====================================================================
echo.
%PY% -X utf8 app.py

if errorlevel 1 (
  echo.
  echo [LOI] Chuong trinh ket thuc bat thuong.
) else (
  echo.
  echo Chuong trinh da dung.
)
pause
