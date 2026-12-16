"""Bài 2 - Client gửi một tệp qua TCP (Web UI Dropzone hiện đại + --cli)."""

from __future__ import annotations

import html
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from ui_app import (
    COMMON_CLIENT_JS,
    DESIGN_SYSTEM_CSS,
    WebUIController,
    pick_local_file_dialog,
    run_desktop_web_app,
)

PORT = 5001
ENCODING = "utf-8"
BUFFER_SIZE = 64 * 1024
MAX_LINE_BYTES = 4096
CONNECT_TIMEOUT = 10.0
TRANSFER_TIMEOUT = 30.0

CONNECT_ERROR_REASONS: dict[int, tuple[str, str]] = {
    10061: ("WSAECONNREFUSED", "Server chưa chạy, sai cổng (port), hoặc bị firewall từ chối."),
    111: ("ECONNREFUSED", "Server chưa chạy, sai cổng (port), hoặc bị firewall từ chối."),
    10060: ("WSAETIMEDOUT", "Hết thời gian chờ kết nối: sai IP, máy đích không phản hồi, hoặc firewall chặn."),
    110: ("ETIMEDOUT", "Hết thời gian chờ kết nối: sai IP, máy đích không phản hồi, hoặc firewall chặn."),
    10049: ("WSAEADDRNOTAVAIL", "Địa chỉ đích không hợp lệ để kết nối (không kết nối tới 0.0.0.0; hãy dùng 127.0.0.1)."),
    99: ("EADDRNOTAVAIL", "Địa chỉ đích không hợp lệ để kết nối."),
    10051: ("WSAENETUNREACH", "Không thể truy cập mạng tới địa chỉ đích (Network unreachable)."),
    101: ("ENETUNREACH", "Không thể truy cập mạng tới địa chỉ đích (Network unreachable)."),
    10065: ("WSAEHOSTUNREACH", "Không tìm thấy đường đi tới máy chủ đích (Host unreachable)."),
    113: ("EHOSTUNREACH", "Không tìm thấy đường đi tới máy chủ đích (Host unreachable)."),
    10013: ("WSAEACCES", "Kết nối bị từ chối bởi quyền truy cập hoặc firewall cục bộ."),
    13: ("EACCES", "Kết nối bị từ chối bởi quyền truy cập hoặc firewall cục bộ."),
    10054: ("WSAECONNRESET", "Kết nối bị phía đích đóng đột ngột (Connection reset)."),
    104: ("ECONNRESET", "Kết nối bị phía đích đóng đột ngột (Connection reset)."),
    10053: ("WSAECONNABORTED", "Kết nối bị hủy giữa chừng trên máy cục bộ."),
    11001: ("WSAHOST_NOT_FOUND", "Không phân giải được tên máy chủ hoặc sai định dạng IP."),
    11002: ("WSATRY_AGAIN", "Lỗi tạm thời khi phân giải tên miền (DNS)."),
    11004: ("WSANO_DATA", "Tên máy chủ hợp lệ nhưng không có bản ghi địa chỉ IP."),
}


class ConnectError(Exception):
    """Lỗi xảy ra khi thiết lập kết nối TCP tới server."""


class LocalFileError(Exception):
    """Lỗi đọc hoặc kiểm tra tệp cục bộ."""


def get_error_code(exc: BaseException) -> int | None:
    code = getattr(exc, "winerror", None)
    return code if code is not None else getattr(exc, "errno", None)


def format_connect_error(exc: BaseException, host: str, port: int) -> str:
    code = get_error_code(exc)

    if isinstance(exc, TimeoutError) and code is None:
        code_label = "TIMEOUT"
        detail = f"Hết thời gian chờ ({CONNECT_TIMEOUT:.0f}s): sai IP, máy đích không phản hồi, hoặc firewall chặn."
    elif code in CONNECT_ERROR_REASONS:
        tag, detail = CONNECT_ERROR_REASONS[code]
        code_label = f"{code} / {tag}"
    elif isinstance(exc, socket.gaierror):
        code_label = f"{code} / GAIERROR" if code is not None else "GAIERROR"
        detail = "Địa chỉ IP hoặc tên máy chủ không hợp lệ / không phân giải được."
    elif isinstance(exc, ConnectionRefusedError):
        code_label = f"{code} / ECONNREFUSED" if code is not None else "ECONNREFUSED"
        detail = "Server chưa chạy, sai cổng (port), hoặc bị firewall từ chối."
    else:
        code_label = str(code) if code is not None else type(exc).__name__
        detail = str(exc)

    return (
        f"Không kết nối được tới {host}:{port} [Mã lỗi: {code_label}] -> {detail}\n"
        f"Chi tiết hệ thống: {exc}"
    )


def connect_to_server(sock: socket.socket, host: str, port: int) -> None:
    if not (1 <= port <= 65535):
        raise ConnectError(f"Cổng không hợp lệ ({port}). Port phải nằm trong khoảng 1-65535.")

    sock.settimeout(CONNECT_TIMEOUT)
    try:
        sock.connect((host, port))
    except (OSError, OverflowError) as exc:
        raise ConnectError(format_connect_error(exc, host, port)) from exc
    sock.settimeout(TRANSFER_TIMEOUT)


def normalize_path_input(raw_text: str) -> str:
    text = raw_text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ('"', "'"):
        text = text[1:-1].strip()
    return text


def send_line(sock: socket.socket, text: str) -> None:
    sock.sendall((text + "\n").encode(ENCODING))


def recv_line(sock: socket.socket, max_bytes: int = MAX_LINE_BYTES) -> str | None:
    data = bytearray()
    while len(data) < max_bytes:
        chunk = sock.recv(1)
        if not chunk:
            if not data:
                return None
            break
        if chunk == b"\n":
            break
        data.extend(chunk)
    else:
        raise ValueError(f"Phản hồi vượt quá giới hạn {max_bytes} byte.")

    try:
        return data.decode(ENCODING).rstrip("\r")
    except UnicodeDecodeError as exc:
        raise ValueError("Phản hồi từ server không phải UTF-8 hợp lệ.") from exc


def try_recv_early_error(sock: socket.socket) -> str | None:
    try:
        sock.settimeout(1.0)
        return recv_line(sock)
    except (OSError, ValueError):
        return None


def build_html(default_port: int, default_sample: str) -> str:
    return f"""<!doctype html>
<html lang="vi">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>Truyền Tệp TCP · Client</title>
  <style>
    {DESIGN_SYSTEM_CSS}
    .page-body {{
      flex: 1; overflow-y: auto; padding: 16px 20px 20px;
      display: flex; flex-direction: column; gap: 14px;
    }}
    .conn-grid {{
      padding: 14px 16px;
      display: grid; grid-template-columns: 1fr 120px; gap: 12px;
    }}
    .dropzone {{
      border: 2px dashed rgba(255, 255, 255, 0.12);
      border-radius: var(--radius-lg);
      background: rgba(18, 18, 21, 0.72);
      padding: 26px 20px;
      text-align: center;
      cursor: pointer;
      transition: all 200ms cubic-bezier(0.4, 0, 0.2, 1);
      display: flex; flex-direction: column; align-items: center; gap: 10px;
    }}
    .dropzone:hover {{
      border-color: rgba(129, 140, 248, 0.45);
      background: rgba(99, 102, 241, 0.05);
    }}
    .dropzone.dragging {{
      border-style: solid;
      border-color: var(--primary);
      background: rgba(99, 102, 241, 0.12);
      box-shadow: 0 0 28px rgba(99, 102, 241, 0.22);
      transform: scale(1.01);
    }}
    .cloud-circle {{
      width: 48px; height: 48px; border-radius: 50%;
      background: var(--primary-bg); color: var(--primary-soft);
      display: grid; place-items: center;
      border: 1px solid rgba(99, 102, 241, 0.28);
    }}
    .path-row {{
      display: flex; gap: 10px; align-items: center; margin-top: 8px;
    }}
    .file-card {{
      padding: 14px 16px;
      display: flex; align-items: center; justify-content: space-between; gap: 14px;
    }}
    .file-left {{ display: flex; align-items: center; gap: 12px; min-width: 0; flex: 1; }}
    .ext-badge {{
      width: 42px; height: 42px; border-radius: 10px; flex-shrink: 0;
      display: grid; place-items: center;
      background: var(--surface-2); border: 1px solid var(--border-strong);
      color: #a5b4fc; font-family: var(--font-mono); font-size: 11px; font-weight: 700;
    }}
    .file-name {{ font-size: 14px; font-weight: 600; color: var(--fg); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
    .file-meta {{ font-size: 12px; color: var(--muted); font-family: var(--font-mono); }}
    .prog-card {{ padding: 14px 16px; display: flex; flex-direction: column; gap: 10px; }}
    .prog-head {{ display: flex; justify-content: space-between; align-items: center; font-size: 12.5px; }}
    .prog-track {{
      width: 100%; height: 10px; border-radius: 999px;
      background: var(--bg); border: 1px solid var(--border); overflow: hidden;
    }}
    .prog-fill {{
      height: 100%; width: 0%; border-radius: 999px;
      background: linear-gradient(90deg, #6366f1, #10b981);
      background-size: 200% 100%;
      transition: width 160ms ease;
    }}
    .prog-fill.active {{ animation: shimmer 1.6s linear infinite; }}
    @keyframes shimmer {{
      0% {{ background-position: 100% 0; }}
      100% {{ background-position: -100% 0; }}
    }}
    .ok-card {{
      display: flex; align-items: flex-start; gap: 12px; padding: 12px 14px;
      background: var(--emerald-bg); border: 1px solid rgba(16, 185, 129, 0.35);
      border-left: 4px solid var(--emerald); border-radius: var(--radius-md);
      animation: msgIn 180ms ease;
    }}
    .ok-title {{ font-size: 13px; font-weight: 600; color: #a7f3d0; }}
    .ok-detail {{ font-size: 12px; color: #6ee7b7; font-family: var(--font-mono); margin-top: 2px; }}
    .log-card {{
      padding: 12px 14px; flex: 1; min-height: 120px; overflow-y: auto;
      background: var(--bg); border: 1px solid var(--border); border-radius: var(--radius-md);
      font-family: var(--font-mono); font-size: 12px; display: flex; flex-direction: column; gap: 4px;
    }}
    .log-line {{ color: var(--muted); }}
    .log-line.ok {{ color: #34d399; }}
    .log-line.err {{ color: #fda4af; }}
    .log-line.info {{ color: #93c5fd; }}
    .log-line.warn {{ color: #fbbf24; }}
  </style>
</head>
<body>
  <div class="app-shell">
    <header class="topbar">
      <div class="brand">
        <div class="brand-icon">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/></svg>
        </div>
        <div class="brand-text">
          <div class="brand-title">Truyền Tệp Qua TCP · Client</div>
          <div class="brand-sub">&lt;tên_tệp&gt;|&lt;số_byte&gt;\\n  →  dữ liệu nhị phân  →  xác nhận</div>
        </div>
      </div>
      <div class="topbar-right">
        <div id="statusPill" class="pill ok"><span class="dot"></span><span id="statusText">Sẵn sàng</span></div>
      </div>
    </header>

    <div class="page-body">
      <section class="card conn-grid">
        <div class="field-group">
          <label class="field-label" for="ipInput">Địa chỉ IPv4 Server</label>
          <input id="ipInput" class="input mono" value="127.0.0.1" />
        </div>
        <div class="field-group">
          <label class="field-label" for="portInput">Cổng</label>
          <input id="portInput" class="input mono" value="{default_port}" />
        </div>
      </section>

      <div id="dropzone" class="dropzone" onclick="browseFile()">
        <div class="cloud-circle">
          <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 14.899A7 7 0 1 1 15.71 8h1.79a4.5 4.5 0 0 1 2.5 8.242"/><path d="M12 12v9"/><path d="m16 16-4-4-4 4"/></svg>
        </div>
        <div>
          <div style="font-size:14px;font-weight:600;color:var(--fg);">Kéo &amp; thả tệp vào đây, hoặc <span style="color:var(--primary-soft);text-decoration:underline;text-underline-offset:4px;">chọn tệp từ máy</span></div>
          <div style="font-size:12px;color:var(--muted);margin-top:3px;">Hỗ trợ mọi định dạng (ASCII, UTF-8 có dấu, ảnh, nén...)</div>
        </div>
      </div>

      <div class="path-row">
        <input id="pathInput" class="input mono" placeholder="Hoặc dán đường dẫn tệp tại đây..." value="{html.escape(default_sample, quote=True)}" />
        <button id="browseBtn" class="btn btn-ghost" onclick="browseFile()">Duyệt...</button>
      </div>

      <section class="card file-card">
        <div class="file-left">
          <div id="extBadge" class="ext-badge">FILE</div>
          <div style="min-width:0;">
            <div id="fileName" class="file-name">Chưa chọn tệp</div>
            <div id="fileMeta" class="file-meta">0 byte</div>
          </div>
        </div>
        <button id="sendBtn" class="btn btn-primary" onclick="startSend()">
          <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><line x1="22" y1="2" x2="11" y2="13"/><polygon points="22 2 15 22 11 13 2 9 22 2"/></svg>
          <span>Gửi tệp qua TCP</span>
        </button>
      </section>

      <section class="card prog-card">
        <div class="prog-head">
          <span style="font-weight:600;color:var(--fg-soft);">Tiến độ truyền</span>
          <span id="progMeta" class="mono" style="font-family:var(--font-mono);color:#93c5fd;">0 / 0 byte (0%)</span>
        </div>
        <div class="prog-track"><div id="progFill" class="prog-fill"></div></div>
      </section>

      <div id="bannerSlot"></div>
      <div id="logBox" class="log-card"></div>
    </div>
    <div id="toast" class="toast"></div>
  </div>

  <script>
    {COMMON_CLIENT_JS}
    let lastSeq = 0;
    let currentState = {{}};
    const pathInput = document.getElementById("pathInput");
    const dropzone = document.getElementById("dropzone");

    function formatBytes(n) {{
      if (n < 1024) return `${{n}} byte`;
      if (n < 1024 * 1024) return `${{(n/1024).toFixed(1)}} KB (${{n.toLocaleString()}} byte)`;
      return `${{(n/(1024*1024)).toFixed(2)}} MB (${{n.toLocaleString()}} byte)`;
    }}

    let previewTimer = null;
    pathInput.addEventListener("input", () => {{
      clearTimeout(previewTimer);
      previewTimer = setTimeout(() => postAction({{ action: "inspect_path", path: pathInput.value }}), 150);
    }});

    dropzone.addEventListener("dragover", (e) => {{
      e.preventDefault();
      if (!currentState.sending) dropzone.classList.add("dragging");
    }});
    dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragging"));
    dropzone.addEventListener("drop", async (e) => {{
      e.preventDefault();
      dropzone.classList.remove("dragging");
      if (currentState.sending) return;
      const files = e.dataTransfer && e.dataTransfer.files;
      if (!files || !files.length) return;
      const file = files[0];
      showToast(`Đang nạp ${{file.name}}...`);
      const res = await fetch("/api/upload-drop", {{
        method: "POST",
        headers: {{ "X-File-Name": encodeURIComponent(file.name) }},
        body: file,
      }});
      const data = await res.json();
      if (data.ok && data.path) {{
        pathInput.value = data.path;
        showToast(`Đã chọn ${{file.name}}`);
      }} else {{
        showToast(data.error || "Không đọc được tệp kéo thả.");
      }}
    }});

    async function browseFile() {{
      if (currentState.sending) return;
      const res = await postAction({{ action: "pick_file" }});
      if (res.ok && res.path) {{
        pathInput.value = res.path;
      }}
    }}

    async function startSend() {{
      if (currentState.sending) return;
      const host = document.getElementById("ipInput").value.trim() || "127.0.0.1";
      const port = document.getElementById("portInput").value.trim();
      await postAction({{ action: "send_file", host, port, path: pathInput.value }});
    }}

    function appendLog(text, level, time) {{
      const box = document.getElementById("logBox");
      const div = document.createElement("div");
      div.className = `log-line ${{level || ""}}`;
      div.textContent = `[${{time}}] ${{text}}`;
      box.appendChild(div);
      box.scrollTop = box.scrollHeight;
    }}

    function applyState(st) {{
      currentState = st;
      const pill = document.getElementById("statusPill");
      pill.className = "pill " + (st.pill_kind || "ok");
      pill.querySelector(".dot").className = "dot" + (st.sending ? " pulse" : "");
      document.getElementById("statusText").textContent = st.status || "Sẵn sàng";

      document.getElementById("ipInput").disabled = !!st.sending;
      document.getElementById("portInput").disabled = !!st.sending;
      pathInput.disabled = !!st.sending;
      document.getElementById("browseBtn").disabled = !!st.sending;
      document.getElementById("sendBtn").disabled = !!st.sending;

      if (st.file_name) {{
        const ext = (st.file_name.includes(".") ? st.file_name.split(".").pop() : "FILE").slice(0, 4).toUpperCase();
        document.getElementById("extBadge").textContent = ext || "FILE";
        document.getElementById("fileName").textContent = st.file_name;
        document.getElementById("fileMeta").textContent = st.file_valid ? formatBytes(st.file_size || 0) : (st.file_note || "Không hợp lệ");
      }} else {{
        document.getElementById("extBadge").textContent = "FILE";
        document.getElementById("fileName").textContent = "Chưa chọn tệp";
        document.getElementById("fileMeta").textContent = st.file_note || "Hãy chọn hoặc kéo thả tệp";
      }}

      const pct = st.pct || 0;
      const fill = document.getElementById("progFill");
      fill.style.width = `${{pct}}%`;
      fill.className = "prog-fill" + (st.sending ? " active" : "");
      const speedTxt = st.speed_kb ? ` · ${{Math.round(st.speed_kb).toLocaleString()}} KB/s` : "";
      document.getElementById("progMeta").textContent = `${{(st.sent || 0).toLocaleString()}} / ${{(st.total || 0).toLocaleString()}} byte (${{Math.round(pct)}}%)${{speedTxt}}`;

      const slot = document.getElementById("bannerSlot");
      if (st.banner_kind === "ok") {{
        slot.innerHTML = `
          <div class="ok-card">
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#10b981" stroke-width="2.2" style="flex-shrink:0;margin-top:2px;"><path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><polyline points="22 4 12 14.01 9 11.01"/></svg>
            <div><div class="ok-title">${{escHtml(st.banner_title || "")}}</div><div class="ok-detail">${{escHtml(st.banner_detail || "")}}</div></div>
          </div>`;
      }} else if (st.banner_kind === "err") {{
        slot.innerHTML = `
          <div class="error-card" style="margin:0;">
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#f43f5e" stroke-width="2" style="flex-shrink:0;margin-top:2px;"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>
            <div><div class="error-title">${{escHtml(st.banner_title || "")}}</div><div class="error-detail">${{escHtml(st.banner_detail || "")}}</div></div>
          </div>`;
      }} else {{
        slot.innerHTML = "";
      }}
    }}

    async function pollLoop() {{
      while (true) {{
        try {{
          const res = await fetch(`/api/events?since=${{lastSeq}}`);
          const data = await res.json();
          lastSeq = data.seq;
          applyState(data.state);
          for (const ev of data.events) {{
            if (ev.kind === "log") appendLog(ev.text, ev.level, ev.time);
          }}
        }} catch (e) {{
          await new Promise(r => setTimeout(r, 600));
        }}
      }}
    }}

    postAction({{ action: "inspect_path", path: pathInput.value }});
    pollLoop();
  </script>
</body>
</html>"""


class FileTransferClientApp:
    def __init__(self) -> None:
        self.sending = False
        self.lock = threading.Lock()
        self.drop_dir: str | None = None
        sample = Path(__file__).resolve().parent / "sample.txt"
        sample_str = str(sample) if sample.is_file() else ""
        self.ui = WebUIController(
            build_html(PORT, sample_str),
            on_action=self.handle_action,
            on_drop_file=self.handle_drop_file,
            on_shutdown=self.cleanup,
        )
        self.ui.set_state(sending=False, status="Sẵn sàng", pill_kind="ok", pct=0, sent=0, total=0)
        if sample_str:
            self._inspect_path(sample_str)
        self.ui.emit("log", text="Chọn hoặc kéo thả tệp rồi bấm 'Gửi tệp qua TCP'.", level="info")

    def cleanup(self) -> None:
        if self.drop_dir:
            shutil.rmtree(self.drop_dir, ignore_errors=True)
            self.drop_dir = None

    def _inspect_path(self, raw_path: str) -> None:
        cleaned = normalize_path_input(raw_path)
        if not cleaned:
            self.ui.set_state(file_name="", file_size=0, file_valid=False, file_note="Chưa nhập đường dẫn tệp.")
            return
        p = Path(cleaned).expanduser()
        if not p.is_file():
            self.ui.set_state(
                file_name=p.name or cleaned,
                file_size=0,
                file_valid=False,
                file_note="Không tìm thấy tệp hợp lệ tại đường dẫn này.",
            )
            return
        try:
            size = p.stat().st_size
            self.ui.set_state(file_name=p.name, file_size=size, file_valid=True, file_note="")
        except OSError as exc:
            self.ui.set_state(file_name=p.name, file_size=0, file_valid=False, file_note=str(exc))

    def handle_drop_file(self, filename: str, data: bytes) -> dict[str, Any]:
        safe_name = Path(filename.replace("\\", "/")).name or "dropped_file"
        if self.drop_dir is None:
            self.drop_dir = tempfile.mkdtemp(prefix="socket_lab_drop_")
        dest = Path(self.drop_dir) / safe_name
        dest.write_bytes(data)
        self._inspect_path(str(dest))
        self.ui.emit("log", text=f"Đã nạp tệp kéo thả: {safe_name} ({len(data):,} byte)", level="info")
        return {"ok": True, "path": str(dest)}

    def handle_action(self, payload: dict[str, Any]) -> dict[str, Any]:
        action = payload.get("action")
        if action == "inspect_path":
            self._inspect_path(str(payload.get("path") or ""))
            return {"ok": True}

        if action == "pick_file":
            try:
                chosen = pick_local_file_dialog(str(Path(__file__).resolve().parent))
            except Exception as exc:
                return {"ok": False, "error": str(exc)}
            if chosen:
                self._inspect_path(chosen)
            return {"ok": True, "path": chosen}

        if action == "send_file":
            with self.lock:
                if self.sending:
                    return {"ok": False, "error": "Đang gửi tệp khác."}

            host = str(payload.get("host") or "127.0.0.1").strip() or "127.0.0.1"
            try:
                port = int(str(payload.get("port", "")).strip())
            except ValueError:
                err = f"Port '{payload.get('port')}' không hợp lệ. Hãy nhập số nguyên 1-65535."
                self.ui.set_state(
                    status="Port không hợp lệ",
                    pill_kind="err",
                    banner_kind="err",
                    banner_title="Port không hợp lệ",
                    banner_detail=err,
                )
                return {"ok": False, "error": err}

            file_text = normalize_path_input(str(payload.get("path") or ""))
            if not file_text:
                self.ui.set_state(
                    banner_kind="err",
                    banner_title="Thiếu đường dẫn tệp",
                    banner_detail="Bạn chưa chọn hoặc nhập đường dẫn tệp cần gửi.",
                )
                return {"ok": False}

            file_path = Path(file_text).expanduser()
            if not file_path.is_file():
                self.ui.set_state(
                    banner_kind="err",
                    banner_title="Không tìm thấy tệp",
                    banner_detail=f"Đường dẫn không tồn tại hoặc không phải tệp: {file_path}",
                )
                return {"ok": False}
            if "\n" in file_path.name or "\r" in file_path.name:
                self.ui.set_state(
                    banner_kind="err",
                    banner_title="Tên tệp không hợp lệ",
                    banner_detail="Tên tệp chứa ký tự xuống dòng.",
                )
                return {"ok": False}

            with self.lock:
                self.sending = True
            self.ui.set_state(
                sending=True,
                status=f"Đang kết nối {host}:{port}...",
                pill_kind="warn",
                pct=0,
                sent=0,
                total=0,
                speed_kb=0,
                banner_kind="",
            )
            self.ui.emit("log", text=f"Kết nối tới {host}:{port} để gửi '{file_path.name}' ...", level="info")
            threading.Thread(target=self._send_worker, args=(host, port, file_path), daemon=True).start()
            return {"ok": True}

        return {"ok": False}

    def _send_worker(self, host: str, port: int, file_path: Path) -> None:
        try:
            try:
                file_in = file_path.open("rb")
            except OSError as exc:
                raise LocalFileError(f"Không mở được tệp '{file_path}': {exc}") from exc

            with file_in:
                try:
                    file_size = os.fstat(file_in.fileno()).st_size
                except OSError as exc:
                    raise LocalFileError(f"Không đọc được kích thước tệp '{file_path}': {exc}") from exc

                self.ui.set_state(sent=0, total=file_size, pct=0)
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
                    connect_to_server(client, host, port)
                    self.ui.set_state(status="Đang gửi tệp...", pill_kind="info")
                    self.ui.emit("log", text=f"Đã kết nối {host}:{port}. Header: {file_path.name}|{file_size}", level="info")
                    send_line(client, f"{file_path.name}|{file_size}")

                    sent = 0
                    t0 = time.monotonic()
                    while True:
                        try:
                            chunk = file_in.read(BUFFER_SIZE)
                        except OSError as exc:
                            raise LocalFileError(f"Lỗi khi đọc tệp cục bộ '{file_path}': {exc}") from exc
                        if not chunk:
                            break
                        try:
                            client.sendall(chunk)
                        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError) as exc:
                            early_resp = try_recv_early_error(client)
                            if early_resp:
                                self._fail("Server từ chối tệp", early_resp)
                                return
                            raise exc
                        sent += len(chunk)
                        elapsed = max(0.001, time.monotonic() - t0)
                        pct = 100.0 if file_size == 0 else min(100.0, (sent / file_size) * 100.0)
                        self.ui.set_state(sent=sent, total=file_size, pct=pct, speed_kb=(sent / elapsed) / 1024.0)

                    if sent != file_size:
                        self.ui.emit(
                            "log",
                            text=f"[CẢNH BÁO] Kích thước tệp thay đổi trong lúc gửi (header={file_size}, sent={sent}).",
                            level="warn",
                        )

                    self.ui.emit("log", text=f"Đã gửi {sent:,} byte. Chờ server xác nhận...", level="info")
                    response = recv_line(client)
                    if response is None:
                        self._fail("Không nhận được phản hồi", "Server đã đóng kết nối trước khi gửi xác nhận.")
                    elif response.startswith("ERROR|"):
                        self._fail("Server báo lỗi", response)
                    else:
                        with self.lock:
                            self.sending = False
                        self.ui.set_state(
                            sending=False,
                            status="Gửi thành công",
                            pill_kind="ok",
                            pct=100,
                            banner_kind="ok",
                            banner_title="Truyền tệp thành công",
                            banner_detail=f"[SERVER] {response}  ·  Client đã gửi {sent:,} byte",
                        )
                        self.ui.emit("log", text=f"[SERVER] {response}", level="ok")
        except ConnectError as exc:
            lines = str(exc).splitlines()
            self._fail(lines[0], "\n".join(lines[1:]))
        except LocalFileError as exc:
            self._fail("Lỗi đọc tệp cục bộ", str(exc))
        except ValueError as exc:
            self._fail("Lỗi dữ liệu", str(exc))
        except OSError as exc:
            code = get_error_code(exc)
            prefix = f"[Mã lỗi: {code}] " if code is not None else ""
            self._fail("Lỗi mạng trong quá trình truyền", f"{prefix}{exc}")

    def _fail(self, title: str, detail: str) -> None:
        with self.lock:
            self.sending = False
        self.ui.set_state(
            sending=False,
            status="Thất bại",
            pill_kind="err",
            banner_kind="err",
            banner_title=title,
            banner_detail=detail,
        )
        self.ui.emit("log", text=f"{title} {detail}".strip(), level="err")


def run_cli() -> None:
    server_ip = input("Nhập IPv4 của server [127.0.0.1]: ").strip() or "127.0.0.1"
    file_text = normalize_path_input(input("Nhập đường dẫn tệp cần gửi: "))
    if not file_text:
        print("Bạn chưa nhập đường dẫn tệp.")
        return

    file_path = Path(file_text).expanduser()
    if not file_path.is_file():
        print("Không tìm thấy tệp. Kiểm tra lại đường dẫn.")
        return

    if "\n" in file_path.name or "\r" in file_path.name:
        print("Tên tệp chứa ký tự xuống dòng không hợp lệ.")
        return

    try:
        file_in = file_path.open("rb")
    except OSError as exc:
        raise LocalFileError(f"Không mở được tệp '{file_path}': {exc}") from exc

    with file_in:
        try:
            file_size = os.fstat(file_in.fileno()).st_size
        except OSError as exc:
            raise LocalFileError(f"Không đọc được kích thước tệp '{file_path}': {exc}") from exc

        print(f"[CLIENT] Chuẩn bị gửi: {file_path.name} ({file_size} byte)")

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
            print(f"[CLIENT] Kết nối tới {server_ip}:{PORT} ...")
            connect_to_server(client, server_ip, PORT)

            send_line(client, f"{file_path.name}|{file_size}")

            sent = 0
            while True:
                try:
                    chunk = file_in.read(BUFFER_SIZE)
                except OSError as exc:
                    raise LocalFileError(f"Lỗi khi đọc tệp cục bộ '{file_path}': {exc}") from exc

                if not chunk:
                    break

                try:
                    client.sendall(chunk)
                except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError) as exc:
                    early_resp = try_recv_early_error(client)
                    if early_resp:
                        print(f"[SERVER] {early_resp}")
                        return
                    raise exc

                sent += len(chunk)

            if sent != file_size:
                print(
                    f"[CẢNH BÁO] Kích thước tệp thay đổi trong lúc gửi "
                    f"(header={file_size} byte, đã gửi={sent} byte)."
                )

            print(f"[CLIENT] Đã gửi {sent} byte. Chờ server xác nhận...")
            response = recv_line(client)
            if response is None:
                print("[SERVER] Không có phản hồi (server đã đóng kết nối).")
            elif response.startswith("ERROR|"):
                print(f"[SERVER LỖI] {response.split('|', 1)[1]}")
            else:
                print(f"[SERVER] {response}")


def main() -> None:
    if "--cli" in sys.argv:
        run_cli()
        return

    app = FileTransferClientApp()
    run_desktop_web_app(app.ui, width=900, height=740)


if __name__ == "__main__":
    try:
        main()
    except ConnectError as exc:
        print(exc)
    except LocalFileError as exc:
        print(f"[CLIENT] {exc}")
    except (KeyboardInterrupt, EOFError):
        print("\n[CLIENT] Đã thoát.")
    except ValueError as exc:
        print(f"[CLIENT] Lỗi dữ liệu: {exc}")
    except OSError as exc:
        code = get_error_code(exc)
        prefix = f"[Mã lỗi: {code}] " if code is not None else ""
        print(f"Lỗi mạng {prefix}: {exc}")
