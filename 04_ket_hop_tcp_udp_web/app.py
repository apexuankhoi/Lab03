# -*- coding: utf-8 -*-
"""Điểm vào chính của Bộ Lab Kết Hợp Buổi 2 & Buổi 3 — Tầng Giao Vận & Ứng Dụng Socket (TCP & UDP).

Đặc điểm kỹ thuật:
- HTTP/1.1 Keep-Alive + TCP_NODELAY giúp cầu nối Browser ↔ Python đạt độ trễ dưới 1 ms.
- Hỗ trợ mở nhiều cửa sổ độc lập trên cùng 1 laptop (cổng ưu tiên 8765 theo tài liệu Buổi 3,
  tự động cấp cổng kế tiếp 8766, 8767... khi mở thêm cửa sổ Client).
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from core_ui import (
    UnifiedHub,
    enable_tcp_nodelay,
    get_local_ipv4_list,
    local_ip_hint,
    pick_local_file_dialog,
)
from mod_buoi3_transport import (
    SAMPLE_RATE,
    TextLabModule,
    VoiceLabModule,
    parse_device_id,
    query_audio_devices,
    validate_audio_settings,
)
from mod_chat11_file import Chat11Module, FileTransferModule
from mod_group_chat_udp import GroupChatUdpModule

APP_DIR = Path(__file__).resolve().parent
APP_FILE = Path(__file__).resolve()


class UnifiedLabApp:
    def __init__(self, web_port: int) -> None:
        self.web_port = web_port
        self.hub = UnifiedHub()
        self.text_lab = TextLabModule(self.hub)
        self.voice_lab = VoiceLabModule(self.hub)
        self.chat11 = Chat11Module(self.hub)
        self.file_tx = FileTransferModule(self.hub, APP_DIR)
        self.group_chat = GroupChatUdpModule(self.hub)
        self.refresh_sys_info()

    def refresh_sys_info(self) -> dict[str, Any]:
        info = {
            "local_ip": local_ip_hint(),
            "ipv4s": get_local_ipv4_list(),
            "hostname": socket.gethostname(),
            "web_port": self.web_port,
            "web": f"http://127.0.0.1:{self.web_port}",
        }
        self.hub.replace_state("sys_info", info)
        return info

    def shutdown(self) -> None:
        self.text_lab.stop_server()
        self.text_lab.disconnect_client()
        self.voice_lab.stop(wait=False, log_stop=False)
        self.chat11.stop_server()
        self.chat11.client_disconnect(quiet=True)
        self.file_tx.stop_server()
        self.group_chat.stop_all(announce=False)


class FastThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def get_request(self):
        conn, addr = super().get_request()
        enable_tcp_nodelay(conn)
        return conn, addr


def build_handler(app: UnifiedLabApp):
    index_path = APP_DIR / "templates" / "index.html"

    class UnifiedHTTPHandler(BaseHTTPRequestHandler):
        # Bật HTTP/1.1 Keep-Alive để tái sử dụng kết nối TCP cho media & long-poll
        protocol_version = "HTTP/1.1"
        server_version = "DNUUnifiedSocketLab/2.0"

        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _send_bytes(
            self,
            raw: bytes,
            content_type: str = "application/json; charset=utf-8",
            status: int = HTTPStatus.OK,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send_bytes(raw, "application/json; charset=utf-8", status)

        def _read_body(self) -> bytes:
            length = int(self.headers.get("Content-Length", "0") or 0)
            return self.rfile.read(length) if length > 0 else b""

        def _read_json(self) -> dict[str, Any]:
            raw = self._read_body()
            if not raw:
                return {}
            return json.loads(raw.decode("utf-8") or "{}")

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            if path == "/":
                html_bytes = index_path.read_bytes()
                return self._send_bytes(html_bytes, "text/html; charset=utf-8")

            if path == "/api/health":
                return self._json({"ok": True, "port": app.web_port})

            if path == "/api/info":
                return self._json(app.refresh_sys_info())

            if path == "/api/poll":
                qs = urllib.parse.parse_qs(parsed.query)
                s_since = int(qs.get("s", ["0"])[0])
                e_since = int(qs.get("e", ["0"])[0])
                m_since = int(qs.get("m", ["0"])[0])
                wait_s = float(qs.get("w", ["10"])[0])
                wait_s = max(0.0, min(15.0, wait_s))
                return self._json(app.hub.poll(s_since, e_since, m_since, wait_sec=wait_s))

            if path == "/api/logs":
                return self._json(app.hub.get_all_logs())

            if path == "/api/voice/status":
                return self._json(app.voice_lab.get_status_dict())

            if path == "/api/group/metrics":
                return self._json({"ok": True, **app.group_chat.get_metrics()})

            if path == "/api/audio/devices":
                try:
                    return self._json(query_audio_devices())
                except Exception as exc:
                    return self._json({"ok": False, "error": str(exc), "devices": []}, 400)

            return self._json({"ok": False, "error": "Không tìm thấy đường dẫn"}, 404)

        def do_POST(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            # 1. Endpoint nhị phân tốc độ cao cho Audio/Video/Livestream của Group Chat (Zero Base64!)
            if path == "/api/group/media-bin":
                qs = urllib.parse.parse_qs(parsed.query)
                kind = qs.get("kind", [""])[0]
                raw = self._read_body()
                try:
                    app.group_chat.send_local_media_binary(kind, raw)
                    return self._json({"ok": True})
                except Exception as exc:
                    return self._json({"ok": False, "error": str(exc)}, 400)

            # 2. Endpoint kéo-thả tệp nhị phân cho Truyền File TCP
            if path == "/api/file/upload-drop":
                raw = self._read_body()
                raw_name = urllib.parse.unquote(self.headers.get("X-File-Name", "dropped.bin"))
                host = self.headers.get("X-Target-Host", "127.0.0.1")
                port = int(self.headers.get("X-Target-Port", "5003") or 5003)
                try:
                    res = app.file_tx.send_file_from_bytes(host, port, raw_name, raw)
                    return self._json(res)
                except Exception as exc:
                    return self._json({"ok": False, "error": str(exc)}, 400)

            # 3. Các endpoint điều khiển JSON
            try:
                data = self._read_json()
            except Exception:
                data = {}

            try:
                if path == "/api/spawn-window":
                    tab = str(data.get("tab") or "group")
                    cmd = [sys.executable, "-X", "utf8", str(APP_FILE), "--new-instance", f"--tab={tab}"]
                    subprocess.Popen(cmd, cwd=str(APP_DIR))
                    return self._json({"ok": True})

                if path == "/api/logs/clear":
                    app.hub.clear_logs()
                    return self._json({"ok": True})

                # --- BUỔI 3: TEXT TCP / UDP ---
                if path == "/api/text/server/start":
                    app.text_lab.start_server(
                        str(data.get("proto", "tcp")), int(data.get("port", 5001))
                    )
                    return self._json({"ok": True})
                if path == "/api/text/server/stop":
                    app.text_lab.stop_server()
                    return self._json({"ok": True})
                if path == "/api/text/client/connect":
                    app.text_lab.connect_client(
                        str(data.get("proto", "tcp")),
                        str(data.get("host") or "").strip(),
                        int(data.get("port", 5001)),
                    )
                    return self._json({"ok": True})
                if path == "/api/text/client/send":
                    reply = app.text_lab.send_message(str(data.get("message", "")).strip())
                    return self._json({"ok": True, "reply": reply})
                if path == "/api/text/client/disconnect":
                    app.text_lab.disconnect_client()
                    return self._json({"ok": True})

                # --- BUỔI 3: AUDIO & GỌI THOẠI UDP / TCP ---
                if path == "/api/audio/check":
                    in_dev = parse_device_id(data.get("input_device"))
                    out_dev = parse_device_id(data.get("output_device"))
                    validate_audio_settings(in_dev, out_dev, open_test=True)
                    app.hub.add_log("VOICE", f"Kiểm tra Audio: OK ({SAMPLE_RATE} Hz, mono, int16).")
                    return self._json(
                        {
                            "ok": True,
                            "message": f"Microphone và Loa mở thử thành công ở {SAMPLE_RATE} Hz, mono, int16.",
                        }
                    )

                if path == "/api/voice/start":
                    in_dev = parse_device_id(data.get("input_device"))
                    out_dev = parse_device_id(data.get("output_device"))
                    role = str(data.get("role", "host"))
                    proto = str(data.get("proto", "udp"))
                    host = str(data.get("host") or "").strip() or None
                    port = int(data.get("port", 5000))
                    drop_rate = float(data.get("drop_rate", 0))
                    jitter_ms = float(data.get("jitter_ms", 0))
                    if role not in ("host", "join"):
                        raise ValueError("Vai trò không hợp lệ.")
                    if proto not in ("tcp", "udp"):
                        raise ValueError("Giao thức không hợp lệ.")
                    if not (1 <= port <= 65535):
                        raise ValueError("Port phải nằm trong khoảng 1–65535.")
                    if role == "join" and not host:
                        raise ValueError("Máy B (Join) cần nhập IP của Máy A (Host).")
                    app.voice_lab.start(
                        role=role,
                        proto=proto,
                        host=host,
                        port=port,
                        drop_rate=drop_rate,
                        jitter_ms=jitter_ms,
                        input_device=in_dev,
                        output_device=out_dev,
                    )
                    return self._json({"ok": True})

                if path == "/api/voice/sim":
                    app.voice_lab.update_live_simulation(
                        drop_rate=data.get("drop_rate"),
                        jitter_ms=data.get("jitter_ms"),
                    )
                    return self._json({"ok": True})

                if path == "/api/voice/stop":
                    app.voice_lab.stop()
                    return self._json({"ok": True})

                # --- BUỔI 2: CHAT 1:1 TCP ---
                if path == "/api/chat11/action":
                    act = data.get("action")
                    if act == "srv_start":
                        app.chat11.start_server(int(data.get("port", 5000)))
                    elif act == "srv_stop":
                        app.chat11.stop_server()
                    elif act == "srv_send":
                        app.chat11.server_send(str(data.get("text", "")))
                    elif act == "srv_kick":
                        app.chat11.server_kick()
                    elif act == "cli_connect":
                        app.chat11.client_connect(
                            str(data.get("host", "127.0.0.1")), int(data.get("port", 5000))
                        )
                    elif act == "cli_send":
                        app.chat11.client_send(str(data.get("text", "")))
                    elif act == "cli_disconnect":
                        app.chat11.client_disconnect()
                    else:
                        return self._json({"ok": False, "error": "Hành động Chat 1:1 không hợp lệ"}, 400)
                    return self._json({"ok": True})

                # --- BUỔI 2: TRUYỀN FILE TCP ---
                if path == "/api/file/action":
                    act = data.get("action")
                    if act == "srv_start":
                        app.file_tx.start_server(int(data.get("port", 5003)))
                        return self._json({"ok": True})
                    if act == "srv_stop":
                        app.file_tx.stop_server()
                        return self._json({"ok": True})
                    if act == "set_wrong_ack":
                        app.file_tx.set_simulate_wrong_ack(bool(data.get("enabled")))
                        return self._json({"ok": True})
                    if act == "send_path":
                        return self._json(
                            app.file_tx.send_file_from_path(
                                str(data.get("host", "127.0.0.1")),
                                int(data.get("port", 5003)),
                                str(data.get("path", "")),
                            )
                        )
                    if act == "pick_file":
                        chosen = pick_local_file_dialog(str(APP_DIR))
                        return self._json({"ok": bool(chosen), "path": chosen})
                    if act == "open_folder":
                        app.file_tx.open_received_folder()
                        return self._json({"ok": True})
                    return self._json({"ok": False, "error": "Hành động Truyền File không hợp lệ"}, 400)

                # --- BUỔI 2 + 3: GROUP CHAT DISCORD + UDP MEDIA ---
                if path == "/api/group/action":
                    return self._json(app.group_chat.handle_action(data))

                return self._json({"ok": False, "error": "Không tìm thấy đường dẫn"}, 404)
            except Exception as exc:
                area = "TEXT"
                if path.startswith(("/api/voice", "/api/audio")):
                    area = "VOICE"
                elif path.startswith("/api/chat11"):
                    area = "CHAT11"
                elif path.startswith("/api/file"):
                    area = "FILE"
                elif path.startswith("/api/group"):
                    area = "GROUP"
                app.hub.add_log(area, f"LỖI: {exc}")
                return self._json({"ok": False, "error": str(exc)}, 400)

    return UnifiedHTTPHandler


def bind_http_server(prefer_new: bool = False) -> FastThreadingHTTPServer:
    """Ưu tiên cổng 8765 (chuẩn tài liệu Buổi 3); nếu đã có cửa sổ chạy thì tự tăng 8766..8790."""
    candidates = list(range(8766, 8795)) if prefer_new else [8765, *range(8766, 8795)]
    dummy_handler = BaseHTTPRequestHandler
    for port in candidates:
        try:
            return FastThreadingHTTPServer(("127.0.0.1", port), dummy_handler)
        except OSError:
            continue
    return FastThreadingHTTPServer(("127.0.0.1", 0), dummy_handler)


def main() -> None:
    prefer_new = "--new-instance" in sys.argv
    no_browser = os.environ.get("SOCKET_LAB_NO_BROWSER") == "1" or "--no-browser" in sys.argv
    initial_tab = ""
    for arg in sys.argv[1:]:
        if arg.startswith("--tab="):
            initial_tab = arg.split("=", 1)[1].strip()

    server = bind_http_server(prefer_new=prefer_new)
    web_port = int(server.server_address[1])
    app = UnifiedLabApp(web_port=web_port)
    server.RequestHandlerClass = build_handler(app)

    url = f"http://127.0.0.1:{web_port}"
    if initial_tab:
        url += f"/#{initial_tab}"

    print("=" * 72)
    print("BỘ LAB KẾT HỢP BUỔI 2 & BUỔI 3 - TCP / UDP & SOCKET APPLICATION SUITE")
    print(f"IP LAN gợi ý của máy này : {local_ip_hint()}")
    print(f"Danh sách IPv4 phát hiện : {', '.join(get_local_ipv4_list())}")
    print(f"Giao diện Web đang chạy  : {url}")
    print("Không đóng cửa sổ này trong khi đang thực hành.")
    print("=" * 72)

    if not no_browser:
        def _open():
            time.sleep(0.6)
            try:
                webbrowser.open(url)
            except Exception:
                pass
        threading.Thread(target=_open, daemon=True).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
