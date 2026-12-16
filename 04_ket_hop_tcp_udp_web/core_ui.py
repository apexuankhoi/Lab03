# -*- coding: utf-8 -*-
"""Lõi tiện ích mạng, bộ đệm dòng TCP, nhật ký Transport và kênh đẩy UI/Media độ trễ thấp."""

from __future__ import annotations

import base64
import shutil
import socket
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

ENCODING = "utf-8"

CONNECT_ERROR_REASONS: dict[int, tuple[str, str]] = {
    10061: ("WSAECONNREFUSED", "Server chưa chạy, sai cổng (port), hoặc bị firewall từ chối."),
    111: ("ECONNREFUSED", "Server chưa chạy, sai cổng (port), hoặc bị firewall từ chối."),
    10060: ("WSAETIMEDOUT", "Hết thời gian chờ kết nối: sai IP, máy đích không phản hồi, hoặc firewall chặn."),
    110: ("ETIMEDOUT", "Hết thời gian chờ kết nối: sai IP, máy đích không phản hồi, hoặc firewall chặn."),
    10049: ("WSAEADDRNOTAVAIL", "Địa chỉ đích không hợp lệ (không kết nối tới 0.0.0.0; hãy dùng 127.0.0.1 hoặc IP LAN)."),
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
}


def enable_tcp_nodelay(sock: socket.socket) -> None:
    """Tắt thuật toán Nagle (TCP_NODELAY) để giảm trễ gom gói cho chat & media."""
    try:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except OSError:
        pass


def safe_close(sock: socket.socket | None) -> None:
    if sock is None:
        return
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    try:
        sock.close()
    except OSError:
        pass


def local_ip_hint() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        if ip and ip != "0.0.0.0":
            return ip
    except OSError:
        pass
    finally:
        s.close()
    try:
        return socket.gethostbyname(socket.gethostname())
    except OSError:
        return "127.0.0.1"


def get_local_ipv4_list() -> list[str]:
    """Thu thập danh sách IPv4 cục bộ (ưu tiên IP LAN/Wi-Fi đang hoạt động, kèm 127.0.0.1)."""
    ips: list[str] = []
    primary = local_ip_hint()
    if primary and not primary.startswith("127.") and primary != "0.0.0.0":
        ips.append(primary)
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and ip != "0.0.0.0" and ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    if "127.0.0.1" not in ips:
        ips.append("127.0.0.1")
    return ips


def format_endpoint(addr: tuple[str, int] | None) -> str:
    if not addr:
        return "—"
    return f"{addr[0]}:{addr[1]}"


def get_error_code(exc: BaseException) -> int | None:
    code = getattr(exc, "winerror", None)
    return code if code is not None else getattr(exc, "errno", None)


def format_connect_error(exc: BaseException, host: str, port: int, timeout_sec: float = 8.0) -> str:
    code = get_error_code(exc)
    if isinstance(exc, TimeoutError) and code is None:
        code_label = "TIMEOUT"
        detail = f"Hết thời gian chờ ({timeout_sec:.0f}s): sai IP, máy đích không phản hồi, hoặc firewall chặn."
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
    return f"Không kết nối được tới {host}:{port} [{code_label}] -> {detail}"


def send_line(sock: socket.socket, text: str) -> None:
    clean_text = text.replace("\r", " ").replace("\n", " ")
    sock.sendall((clean_text + "\n").encode(ENCODING))


class BufferedLineReader:
    """Đọc dòng phân tách bởi \\n bằng buffer 64KB tốc độ cao."""

    def __init__(self, sock: socket.socket, max_bytes: int = 1024 * 1024) -> None:
        self.sock = sock
        self.max_bytes = max_bytes
        self._buf = bytearray()

    def readline(self, encoding: str = ENCODING) -> str | None:
        while True:
            nl_idx = self._buf.find(b"\n")
            if nl_idx != -1:
                raw = bytes(self._buf[:nl_idx])
                del self._buf[: nl_idx + 1]
                return raw.decode(encoding, errors="replace").rstrip("\r")

            if len(self._buf) >= self.max_bytes:
                raise ValueError(f"Thông điệp vượt quá giới hạn {self.max_bytes} byte.")

            chunk = self.sock.recv(65536)
            if not chunk:
                if not self._buf:
                    return None
                raw = bytes(self._buf)
                self._buf.clear()
                return raw.decode(encoding, errors="replace").rstrip("\r")
            self._buf.extend(chunk)


class UnifiedHub:
    """Điều phối sự kiện UI, trạng thái các phân hệ, Nhật ký Transport và Media thời gian thực.

    Cải tiến triệt tiêu độ trễ so với bản cũ:
    1. Tách riêng `state_seq`, `event_seq`, `media_seq`: khi chỉ có gói Audio/Video đến,
       server KHÔNG serialize lại state lớn và trình duyệt KHÔNG vẽ lại DOM.
    2. Tách hàng đợi Audio (`deque` riêng) khỏi bộ nhớ đệm khung hình Video/Livestream:
       Video/Live chỉ giữ DUY NHẤT khung hình mới nhất cho mỗi `(scope, kind, sender)`,
       loại bỏ hoàn toàn hiện tượng dồn ứ frame cũ hoặc tràn mất gói âm thanh.
    """

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._state_seq = 0
        self._event_seq = 0
        self._media_seq = 0
        self._log_seq = 0

        self._states: dict[str, dict[str, Any]] = {}
        self._events: deque[dict[str, Any]] = deque(maxlen=600)
        self._logs: deque[dict[str, Any]] = deque(maxlen=400)

        # Kênh media tách biệt: audio giữ theo thứ tự, video/live chỉ giữ frame mới nhất mỗi nguồn
        self._audio_queue: deque[dict[str, Any]] = deque(maxlen=96)
        self._latest_frames: dict[tuple[str, str, str], dict[str, Any]] = {}

    def add_log(self, area: str, message: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        with self._cond:
            self._log_seq += 1
            item = {"seq": self._log_seq, "time": stamp, "area": area, "message": str(message)}
            self._logs.append(item)
            self._event_seq += 1
            self._events.append({"seq": self._event_seq, "scope": "log", "kind": "log", "item": item})
            self._cond.notify_all()

    def clear_logs(self) -> None:
        with self._cond:
            self._logs.clear()
            self._event_seq += 1
            self._events.append({"seq": self._event_seq, "scope": "log", "kind": "logs_cleared"})
            self._cond.notify_all()

    def get_all_logs(self) -> list[dict[str, Any]]:
        with self._cond:
            return list(self._logs)

    def update_state(self, scope: str, **updates: Any) -> None:
        with self._cond:
            bucket = self._states.setdefault(scope, {})
            bucket.update(updates)
            self._state_seq += 1
            self._cond.notify_all()

    def replace_state(self, scope: str, new_state: dict[str, Any]) -> None:
        with self._cond:
            self._states[scope] = dict(new_state)
            self._state_seq += 1
            self._cond.notify_all()

    def get_state(self, scope: str) -> dict[str, Any]:
        with self._cond:
            return dict(self._states.get(scope, {}))

    def emit_event(self, scope: str, kind: str, **payload: Any) -> None:
        with self._cond:
            self._event_seq += 1
            ev = {
                "seq": self._event_seq,
                "scope": scope,
                "kind": kind,
                "time": time.strftime("%H:%M"),
                **payload,
            }
            self._events.append(ev)
            self._cond.notify_all()

    def push_audio_pcm(self, scope: str, sender: str, raw_pcm: bytes) -> None:
        b64 = base64.b64encode(raw_pcm).decode("ascii")
        self.push_audio_b64(scope, sender, b64)

    def push_audio_b64(self, scope: str, sender: str, b64: str) -> None:
        if not b64:
            return
        with self._cond:
            self._media_seq += 1
            self._audio_queue.append(
                {
                    "seq": self._media_seq,
                    "scope": scope,
                    "kind": "aud",
                    "sender": sender,
                    "data": b64,
                }
            )
            self._cond.notify_all()

    def push_frame_bytes(self, scope: str, kind: str, sender: str, raw_jpeg: bytes) -> None:
        b64 = base64.b64encode(raw_jpeg).decode("ascii") if raw_jpeg else ""
        self.push_frame_b64(scope, kind, sender, b64)

    def push_frame_b64(self, scope: str, kind: str, sender: str, b64: str) -> None:
        with self._cond:
            self._media_seq += 1
            self._latest_frames[(scope, kind, sender)] = {
                "seq": self._media_seq,
                "scope": scope,
                "kind": kind,
                "sender": sender,
                "data": b64,
            }
            self._cond.notify_all()

    def poll(
        self,
        state_since: int,
        event_since: int,
        media_since: int,
        wait_sec: float = 12.0,
    ) -> dict[str, Any]:
        with self._cond:
            has_updates = (
                self._state_seq > state_since
                or self._event_seq > event_since
                or self._media_seq > media_since
            )
            if not has_updates and wait_sec > 0:
                self._cond.wait(timeout=wait_sec)

            state_changed = self._state_seq > state_since
            states_snapshot = (
                {k: dict(v) for k, v in self._states.items()} if state_changed else None
            )
            events_out = [e for e in self._events if e["seq"] > event_since]

            media_out: list[dict[str, Any]] = [
                a for a in self._audio_queue if a["seq"] > media_since
            ]
            frames_out = [
                f for f in self._latest_frames.values() if f["seq"] > media_since
            ]
            frames_out.sort(key=lambda item: item["seq"])
            media_out.extend(frames_out)

            return {
                "state_seq": self._state_seq,
                "event_seq": self._event_seq,
                "media_seq": self._media_seq,
                "state_changed": state_changed,
                "states": states_snapshot,
                "events": events_out,
                "media": media_out,
            }


def pick_local_file_dialog(initial_dir: str) -> str:
    script = (
        "import tkinter as tk; from tkinter import filedialog; "
        "r = tk.Tk(); r.withdraw(); r.attributes('-topmost', True); "
        f"p = filedialog.askopenfilename(title='Chọn tệp cần gửi qua TCP', initialdir={initial_dir!r}); "
        "r.destroy(); print(p or '', end='')"
    )
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    return proc.stdout.strip()


def find_app_browser() -> tuple[str | None, bool]:
    chrome_candidates = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        shutil.which("google-chrome"),
        shutil.which("chromium"),
    ]
    for path in chrome_candidates:
        if path and Path(path).is_file():
            return str(path), False

    edge_candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        shutil.which("msedge"),
    ]
    for path in edge_candidates:
        if path and Path(path).is_file():
            return str(path), True
    return None, False
