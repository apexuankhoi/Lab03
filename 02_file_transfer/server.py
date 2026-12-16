"""Bài 2 - Server nhận một tệp qua TCP (Web UI hiện đại + hỗ trợ --cli).

Application protocol rất nhỏ:
1) Client gửi một dòng: <ten_file>|<so_byte>\n
2) Client gửi đúng <so_byte> byte dữ liệu.
3) Server trả một dòng xác nhận OK|... hoặc ERROR|...
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

from ui_app import COMMON_CLIENT_JS, DESIGN_SYSTEM_CSS, WebUIController, get_local_ipv4_list, run_desktop_web_app

HOST = "0.0.0.0"
PORT = 5001
ENCODING = "utf-8"
BUFFER_SIZE = 64 * 1024
CLIENT_TIMEOUT = 30.0
SAVE_DIR = Path(__file__).resolve().parent / "received_files"

INVALID_FILENAME_CHARS = set('<>:"/\\|?*')
WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def send_line(sock: socket.socket, text: str) -> None:
    clean_text = text.replace("\r", " ").replace("\n", " ")
    sock.sendall((clean_text + "\n").encode(ENCODING))


def recv_line(sock: socket.socket, max_bytes: int = 4096) -> str | None:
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
        raise ValueError("Header quá dài.")

    try:
        return data.decode(ENCODING).rstrip("\r")
    except UnicodeDecodeError as exc:
        raise ValueError("Header không phải UTF-8 hợp lệ.") from exc


def recv_exact_to_file(sock: socket.socket, output_path: Path, size: int) -> int:
    remaining = size
    received = 0
    temp_path: Path | None = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=output_path.parent,
            prefix=".part_",
            suffix=".tmp",
            delete=False,
        ) as temp_out:
            temp_path = Path(temp_out.name)
            while remaining > 0:
                chunk = sock.recv(min(BUFFER_SIZE, remaining))
                if not chunk:
                    raise ConnectionError("Client đóng kết nối trước khi gửi đủ dữ liệu.")
                temp_out.write(chunk)
                received += len(chunk)
                remaining -= len(chunk)

        temp_path.replace(output_path)
        temp_path = None
        return received
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def sanitize_filename(filename: str) -> str:
    safe_name = filename.replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not safe_name or safe_name in {".", ".."}:
        raise ValueError("Tên tệp không hợp lệ.")
    if safe_name.endswith((".", " ")):
        raise ValueError("Tên tệp không hợp lệ.")
    if any(ord(ch) < 32 or ch in INVALID_FILENAME_CHARS for ch in safe_name):
        raise ValueError("Tên tệp chứa ký tự không hợp lệ.")
    if Path(safe_name).stem.upper() in WINDOWS_RESERVED_NAMES:
        raise ValueError("Tên tệp trùng tên thiết bị dành riêng của hệ thống.")
    return safe_name


def choose_output_path(filename: str) -> Path:
    safe_name = sanitize_filename(filename)

    output = SAVE_DIR / safe_name
    if not output.exists():
        return output

    stem = output.stem
    suffix = output.suffix
    counter = 1
    while True:
        candidate = SAVE_DIR / f"{stem}_{counter}{suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


def handle_client(
    client_socket: socket.socket,
    client_address: tuple[str, int],
    on_log=None,
) -> tuple[str, int]:
    header = recv_line(client_socket)
    if header is None:
        raise ConnectionError("Không nhận được header.")

    try:
        filename, size_text = header.rsplit("|", 1)
        size = int(size_text)
        if size < 0:
            raise ValueError
    except ValueError as exc:
        raise ValueError("Header phải có dạng <ten_file>|<so_byte>.") from exc

    output_path = choose_output_path(filename)
    msg = f"[SERVER] Nhận '{output_path.name}' ({size} byte) từ {client_address[0]}:{client_address[1]}"
    if on_log is not None:
        on_log(msg, "info")
    else:
        print(msg)

    received = recv_exact_to_file(client_socket, output_path, size)
    done_msg = f"[SERVER] Đã lưu: {output_path.name} ({received} byte)"
    if on_log is not None:
        on_log(done_msg, "ok")
    else:
        print(done_msg)
    send_line(client_socket, f"OK|{output_path.name}|{received}")
    return output_path.name, received


def build_html(save_dir: Path, port: int) -> str:
    return f"""<!doctype html>
<html lang="vi">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>Server Nhận Tệp · TCP</title>
  <style>
    {DESIGN_SYSTEM_CSS}
    .page-body {{
      flex: 1; overflow-y: auto; padding: 16px 20px 20px;
      display: flex; flex-direction: column; gap: 14px;
    }}
    .kpi-grid {{
      display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px;
    }}
    .kpi {{ padding: 14px 16px; }}
    .kpi-label {{ font-size: 11px; text-transform: uppercase; letter-spacing: 0.06em; color: var(--muted); font-weight: 600; }}
    .kpi-val {{ font-size: 20px; font-weight: 700; color: var(--fg); margin-top: 4px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
    .files-card {{ padding: 14px 16px; display: flex; flex-direction: column; gap: 10px; min-height: 220px; }}
    .file-list {{ display: flex; flex-direction: column; gap: 8px; max-height: 260px; overflow-y: auto; }}
    .file-row {{
      display: flex; align-items: center; justify-content: space-between; gap: 12px;
      padding: 10px 12px; border-radius: var(--radius-md);
      background: var(--surface-2); border: 1px solid var(--border);
      animation: msgIn 160ms ease;
    }}
    .file-row-left {{ display: flex; align-items: center; gap: 10px; min-width: 0; }}
    .ext-pill {{
      padding: 4px 8px; border-radius: 8px; font-family: var(--font-mono); font-size: 11px; font-weight: 700;
      background: var(--primary-bg); color: #a5b4fc; border: 1px solid rgba(99,102,241,0.3);
    }}
    .log-card {{
      padding: 12px 14px; min-height: 130px; flex: 1; overflow-y: auto;
      background: var(--bg); border: 1px solid var(--border); border-radius: var(--radius-md);
      font-family: var(--font-mono); font-size: 12px; display: flex; flex-direction: column; gap: 4px;
    }}
    .log-line {{ color: var(--muted); }}
    .log-line.ok {{ color: #34d399; }}
    .log-line.err {{ color: #fda4af; }}
    .log-line.info {{ color: #93c5fd; }}
  </style>
</head>
<body>
  <div class="app-shell">
    <header class="topbar">
      <div class="brand">
        <div class="brand-icon emerald">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>
        </div>
        <div class="brand-text">
          <div class="brand-title">Server Nhận Tệp (TCP)</div>
          <div class="brand-sub">Lưu tại: {esc_js_html(str(save_dir))}</div>
        </div>
      </div>
      <div class="topbar-right">
        <button class="btn btn-ghost" onclick="openFolder()" style="padding:6px 12px;font-size:12px;">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/></svg>
          <span>Mở thư mục lưu</span>
        </button>
        <div id="statusPill" class="pill warn"><span class="dot pulse"></span><span id="statusText">Đang khởi tạo...</span></div>
      </div>
    </header>

    <div id="ipv4Strip" class="ipv4-strip"></div>

    <div class="page-body">
      <div class="kpi-grid">
        <div class="card kpi"><div class="kpi-label">Tệp đã nhận</div><div id="kpiFiles" class="kpi-val">0</div></div>
        <div class="card kpi"><div class="kpi-label">Tổng dung lượng</div><div id="kpiBytes" class="kpi-val">0 byte</div></div>
        <div class="card kpi"><div class="kpi-label">Gần nhất</div><div id="kpiLast" class="kpi-val" style="font-size:15px;color:var(--muted);">Chờ kết nối</div></div>
      </div>

      <section class="card files-card">
        <div class="field-label">Danh sách tệp nhận được trong phiên</div>
        <div id="fileList" class="file-list">
          <div id="emptyHint" style="text-align:center;color:var(--dim);padding:36px 0;font-size:13px;">Chưa có tệp nào được gửi tới cổng {port}.</div>
        </div>
      </section>

      <div id="logBox" class="log-card"></div>
    </div>
    <div id="toast" class="toast"></div>
  </div>

  <script>
    {COMMON_CLIENT_JS}
    let lastSeq = 0;

    function addFileRow(item) {{
      const hint = document.getElementById("emptyHint");
      if (hint) hint.remove();
      const list = document.getElementById("fileList");
      const ext = (item.name.includes(".") ? item.name.split(".").pop() : "FILE").slice(0, 4).toUpperCase();
      const row = document.createElement("div");
      row.className = "file-row";
      row.innerHTML = `
        <div class="file-row-left">
          <span class="ext-pill">${{escHtml(ext)}}</span>
          <div style="min-width:0;">
            <div style="font-weight:600;color:var(--fg);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${{escHtml(item.name)}}</div>
            <div style="font-size:11.5px;color:var(--muted);font-family:var(--font-mono);">${{item.size.toLocaleString()}} byte · từ ${{escHtml(item.peer)}} · ${{item.time}}</div>
          </div>
        </div>
        <span class="pill ok" style="padding:3px 10px;font-size:11px;">OK</span>
      `;
      list.prepend(row);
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
      renderIpv4Strip("ipv4Strip", st.ipv4s || [], {port});
      const pill = document.getElementById("statusPill");
      pill.className = "pill " + (st.pill_kind || "warn");
      document.getElementById("statusText").textContent = st.status || "Đang lắng nghe";
      document.getElementById("kpiFiles").textContent = String(st.total_files || 0);
      document.getElementById("kpiBytes").textContent = `${{(st.total_bytes || 0).toLocaleString()}} byte`;
      const kl = document.getElementById("kpiLast");
      kl.textContent = st.last_text || "Chờ kết nối";
      kl.style.color = st.last_color || "var(--muted)";
    }}

    async function openFolder() {{
      const res = await postAction({{ action: "open_dir" }});
      if (!res.ok) showToast(res.error || "Không mở được thư mục.");
    }}

    async function pollLoop() {{
      while (true) {{
        try {{
          const res = await fetch(`/api/events?since=${{lastSeq}}`);
          const data = await res.json();
          lastSeq = data.seq;
          applyState(data.state);
          for (const ev of data.events) {{
            if (ev.kind === "file") addFileRow(ev);
            else if (ev.kind === "log") appendLog(ev.text, ev.level, ev.time);
          }}
        }} catch (e) {{
          await new Promise(r => setTimeout(r, 600));
        }}
      }}
    }}
    pollLoop();
  </script>
</body>
</html>"""


def esc_js_html(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


class FileTransferServerApp:
    def __init__(self) -> None:
        self.server_sock: socket.socket | None = None
        self.closing = False
        self.total_files = 0
        self.total_bytes = 0
        self.ui = WebUIController(
            build_html(SAVE_DIR, PORT),
            on_action=self.handle_action,
            on_shutdown=self.shutdown,
        )
        self.ui.set_state(
            status=f"Đang lắng nghe :{PORT}",
            pill_kind="warn",
            ipv4s=get_local_ipv4_list(),
            total_files=0,
            total_bytes=0,
            last_text="Chờ kết nối",
        )
        threading.Thread(target=self._server_loop, daemon=True).start()

    def shutdown(self) -> None:
        self.closing = True
        if self.server_sock is not None:
            try:
                self.server_sock.close()
            except OSError:
                pass

    def handle_action(self, payload: dict[str, Any]) -> dict[str, Any]:
        if payload.get("action") == "open_dir":
            SAVE_DIR.mkdir(exist_ok=True)
            try:
                if hasattr(os, "startfile"):
                    os.startfile(SAVE_DIR)
                else:
                    subprocess.Popen(["xdg-open", str(SAVE_DIR)])
                return {"ok": True}
            except OSError as exc:
                return {"ok": False, "error": str(exc)}
        if payload.get("action") == "refresh_ips":
            self.ui.set_state(ipv4s=get_local_ipv4_list())
            return {"ok": True}
        return {"ok": False}

    def _log(self, text: str, level: str) -> None:
        self.ui.emit("log", text=text, level=level)

    def _server_loop(self) -> None:
        try:
            SAVE_DIR.mkdir(exist_ok=True)
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind((HOST, PORT))
            srv.listen(5)
            self.server_sock = srv
            self.ui.set_state(status=f"Đang lắng nghe :{PORT}", pill_kind="ok")
            self._log(f"[SERVER] File server đang lắng nghe tại {HOST}:{PORT}", "info")

            while not self.closing:
                try:
                    client_socket, client_address = srv.accept()
                except OSError:
                    break

                peer = f"{client_address[0]}:{client_address[1]}"
                with client_socket:
                    client_socket.settimeout(CLIENT_TIMEOUT)
                    try:
                        saved_name, received = handle_client(client_socket, client_address, on_log=self._log)
                        self.total_files += 1
                        self.total_bytes += received
                        self.ui.set_state(
                            total_files=self.total_files,
                            total_bytes=self.total_bytes,
                            last_text=f"OK: {saved_name}",
                            last_color="#34d399",
                        )
                        self.ui.emit("file", name=saved_name, size=received, peer=peer)
                    except TimeoutError:
                        self.ui.set_state(last_text="Hết thời gian chờ", last_color="#fda4af")
                        self._log(f"[SERVER] Hết thời gian chờ dữ liệu từ {peer}", "err")
                        try:
                            send_line(client_socket, "ERROR|Hết thời gian chờ truyền dữ liệu.")
                        except OSError:
                            pass
                    except (ConnectionError, ValueError, OSError) as exc:
                        self.ui.set_state(last_text="Lỗi truyền tệp", last_color="#fda4af")
                        self._log(f"[SERVER] Lỗi từ {peer}: {exc}", "err")
                        try:
                            send_line(client_socket, f"ERROR|{exc}")
                        except OSError:
                            pass
        except OSError as exc:
            code = getattr(exc, "winerror", None) or getattr(exc, "errno", None)
            prefix = f"[Mã lỗi: {code}] " if code is not None else ""
            err = f"Không khởi tạo được server {prefix}: {exc}"
            self.ui.set_state(status="Lỗi khởi tạo", pill_kind="err", last_text="Lỗi", last_color="#fda4af")
            self._log(err, "err")


def run_cli() -> None:
    SAVE_DIR.mkdir(exist_ok=True)

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind((HOST, PORT))
        server.listen(5)

        print(f"[SERVER] File server đang lắng nghe tại 0.0.0.0:{PORT}")
        print(f"[SERVER] IPv4 máy chủ (nhập ở Client): {', '.join(get_local_ipv4_list())}")
        print(f"[SERVER] Tệp nhận được sẽ lưu tại: {SAVE_DIR}")
        print("[SERVER] Nhấn Ctrl+C để dừng.\n")

        while True:
            client_socket, client_address = server.accept()
            with client_socket:
                client_socket.settimeout(CLIENT_TIMEOUT)
                try:
                    handle_client(client_socket, client_address)
                except TimeoutError:
                    print(f"[SERVER] Quá thời gian chờ dữ liệu từ {client_address[0]}:{client_address[1]}")
                    try:
                        send_line(client_socket, "ERROR|Hết thời gian chờ truyền dữ liệu.")
                    except OSError:
                        pass
                except (ConnectionError, ValueError, OSError) as exc:
                    print(f"[SERVER] Lỗi: {exc}")
                    try:
                        send_line(client_socket, f"ERROR|{exc}")
                    except OSError:
                        pass


def main() -> None:
    if "--cli" in sys.argv:
        run_cli()
        return

    app = FileTransferServerApp()
    run_desktop_web_app(app.ui, width=920, height=700)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n[SERVER] Đã dừng.")
    except OSError as exc:
        code = getattr(exc, "winerror", None) or getattr(exc, "errno", None)
        prefix = f"[Mã lỗi: {code}] " if code is not None else ""
        print(f"[SERVER] Lỗi khởi tạo/mạng {prefix}: {exc}")
