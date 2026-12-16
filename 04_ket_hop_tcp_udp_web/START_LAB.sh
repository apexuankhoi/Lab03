#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"
PY=${PYTHON:-python3}
if ! command -v "$PY" >/dev/null 2>&1; then
  echo "[LOI] Khong tim thay python3."
  exit 1
fi
"$PY" -c "import sounddevice" >/dev/null 2>&1 || "$PY" -m pip install --user -r requirements.txt
echo "SAN SANG. Dang mo giao dien web..."
exec "$PY" -X utf8 app.py
