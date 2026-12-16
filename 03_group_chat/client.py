"""Bài 3 - Client phòng chat nhiều người (Web UI, đồng bộ online, DM, Voice/Video Nhóm, Minigames + --cli)."""

from __future__ import annotations

import base64
import collections
import json
import random
import socket
import struct
import sys
import threading
from typing import Any

from group_features import build_group_html
from ui_app import BufferedLineReader, WebUIController, run_desktop_web_app

PORT = 5002
ENCODING = "utf-8"
MAX_LINE_BYTES = 1024 * 1024
CONNECT_TIMEOUT = 10.0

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

    try:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except OSError:
        pass
    sock.settimeout(CONNECT_TIMEOUT)
    try:
        sock.connect((host, port))
    except (OSError, OverflowError) as exc:
        raise ConnectError(format_connect_error(exc, host, port)) from exc
    finally:
        try:
            sock.settimeout(None)
        except OSError:
            pass


def encode_line(text: str) -> bytes:
    clean_text = text.replace("\r", " ").replace("\n", " ")
    return (clean_text + "\n").encode(ENCODING)


def send_line(sock: socket.socket, text: str) -> None:
    sock.sendall(encode_line(text))


class OutboundMediaWorker:
    """Gửi media bất đồng bộ từ Client lên Server: gộp toàn bộ dải của 1 frame vào 1 syscall và tự bỏ frame cũ khi nghẽn."""

    def __init__(self, sock: socket.socket, send_lock: threading.Lock) -> None:
        self.sock = sock
        self.send_lock = send_lock
        self._cond = threading.Condition()
        self._closed = False
        self._clears: collections.deque[bytes] = collections.deque()
        self._aud: collections.deque[bytes] = collections.deque(maxlen=20)
        self._vp8: dict[int, collections.deque[tuple[bool, bytes]]] = {}
        self._vp8_wait_key: set[int] = set()
        self._frames: dict[str, bytes] = {}
        threading.Thread(target=self._loop, daemon=True).start()

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._clears.clear()
            self._aud.clear()
            self._vp8.clear()
            self._vp8_wait_key.clear()
            self._frames.clear()
            self._cond.notify_all()

    def put_aud(self, payload: bytes) -> None:
        with self._cond:
            if not self._closed:
                self._aud.append(payload)
                self._cond.notify()

    def put_vp8(self, stream_id: int, is_key: bool, payload: bytes) -> None:
        with self._cond:
            if self._closed:
                return
            q = self._vp8.setdefault(stream_id, collections.deque())
            if is_key:
                q.clear()
                self._vp8_wait_key.discard(stream_id)
                q.append((True, payload))
            else:
                if stream_id in self._vp8_wait_key:
                    return
                if len(q) >= 24:
                    q.clear()
                    self._vp8_wait_key.add(stream_id)
                    return
                q.append((False, payload))
            self._cond.notify()

    def put_frame(self, stream_key: str, payload: bytes) -> None:
        with self._cond:
            if not self._closed:
                self._frames[stream_key] = payload
                self._cond.notify()

    def put_clear(self, stream_key: str, payload: bytes) -> None:
        with self._cond:
            if not self._closed:
                self._frames.pop(stream_key, None)
                if stream_key == "vid":
                    self._vp8.pop(0, None)
                    self._vp8_wait_key.discard(0)
                elif stream_key == "live":
                    self._vp8.pop(1, None)
                    self._vp8_wait_key.discard(1)
                self._clears.append(payload)
                self._cond.notify()

    def _loop(self) -> None:
        while True:
            with self._cond:
                while not self._closed and not (self._clears or self._aud or self._vp8 or self._frames):
                    self._cond.wait()
                if self._closed:
                    return
                if self._clears:
                    chunk = b"".join(self._clears)
                    self._clears.clear()
                elif self._aud:
                    items: list[bytes] = []
                    while self._aud and len(items) < 4:
                        items.append(self._aud.popleft())
                    chunk = b"".join(items)
                elif self._vp8:
                    sid = next(iter(self._vp8))
                    q = self._vp8.pop(sid)
                    _, chunk = q.popleft()
                    if q:
                        self._vp8[sid] = q
                else:
                    k = next(iter(self._frames))
                    chunk = self._frames.pop(k)
            try:
                with self.send_lock:
                    self.sock.sendall(chunk)
            except OSError:
                self.close()
                return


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
        raise ValueError("Tin nhắn quá dài.")

    try:
        return data.decode(ENCODING).rstrip("\r")
    except UnicodeDecodeError as exc:
        raise ValueError("Dữ liệu nhận được không phải UTF-8 hợp lệ.") from exc


class GroupChatClientApp:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.send_lock = threading.Lock()
        self.sock: socket.socket | None = None
        self.outbox: OutboundMediaWorker | None = None
        self.stop_event = threading.Event()
        self.connected = False
        self.connecting = False
        self.username = ""
        self.math_qid = 0
        self.tx_drop_rate = 0.0  # Tỉ lệ % gián đoạn/drop gói gửi từ Client -> Server (0..100)
        self.tx_sent_pkts = 0
        self.tx_dropped_pkts = 0
        self.ui = WebUIController(
            build_group_html("client", PORT, 20),
            on_action=self.handle_action,
            on_media=self.handle_media,
            on_binary_media=self.handle_binary_media,
            on_shutdown=self.close_socket,
        )
        self.ui.set_state(
            connected=False,
            connecting=False,
            username="",
            members=[],
            call_users=[],
            live={"streamers": [], "watchers": {}, "flags": {}},
            status="Chưa vào phòng",
            pill_kind="",
            error="",
        )

    def _send_proto(self, line: str) -> bool:
        with self.lock:
            sock = self.sock
        if sock is None:
            return False
        try:
            with self.send_lock:
                send_line(sock, line)
            return True
        except OSError:
            return False

    def _should_drop_tx(self) -> bool:
        rate = self.tx_drop_rate
        if rate <= 0.0:
            return False
        if rate >= 100.0:
            return True
        return (random.random() * 100.0) < rate

    def _push_drop_stats(self) -> None:
        self.ui.set_drop_stats(
            drop_rate=self.tx_drop_rate,
            tx_sent=self.tx_sent_pkts,
            tx_dropped=self.tx_dropped_pkts,
        )

    def handle_binary_media(self, payload: bytes) -> None:
        if not self.connected or not payload:
            return
        with self.lock:
            outbox = self.outbox
        if outbox is None:
            return
        mtype = payload[0]
        if mtype == 0x01 and len(payload) > 11:
            _, sid, is_key, w, h, ts_ms = struct.unpack("!BBBHHI", payload[:11])
            if self._should_drop_tx():
                self.tx_dropped_pkts += 1
            else:
                b64 = base64.b64encode(payload[11:]).decode("ascii")
                outbox.put_vp8(sid, bool(is_key), encode_line(f"AV_VP8|{sid}|{is_key}|{w}|{h}|{ts_ms}|{b64}"))
                self.tx_sent_pkts += 1
            self._push_drop_stats()
        elif mtype == 0x02 and len(payload) > 6:
            _, sid, w, h = struct.unpack("!BBHH", payload[:6])
            if self._should_drop_tx():
                self.tx_dropped_pkts += 1
            else:
                b64 = base64.b64encode(payload[6:]).decode("ascii")
                outbox.put_frame("live" if sid == 1 else "vid", encode_line(f"AV_JPG|{sid}|{w}|{h}|{b64}"))
                self.tx_sent_pkts += 1
            self._push_drop_stats()
        elif mtype == 0x03 and len(payload) > 1:
            if self._should_drop_tx():
                self.tx_dropped_pkts += 1
            else:
                b64 = base64.b64encode(payload[1:]).decode("ascii")
                outbox.put_aud(encode_line(f"AV_AUD|{b64}"))
                self.tx_sent_pkts += 1
            self._push_drop_stats()
        elif mtype == 0x04 and len(payload) >= 2:
            cmd = payload[1]
            target = payload[2:].decode("utf-8", errors="ignore").strip()
            if cmd == 0:
                outbox.put_clear("vid", encode_line("AV_VID|"))
            elif cmd == 1:
                outbox.put_clear("live", encode_line("LIVE_STOP"))
            elif cmd == 2 and target:
                outbox.put_clear("keyreq", encode_line(f"AV_KEYREQ|{target}|0"))
            elif cmd == 3 and target:
                outbox.put_clear("keyreq", encode_line(f"AV_KEYREQ|{target}|1"))

    def handle_media(self, payload: dict[str, Any]) -> None:
        if not self.connected:
            return
        with self.lock:
            outbox = self.outbox
        if outbox is None:
            return
        kind = payload.get("kind")
        if kind == "aud" and payload.get("data"):
            if self._should_drop_tx():
                self.tx_dropped_pkts += 1
            else:
                outbox.put_aud(encode_line(f"AV_AUD|{payload['data']}"))
                self.tx_sent_pkts += 1
            self._push_drop_stats()
        elif kind in ("vid_batch", "live_batch"):
            slices = payload.get("slices") or []
            total = len(slices)
            if total == 0:
                return
            fid = int(payload.get("fid") or 0)
            w = int(payload.get("w") or 384)
            h = int(payload.get("h") or 288)
            proto_prefix = "AV_VIDS" if kind == "vid_batch" else "AV_LIVES"
            self_kind = "self_vids" if kind == "vid_batch" else "self_lives"
            stream_key = "vid" if kind == "vid_batch" else "live"
            drop_active = self.tx_drop_rate > 0.0
            batch_chunks: list[bytes] = []

            for idx, b64_slice in enumerate(slices):
                if not b64_slice:
                    continue
                if self._should_drop_tx():
                    self.tx_dropped_pkts += 1
                    if drop_active:
                        self.ui.emit_media(
                            self_kind,
                            sender=self.username or "Bạn",
                            slice_idx=idx,
                            total_slices=total,
                            fid=fid,
                            w=w,
                            h=h,
                            dropped=True,
                            data="",
                        )
                else:
                    batch_chunks.append(
                        encode_line(f"{proto_prefix}|{idx}|{total}|{fid}|{w}|{h}|{b64_slice}")
                    )
                    self.tx_sent_pkts += 1
                    if drop_active:
                        self.ui.emit_media(
                            self_kind,
                            sender=self.username or "Bạn",
                            slice_idx=idx,
                            total_slices=total,
                            fid=fid,
                            w=w,
                            h=h,
                            dropped=False,
                            data=b64_slice,
                        )
            if batch_chunks:
                outbox.put_frame(stream_key, b"".join(batch_chunks))
            self._push_drop_stats()
        elif kind == "vid" and payload.get("data"):
            if self._should_drop_tx():
                self.tx_dropped_pkts += 1
            else:
                outbox.put_frame("vid", encode_line(f"AV_VID|{payload['data']}"))
                self.tx_sent_pkts += 1
            self._push_drop_stats()
        elif kind == "vid_off":
            outbox.put_clear("vid", encode_line("AV_VID|"))
        elif kind == "live" and payload.get("data"):
            if self._should_drop_tx():
                self.tx_dropped_pkts += 1
            else:
                outbox.put_frame("live", encode_line(f"AV_LIVE|{payload['data']}"))
                self.tx_sent_pkts += 1
            self._push_drop_stats()
        elif kind == "live_stop":
            outbox.put_clear("live", encode_line("LIVE_STOP"))

    def close_socket(self) -> None:
        self.stop_event.set()
        with self.lock:
            sock = self.sock
            outbox = self.outbox
            self.sock = None
            self.outbox = None
            self.connected = False
            self.connecting = False
        if outbox is not None:
            outbox.close()
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass

    def handle_action(self, payload: dict[str, Any]) -> dict[str, Any]:
        action = payload.get("action")
        if action == "join":
            if self.connected or self.connecting:
                return {"ok": False}
            host = str(payload.get("host") or "127.0.0.1").strip() or "127.0.0.1"
            try:
                port = int(str(payload.get("port", "")).strip())
            except ValueError:
                err = f"Port '{payload.get('port')}' không hợp lệ. Hãy nhập số nguyên 1-65535."
                self.ui.set_state(status="Port không hợp lệ", pill_kind="err", error=err)
                return {"ok": False, "error": err}

            username = str(payload.get("username") or "").strip()
            if not username:
                err = "Bạn chưa nhập tên hiển thị."
                self.ui.set_state(error=err)
                return {"ok": False, "error": err}

            self.connecting = True
            self.stop_event.clear()
            self.ui.set_state(
                connecting=True,
                connected=False,
                status=f"Đang kết nối {host}:{port}...",
                pill_kind="warn",
                error="",
            )
            threading.Thread(target=self._join_and_recv, args=(host, port, username), daemon=True).start()
            return {"ok": True}

        if action == "set_drop_rate":
            rate = float(payload.get("rate", 0.0))
            self.tx_drop_rate = max(0.0, min(100.0, rate))
            if payload.get("reset_counts"):
                self.tx_sent_pkts = 0
                self.tx_dropped_pkts = 0
            self._push_drop_stats()
            return {"ok": True, "rate": self.tx_drop_rate}

        if action == "call_join":
            mode = "video" if payload.get("mode") == "video" else "voice"
            return {"ok": self._send_proto(f"CALL_JOIN|{mode}")}
        if action == "call_leave":
            return {"ok": self._send_proto("CALL_LEAVE")}
        if action == "live_start":
            return {"ok": self._send_proto("LIVE_START")}
        if action == "live_stop":
            return {"ok": self._send_proto("LIVE_STOP")}
        if action == "live_watch":
            streamer = str(payload.get("streamer") or "").strip()
            return {"ok": self._send_proto(f"LIVE_WATCH|{streamer}")}
        if action == "live_unwatch":
            streamer = str(payload.get("streamer") or "").strip()
            return {"ok": self._send_proto(f"LIVE_UNWATCH|{streamer}")}
        if action == "voice_state":
            m = "1" if payload.get("muted") else "0"
            c = "1" if payload.get("cam") else "0"
            return {"ok": self._send_proto(f"VSTATE|{m}|{c}")}
        if action == "game_caro_open":
            return {"ok": self._send_proto("GAME|caro|open")}
        if action == "game_caro_accept":
            return {"ok": self._send_proto("GAME|caro|accept")}
        if action == "game_caro_move":
            return {"ok": self._send_proto(f"GAME|caro|move|{int(payload['r'])}|{int(payload['c'])}")}
        if action == "game_rps_open":
            return {"ok": self._send_proto("GAME|rps|open")}
        if action == "game_rps_pick":
            return {"ok": self._send_proto(f"GAME|rps|pick|{payload.get('choice','')}")}
        if action == "game_guess_start":
            return {"ok": self._send_proto("GAME|guess|start")}
        if action == "game_guess_try":
            try:
                num = int(str(payload.get("num", "")).strip())
            except ValueError:
                return {"ok": False}
            return {"ok": self._send_proto(f"GAME|guess|try|{num}")}
        if action == "game_math_start":
            return {"ok": self._send_proto("GAME|math|start")}
        if action == "game_math_ans":
            try:
                ans = int(str(payload.get("ans", "")).strip())
            except ValueError:
                return {"ok": False}
            return {"ok": self._send_proto(f"GAME|math|ans|{self.math_qid}|{ans}")}

        if action == "send":
            text = str(payload.get("text") or "").strip()
            target = payload.get("target")
            if not text:
                return {"ok": False}
            if target:
                ok = self._send_proto(f"/dm {target}|{text}")
                if ok:
                    self.ui.emit("msg", sender=f"Bạn → @{target}", text=text, is_me=True, is_dm=True)
                    return {"ok": True}
            else:
                ok = self._send_proto(text)
                if ok:
                    self.ui.emit("msg", sender=f"Bạn ({self.username})", text=text, is_me=True, is_dm=False)
                    return {"ok": True}
            self._on_disconnect("Mất kết nối khi gửi tin nhắn.")
            return {"ok": False}

        if action == "quit":
            self.stop_event.set()
            self._send_proto("/quit")
            self.ui.emit("sys", text="Bạn đã rời phòng chat (/quit).")
            self.close_socket()
            self.ui.set_state(connected=False, connecting=False, members=[], call_users=[], live={"streamers": [], "watchers": {}, "flags": {}}, status="Đã rời phòng", pill_kind="")
            return {"ok": True}

        return {"ok": False}

    def _join_and_recv(self, host: str, port: int, username: str) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        try:
            connect_to_server(sock, host, port)
            reader = BufferedLineReader(sock, max_bytes=MAX_LINE_BYTES)
            prompt = reader.readline(ENCODING)
            if prompt != "NAME?":
                sock.close()
                self._fail_join("Protocol không đúng hoặc server không hợp lệ.")
                return

            send_line(sock, username)
            result = reader.readline(ENCODING)
            if result is None:
                sock.close()
                self._fail_join("Server đóng kết nối trước khi hoàn tất đăng nhập.")
                return
            if result.startswith("ERROR|"):
                sock.close()
                self._fail_join(result.split("|", 1)[1])
                return
            if not result.startswith("OK|"):
                sock.close()
                self._fail_join(f"Phản hồi đăng nhập không hợp lệ: {result}")
                return

            with self.lock:
                self.sock = sock
                self.outbox = OutboundMediaWorker(sock, self.send_lock)
                self.connecting = False
                self.connected = True
                self.username = username

            self.ui.set_state(
                connecting=False,
                connected=True,
                username=username,
                members=[username],
                status=f"Online · @{username}",
                pill_kind="ok",
                error="",
            )
            self.ui.emit("sys", text=result.split("|", 1)[1])

            unnotified_slices = 0
            while not self.stop_event.is_set():
                if unnotified_slices > 0 and not reader.has_buffered_line():
                    self.ui.flush_media()
                    unnotified_slices = 0
                raw = reader.readline(ENCODING)
                if raw is None:
                    if unnotified_slices > 0:
                        self.ui.flush_media()
                    if not self.stop_event.is_set():
                        self._on_disconnect("Server đã đóng kết nối.")
                    break
                if raw.startswith("USERS|"):
                    names = [n for n in raw.split("|", 1)[1].split(",") if n]
                    self.ui.set_state(members=names)
                elif raw.startswith("GSTATE|"):
                    gdata = json.loads(raw[7:])
                    self.math_qid = int(gdata.get("math", {}).get("qid", 0))
                    self.ui.set_state(game=gdata)
                elif raw.startswith("GOPEN|"):
                    self.ui.emit("open_game", tab=raw[6:])
                elif raw.startswith("CALL_USERS|"):
                    encoded = raw[11:]
                    users = []
                    for item in encoded.split(","):
                        if ":" in item:
                            n, m = item.split(":", 1)
                            users.append({"name": n, "mode": m})
                    self.ui.set_state(call_users=users)
                elif raw.startswith("LIVE_SYNC|"):
                    self.ui.set_state(live=json.loads(raw[10:]))
                elif raw.startswith("AV_VP8|"):
                    parts = raw.split("|", 7)
                    if len(parts) == 8 and self.ui.has_ws_client():
                        try:
                            self.ui.push_vp8_frame(
                                parts[1],
                                int(parts[2]),
                                parts[3] == "1",
                                int(parts[4]),
                                int(parts[5]),
                                int(parts[6]),
                                base64.b64decode(parts[7]),
                            )
                        except Exception:
                            pass
                elif raw.startswith("AV_JPG|"):
                    parts = raw.split("|", 5)
                    if len(parts) == 6 and self.ui.has_ws_client():
                        try:
                            self.ui.push_jpeg_frame(
                                parts[1],
                                int(parts[2]),
                                int(parts[3]),
                                int(parts[4]),
                                base64.b64decode(parts[5]),
                            )
                        except Exception:
                            pass
                elif raw.startswith("AV_KEYREQ|"):
                    parts = raw.split("|", 2)
                    if len(parts) == 3:
                        self.ui.push_ws_control(3 if parts[2] == "1" else 2, parts[1])
                elif raw.startswith("AV_AUD|"):
                    parts = raw.split("|", 2)
                    if len(parts) == 3:
                        if self.ui.has_ws_client():
                            try:
                                self.ui.push_pcm_audio(parts[1], base64.b64decode(parts[2]))
                            except Exception:
                                self.ui.emit_media("aud", sender=parts[1], data=parts[2])
                        else:
                            self.ui.emit_media("aud", sender=parts[1], data=parts[2])
                elif raw.startswith("AV_VIDS|"):
                    parts = raw.split("|", 7)
                    if len(parts) == 8:
                        defer = reader.has_buffered_line() and unnotified_slices < 7
                        self.ui.emit_media(
                            "vids",
                            _notify=not defer,
                            sender=parts[1],
                            slice_idx=int(parts[2]),
                            total_slices=int(parts[3]),
                            fid=int(parts[4]),
                            w=int(parts[5]),
                            h=int(parts[6]),
                            data=parts[7],
                        )
                        unnotified_slices = (unnotified_slices + 1) if defer else 0
                elif raw.startswith("AV_LIVES|"):
                    parts = raw.split("|", 7)
                    if len(parts) == 8:
                        defer = reader.has_buffered_line() and unnotified_slices < 7
                        self.ui.emit_media(
                            "lives",
                            _notify=not defer,
                            sender=parts[1],
                            slice_idx=int(parts[2]),
                            total_slices=int(parts[3]),
                            fid=int(parts[4]),
                            w=int(parts[5]),
                            h=int(parts[6]),
                            data=parts[7],
                        )
                        unnotified_slices = (unnotified_slices + 1) if defer else 0
                elif raw.startswith("AV_VID|"):
                    parts = raw.split("|", 2)
                    if len(parts) == 3:
                        if not parts[2]:
                            self.ui.push_ws_control(0, parts[1])
                        self.ui.emit_media("vid", sender=parts[1], data=parts[2])
                elif raw.startswith("AV_LIVE|"):
                    parts = raw.split("|", 2)
                    if len(parts) == 3:
                        if not parts[2]:
                            self.ui.push_ws_control(1, parts[1])
                        self.ui.emit_media("live", sender=parts[1], data=parts[2])
                elif raw.startswith("[HỆ THỐNG]"):
                    self.ui.emit("sys", text=raw.removeprefix("[HỆ THỐNG]").strip())
                elif raw.startswith("[Riêng từ ") and "] " in raw:
                    sender, body = raw[len("[Riêng từ "):].split("] ", 1)
                    self.ui.emit("msg", sender=sender, text=body, is_me=False, is_dm=True)
                elif raw.startswith("[") and "] " in raw:
                    sender, body = raw[1:].split("] ", 1)
                    self.ui.emit("msg", sender=sender, text=body, is_me=False, is_dm=False)
                else:
                    self.ui.emit("sys", text=raw)
        except ConnectError as exc:
            sock.close()
            self._fail_join(str(exc))
        except ValueError as exc:
            sock.close()
            if not self.connected:
                self._fail_join(f"Lỗi dữ liệu từ server: {exc}")
            elif not self.stop_event.is_set():
                self._on_disconnect(f"Lỗi dữ liệu từ server: {exc}")
        except OSError as exc:
            sock.close()
            code = get_error_code(exc)
            prefix = f"[Mã lỗi: {code}] " if code is not None else ""
            if not self.connected:
                self._fail_join(f"Lỗi kết nối {prefix}: {exc}")
            elif not self.stop_event.is_set():
                self._on_disconnect(f"Mất kết nối tới server {prefix}: {exc}")

    def _fail_join(self, err_msg: str) -> None:
        with self.lock:
            outbox = self.outbox
            self.outbox = None
            self.connecting = False
            self.connected = False
            self.sock = None
        if outbox is not None:
            outbox.close()
        self.ui.set_state(
            connecting=False,
            connected=False,
            members=[],
            call_users=[],
            live={"streamers": [], "watchers": {}, "flags": {}},
            status="Kết nối thất bại",
            pill_kind="err",
            error=err_msg,
        )
        self.ui.emit("sys", text="Không thể vào phòng — xem chi tiết ở thẻ báo lỗi.")

    def _on_disconnect(self, reason: str) -> None:
        self.close_socket()
        self.ui.set_state(
            connecting=False,
            connected=False,
            members=[],
            call_users=[],
            live={"streamers": [], "watchers": {}, "flags": {}},
            status="Mất kết nối",
            pill_kind="err",
        )
        self.ui.emit("sys", text=reason)


def receive_messages(reader: BufferedLineReader, stop_event: threading.Event) -> None:
    try:
        while not stop_event.is_set():
            message = reader.readline(ENCODING)
            if message is None:
                if not stop_event.is_set():
                    print("\n[CLIENT] Server đã đóng kết nối. Nhấn Enter để thoát.")
                    stop_event.set()
                break
            if message.startswith(("USERS|", "GSTATE|", "GOPEN|", "CALL_USERS|", "LIVE_SYNC|", "AV_")):
                continue
            print(f"\n{message}\nBạn > ", end="", flush=True)
    except ValueError as exc:
        if not stop_event.is_set():
            print(f"\n[CLIENT] Lỗi dữ liệu từ server: {exc}. Nhấn Enter để thoát.")
            stop_event.set()
    except OSError:
        if not stop_event.is_set():
            print("\n[CLIENT] Mất kết nối tới server. Nhấn Enter để thoát.")
            stop_event.set()


def run_cli() -> None:
    server_ip = input("Nhập IPv4 của server [127.0.0.1]: ").strip() or "127.0.0.1"
    username = input("Nhập tên của bạn: ").strip()

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
        print(f"[CLIENT] Đang kết nối tới {server_ip}:{PORT} ...")
        connect_to_server(client, server_ip, PORT)

        reader = BufferedLineReader(client, max_bytes=MAX_LINE_BYTES)
        prompt = reader.readline(ENCODING)
        if prompt != "NAME?":
            print("Protocol không đúng hoặc server không hợp lệ.")
            return

        send_line(client, username)
        result = reader.readline(ENCODING)
        if result is None:
            print("Server đóng kết nối trước khi hoàn tất đăng nhập.")
            return
        if result.startswith("ERROR|"):
            print(result.split("|", 1)[1])
            return
        if not result.startswith("OK|"):
            print(f"Phản hồi đăng nhập không hợp lệ: {result}")
            return

        print(result.split("|", 1)[1])
        print("Tin nhắn từ các thành viên sẽ xuất hiện ngay khi họ gửi.\n")

        stop_event = threading.Event()
        receive_thread = threading.Thread(target=receive_messages, args=(reader, stop_event), daemon=True)
        receive_thread.start()

        try:
            while not stop_event.is_set():
                message = input("Bạn > ").strip()
                if stop_event.is_set():
                    break
                if not message:
                    continue
                if message.lower() == "/quit":
                    stop_event.set()
                    try:
                        send_line(client, message)
                    except OSError:
                        pass
                    break
                send_line(client, message)
        except (EOFError, KeyboardInterrupt):
            stop_event.set()
            try:
                send_line(client, "/quit")
            except OSError:
                pass

        try:
            client.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        receive_thread.join(timeout=1.0)


def main() -> None:
    if "--cli" in sys.argv:
        run_cli()
        return

    app = GroupChatClientApp()
    run_desktop_web_app(app.ui, width=1240, height=820)


if __name__ == "__main__":
    try:
        main()
    except ConnectError as exc:
        print(exc)
    except (KeyboardInterrupt, EOFError):
        print("\n[CLIENT] Đã thoát.")
    except ValueError as exc:
        print(f"[CLIENT] Lỗi dữ liệu: {exc}")
    except OSError as exc:
        code = get_error_code(exc)
        prefix = f"[Mã lỗi: {code}] " if code is not None else ""
        print(f"Lỗi mạng {prefix}: {exc}")
