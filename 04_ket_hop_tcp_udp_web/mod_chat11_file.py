# -*- coding: utf-8 -*-
"""Phân hệ Lab Buổi 2 (Bài 1 & Bài 2 + Nâng cao A & B):
1. Chat 1:1 TCP Full-duplex:
   - Hiển thị rõ Local Endpoint & Remote Endpoint (Checkpoint Base 3).
   - Hỗ trợ lệnh /count (đếm thông điệp dữ liệu, không tính lệnh điều khiển), /help, /quit (Nâng cao A).
   - Tương thích giao thức dòng \\n với `01_chat_1_1` gốc.
2. Truyền File TCP:
   - Giao thức `<tên_tệp>|<số_byte>\\n` + dữ liệu nhị phân + xác nhận `OK|<tên_tệp>|<số_byte>\\n`.
   - Client tự động phân tích xác nhận và kết luận `KHỚP` hoặc `KHÔNG KHỚP` (Nâng cao B).
   - Server có chế độ giả lập báo sai số byte 1 lần (không làm hỏng tệp thật) để kiểm chứng nhánh cảnh báo.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from core_ui import (
    ENCODING,
    BufferedLineReader,
    UnifiedHub,
    enable_tcp_nodelay,
    format_connect_error,
    format_endpoint,
    local_ip_hint,
    safe_close,
    send_line,
)

FILE_BUFFER_SIZE = 64 * 1024
INVALID_FILENAME_CHARS = set('<>:"/\\|?*')
WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


class Chat11Module:
    """Bài 1 (Buổi 2): Chat 1:1 TCP có đầy đủ cả phía Server & Client + Nâng cao A (/count, /help)."""

    def __init__(self, hub: UnifiedHub) -> None:
        self.hub = hub
        self.lock = threading.Lock()

        # Server side
        self.srv_listen_sock: socket.socket | None = None
        self.srv_peer_sock: socket.socket | None = None
        self.srv_stop = threading.Event()
        self.srv_send_lock = threading.Lock()
        self.srv_port = 5000
        self.srv_listening = False
        self.srv_local_ep = "—"
        self.srv_remote_ep = "—"
        self.srv_data_count = 0

        # Client side
        self.cli_sock: socket.socket | None = None
        self.cli_stop = threading.Event()
        self.cli_send_lock = threading.Lock()
        self.cli_connected = False
        self.cli_local_ep = "—"
        self.cli_remote_ep = "—"

        self._sync_state()

    def _sync_state(self, error: str = "") -> None:
        self.hub.update_state(
            "b2_chat11",
            srv_listening=self.srv_listening,
            srv_has_peer=self.srv_peer_sock is not None,
            srv_port=self.srv_port,
            srv_local_ep=self.srv_local_ep,
            srv_remote_ep=self.srv_remote_ep,
            srv_data_count=self.srv_data_count,
            cli_connected=self.cli_connected,
            cli_local_ep=self.cli_local_ep,
            cli_remote_ep=self.cli_remote_ep,
            error=error,
        )

    # ---------------- SERVER 1:1 ----------------
    def start_server(self, port: int = 5000) -> None:
        if not (1 <= port <= 65535):
            raise ValueError("Port phải nằm trong khoảng 1–65535.")
        self.stop_server()
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("0.0.0.0", port))
        srv.listen(4)
        srv.settimeout(0.7)
        enable_tcp_nodelay(srv)

        self.srv_stop = threading.Event()
        self.srv_listen_sock = srv
        self.srv_port = port
        self.srv_listening = True
        self.srv_local_ep = f"0.0.0.0:{port} (LAN {local_ip_hint()}:{port})"
        self.srv_remote_ep = "—"
        self.srv_data_count = 0
        self.hub.add_log("CHAT11", f"[SERVER 1:1] Đang LISTEN tại 0.0.0.0:{port}")
        self.hub.emit_event("b2_chat11", "srv_sys", text=f"Server đang lắng nghe tại 0.0.0.0:{port}.")
        self._sync_state()
        threading.Thread(target=self._accept_loop, args=(srv, self.srv_stop), daemon=True).start()

    def stop_server(self) -> None:
        self.srv_stop.set()
        with self.lock:
            p_sock = self.srv_peer_sock
            l_sock = self.srv_listen_sock
            self.srv_peer_sock = None
            self.srv_listen_sock = None
            was = self.srv_listening
            self.srv_listening = False
            self.srv_local_ep = "—"
            self.srv_remote_ep = "—"
        safe_close(p_sock)
        safe_close(l_sock)
        if was:
            self.hub.add_log("CHAT11", "[SERVER 1:1] Đã dừng server.")
            self.hub.emit_event("b2_chat11", "srv_sys", text="Đã dừng Server Chat 1:1.")
        self._sync_state()

    def _accept_loop(self, srv: socket.socket, stop_ev: threading.Event) -> None:
        try:
            while not stop_ev.is_set():
                try:
                    conn, addr = srv.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break

                enable_tcp_nodelay(conn)
                with self.lock:
                    busy = self.srv_peer_sock is not None
                    if not busy:
                        self.srv_peer_sock = conn
                        self.srv_data_count = 0
                        try:
                            self.srv_local_ep = format_endpoint(conn.getsockname())
                        except OSError:
                            self.srv_local_ep = f"0.0.0.0:{self.srv_port}"
                        self.srv_remote_ep = format_endpoint(addr)

                if busy:
                    try:
                        send_line(conn, "BUSY|Server đang bận chat 1:1 với một client khác.")
                    except OSError:
                        pass
                    safe_close(conn)
                    self.hub.add_log(
                        "CHAT11", f"[SERVER 1:1] Từ chối kết nối thứ 2 từ {addr[0]}:{addr[1]} (đang bận)."
                    )
                    continue

                self._sync_state()
                threading.Thread(
                    target=self._handle_server_peer, args=(conn, addr, stop_ev), daemon=True
                ).start()
        finally:
            if self.srv_listen_sock is srv:
                self.srv_listening = False
                self._sync_state()

    def _handle_server_peer(
        self, conn: socket.socket, addr: tuple[str, int], stop_ev: threading.Event
    ) -> None:
        peer = f"{addr[0]}:{addr[1]}"
        self.hub.add_log(
            "CHAT11",
            f"[SERVER 1:1] ACCEPT kết nối từ {peer} (Local {self.srv_local_ep} ↔ Remote {peer})",
        )
        self.hub.emit_event(
            "b2_chat11",
            "srv_sys",
            text=f"Client {peer} đã kết nối. Hỗ trợ lệnh /count, /help, /quit.",
        )
        try:
            with self.srv_send_lock:
                send_line(
                    conn,
                    "Kết nối thành công! Gõ tin nhắn hoặc thử /help, /count, /quit.",
                )
            reader = BufferedLineReader(conn)
            while not stop_ev.is_set():
                raw = reader.readline(ENCODING)
                if raw is None:
                    self.hub.emit_event("b2_chat11", "srv_sys", text=f"Client {peer} đã đóng kết nối.")
                    break

                cmd = raw.strip().lower()
                if cmd == "/quit":
                    with self.srv_send_lock:
                        try:
                            send_line(conn, "Tạm biệt!")
                        except OSError:
                            pass
                    self.hub.add_log("CHAT11", f"[SERVER 1:1] Client {peer} gửi /quit (không tính vào bộ đếm).")
                    self.hub.emit_event("b2_chat11", "srv_sys", text="Client đã rời phiên (/quit).")
                    break

                if cmd == "/help":
                    help_reply = (
                        "[SERVER] Các lệnh hỗ trợ: /count (xem số tin dữ liệu đã nhận), "
                        "/help (xem danh sách lệnh), /quit (rời phiên chat)."
                    )
                    with self.srv_send_lock:
                        send_line(conn, help_reply)
                    self.hub.add_log(
                        "CHAT11",
                        f"[SERVER 1:1] Xử lý lệnh /help từ {peer} (bộ đếm giữ nguyên = {self.srv_data_count}).",
                    )
                    self.hub.emit_event(
                        "b2_chat11",
                        "srv_sys",
                        text=f"Client gọi /help → Đã trả hướng dẫn (bộ đếm = {self.srv_data_count}).",
                    )
                    continue

                if cmd == "/count":
                    count_reply = f"[SERVER] Số thông điệp dữ liệu đã nhận trong phiên: {self.srv_data_count}"
                    with self.srv_send_lock:
                        send_line(conn, count_reply)
                    self.hub.add_log(
                        "CHAT11",
                        f"[SERVER 1:1] Xử lý lệnh /count từ {peer} → trả về {self.srv_data_count}.",
                    )
                    self.hub.emit_event(
                        "b2_chat11",
                        "srv_sys",
                        text=f"Client gọi /count → Đã trả {self.srv_data_count} tin dữ liệu.",
                    )
                    continue

                if raw.startswith(("CALL_", "GAME|", "AV_", "LIVE_")):
                    continue

                self.srv_data_count += 1
                self.hub.add_log(
                    "CHAT11",
                    f"[SERVER 1:1] Tin dữ liệu #{self.srv_data_count} từ {peer}: {raw}",
                )
                self.hub.emit_event(
                    "b2_chat11",
                    "srv_msg",
                    sender=f"Client ({peer})",
                    text=raw,
                    is_me=False,
                )
                self._sync_state()
        except OSError:
            if not stop_ev.is_set():
                self.hub.emit_event("b2_chat11", "srv_sys", text="Kết nối với Client bị ngắt.")
        finally:
            with self.lock:
                if self.srv_peer_sock is conn:
                    self.srv_peer_sock = None
                    self.srv_remote_ep = "—"
                    self.srv_local_ep = f"0.0.0.0:{self.srv_port} (LAN {local_ip_hint()}:{self.srv_port})"
            safe_close(conn)
            self._sync_state()

    def server_send(self, text: str) -> None:
        text = text.strip()
        if not text:
            raise ValueError("Nội dung tin nhắn trống.")
        with self.lock:
            conn = self.srv_peer_sock
        if conn is None:
            raise RuntimeError("Chưa có Client nào đang kết nối tới Server 1:1.")
        with self.srv_send_lock:
            send_line(conn, text)
        self.hub.add_log("CHAT11", f"[SERVER 1:1] Gửi cho Client → {text}")
        self.hub.emit_event("b2_chat11", "srv_msg", sender="Server (Bạn)", text=text, is_me=True)

    def server_kick(self) -> None:
        with self.lock:
            conn = self.srv_peer_sock
            self.srv_peer_sock = None
            self.srv_remote_ep = "—"
        if conn is not None:
            try:
                with self.srv_send_lock:
                    send_line(conn, "Server đã kết thúc phiên chat.")
            except OSError:
                pass
            safe_close(conn)
            self.hub.emit_event("b2_chat11", "srv_sys", text="Đã ngắt kết nối Client hiện tại.")
        self._sync_state()

    # ---------------- CLIENT 1:1 ----------------
    def client_connect(self, host: str, port: int) -> None:
        host = (host or "").strip() or "127.0.0.1"
        if not (1 <= port <= 65535):
            raise ValueError(f"Port không hợp lệ ({port}).")
        self.client_disconnect(quiet=True)

        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(6.0)
        try:
            sock.connect((host, port))
        except OSError as exc:
            safe_close(sock)
            err = format_connect_error(exc, host, port, 6.0)
            self.hub.add_log("CHAT11", f"[CLIENT 1:1] LỖI KẾT NỐI: {err}")
            self._sync_state(error=err)
            raise RuntimeError(err) from exc

        sock.settimeout(None)
        enable_tcp_nodelay(sock)
        local_ep = format_endpoint(sock.getsockname())
        remote_ep = format_endpoint(sock.getpeername())

        stop_ev = threading.Event()
        with self.lock:
            self.cli_sock = sock
            self.cli_stop = stop_ev
            self.cli_connected = True
            self.cli_local_ep = local_ep
            self.cli_remote_ep = remote_ep

        self.hub.add_log(
            "CHAT11",
            f"[CLIENT 1:1] Đã kết nối! Local endpoint = {local_ep} → Remote endpoint = {remote_ep}",
        )
        self.hub.emit_event(
            "b2_chat11",
            "cli_sys",
            text=f"Local: {local_ep} → Remote: {remote_ep}",
        )
        self._sync_state(error="")
        threading.Thread(
            target=self._client_recv_loop, args=(sock, stop_ev), daemon=True
        ).start()

    def _client_recv_loop(self, sock: socket.socket, stop_ev: threading.Event) -> None:
        reader = BufferedLineReader(sock)
        try:
            first = reader.readline(ENCODING)
            if first is None:
                return
            if first.startswith("BUSY|"):
                msg = first.split("|", 1)[1]
                self.hub.emit_event("b2_chat11", "cli_sys", text=f"Server bận: {msg}")
                self._sync_state(error=msg)
                return
            self.hub.emit_event("b2_chat11", "cli_sys", text=first)

            while not stop_ev.is_set():
                line = reader.readline(ENCODING)
                if line is None:
                    if not stop_ev.is_set():
                        self.hub.emit_event("b2_chat11", "cli_sys", text="Server đã đóng kết nối.")
                    break
                if line.startswith(("CALL_", "GAME|", "AV_", "LIVE_")):
                    continue
                self.hub.add_log("CHAT11", f"[CLIENT 1:1] Nhận ← {line}")
                self.hub.emit_event("b2_chat11", "cli_msg", sender="Server", text=line, is_me=False)
        except OSError:
            if not stop_ev.is_set():
                self.hub.emit_event("b2_chat11", "cli_sys", text="Mất kết nối tới Server.")
        finally:
            with self.lock:
                if self.cli_sock is sock:
                    self.cli_sock = None
                    self.cli_connected = False
                    self.cli_local_ep = "—"
                    self.cli_remote_ep = "—"
            safe_close(sock)
            self._sync_state()

    def client_send(self, text: str) -> None:
        text = text.strip()
        if not text:
            raise ValueError("Nội dung tin nhắn trống.")
        with self.lock:
            sock = self.cli_sock
        if sock is None:
            raise RuntimeError("Client chưa kết nối tới Server 1:1.")

        with self.cli_send_lock:
            send_line(sock, text)
        self.hub.add_log("CHAT11", f"[CLIENT 1:1] Gửi → {text}")
        self.hub.emit_event("b2_chat11", "cli_msg", sender="Client (Bạn)", text=text, is_me=True)
        if text.lower() == "/quit":
            time.sleep(0.08)
            self.client_disconnect(quiet=True)

    def client_disconnect(self, quiet: bool = False) -> None:
        with self.lock:
            sock = self.cli_sock
            stop_ev = self.cli_stop
            was = self.cli_connected
            self.cli_sock = None
            self.cli_connected = False
            self.cli_local_ep = "—"
            self.cli_remote_ep = "—"
        stop_ev.set()
        if sock is not None:
            try:
                with self.cli_send_lock:
                    send_line(sock, "/quit")
            except OSError:
                pass
            safe_close(sock)
        if was and not quiet:
            self.hub.add_log("CHAT11", "[CLIENT 1:1] Đã đóng kết nối Client.")
            self.hub.emit_event("b2_chat11", "cli_sys", text="Đã rời phiên chat.")
        self._sync_state()


class FileTransferModule:
    """Bài 2 (Buổi 2): Truyền Tệp TCP + Nâng cao B (Đối chiếu số byte KHỚP / KHÔNG KHỚP)."""

    def __init__(self, hub: UnifiedHub, base_dir: Path) -> None:
        self.hub = hub
        self.base_dir = base_dir
        self.save_dir = base_dir / "received_files"
        self.save_dir.mkdir(parents=True, exist_ok=True)

        self.lock = threading.Lock()
        self.srv_sock: socket.socket | None = None
        self.srv_stop = threading.Event()
        self.srv_listening = False
        self.srv_port = 5003
        self.simulate_wrong_ack_once = False
        self.received_files: list[dict[str, Any]] = []
        self.total_rx_bytes = 0

        self.sending = False
        self.tx_history: list[dict[str, Any]] = []
        self._sync_state()

    def _sync_state(self, **extra: Any) -> None:
        state = {
            "srv_listening": self.srv_listening,
            "srv_port": self.srv_port,
            "save_dir": str(self.save_dir),
            "simulate_wrong_ack_once": self.simulate_wrong_ack_once,
            "received_files": list(self.received_files[-30:]),
            "total_rx_bytes": self.total_rx_bytes,
            "sending": self.sending,
            "tx_history": list(self.tx_history[-20:]),
            "sample_ascii": str(self.base_dir / "sample.txt"),
            "sample_utf8": str(self.base_dir / "sample_tieng_viet.txt"),
        }
        state.update(extra)
        self.hub.update_state("b2_file", **state)

    def set_simulate_wrong_ack(self, enabled: bool) -> None:
        self.simulate_wrong_ack_once = bool(enabled)
        if self.simulate_wrong_ack_once:
            self.hub.add_log(
                "FILE",
                "[NC_B] Đã BẬT chế độ giả lập Server báo sai số byte ở lượt nhận kế tiếp (tệp lưu thật vẫn nguyên vẹn).",
            )
        else:
            self.hub.add_log("FILE", "[NC_B] Đã TẮT chế độ giả lập báo sai số byte.")
        self._sync_state()

    def start_server(self, port: int = 5003) -> None:
        if not (1 <= port <= 65535):
            raise ValueError("Port phải nằm trong khoảng 1–65535.")
        self.stop_server()
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("0.0.0.0", port))
        srv.listen(8)
        srv.settimeout(0.7)

        self.srv_stop = threading.Event()
        self.srv_sock = srv
        self.srv_port = port
        self.srv_listening = True
        self.hub.add_log("FILE", f"[FILE SERVER] Đang LISTEN tại 0.0.0.0:{port} → Lưu vào {self.save_dir}")
        self._sync_state()
        threading.Thread(target=self._accept_loop, args=(srv, self.srv_stop), daemon=True).start()

    def stop_server(self) -> None:
        self.srv_stop.set()
        sock = self.srv_sock
        was = self.srv_listening
        self.srv_sock = None
        self.srv_listening = False
        safe_close(sock)
        if was:
            self.hub.add_log("FILE", "[FILE SERVER] Đã dừng Server nhận tệp.")
        self._sync_state()

    def _accept_loop(self, srv: socket.socket, stop_ev: threading.Event) -> None:
        try:
            while not stop_ev.is_set():
                try:
                    conn, addr = srv.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break
                conn.settimeout(30.0)
                enable_tcp_nodelay(conn)
                threading.Thread(
                    target=self._handle_file_conn, args=(conn, addr), daemon=True
                ).start()
        finally:
            if self.srv_sock is srv:
                self.srv_listening = False
                self._sync_state()

    def _sanitize_filename(self, filename: str) -> str:
        safe_name = filename.replace("\\", "/").rsplit("/", 1)[-1].strip()
        if not safe_name or safe_name in {".", ".."} or safe_name.endswith((".", " ")):
            raise ValueError("Tên tệp không hợp lệ.")
        if any(ord(ch) < 32 or ch in INVALID_FILENAME_CHARS for ch in safe_name):
            raise ValueError("Tên tệp chứa ký tự không hợp lệ.")
        if Path(safe_name).stem.upper() in WINDOWS_RESERVED_NAMES:
            raise ValueError("Tên tệp trùng tên thiết bị hệ thống.")
        return safe_name

    def _choose_output_path(self, filename: str) -> Path:
        safe_name = self._sanitize_filename(filename)
        output = self.save_dir / safe_name
        if not output.exists():
            return output
        stem, suffix = output.stem, output.suffix
        idx = 1
        while True:
            cand = self.save_dir / f"{stem}_{idx}{suffix}"
            if not cand.exists():
                return cand
            idx += 1

    def _handle_file_conn(self, conn: socket.socket, addr: tuple[str, int]) -> None:
        peer = f"{addr[0]}:{addr[1]}"
        temp_path: Path | None = None
        try:
            with conn:
                # Đọc header 1 dòng: <tên_tệp>|<số_byte>\n (không đọc lố sang phần binary!)
                hdr_buf = bytearray()
                while len(hdr_buf) < 4096:
                    b = conn.recv(1)
                    if not b:
                        raise ConnectionError("Client đóng kết nối trước khi gửi đủ header.")
                    if b == b"\n":
                        break
                    hdr_buf.extend(b)
                else:
                    raise ValueError("Header vượt quá 4096 byte.")

                header = hdr_buf.decode(ENCODING).rstrip("\r")
                try:
                    raw_name, size_str = header.rsplit("|", 1)
                    expected_size = int(size_str)
                    if expected_size < 0:
                        raise ValueError
                except ValueError as exc:
                    send_line(conn, "ERROR|Header phải có dạng <ten_file>|<so_byte>.")
                    raise ValueError("Sai định dạng header.") from exc

                out_path = self._choose_output_path(raw_name)
                self.hub.add_log(
                    "FILE", f"[FILE SERVER] Đang nhận '{out_path.name}' ({expected_size:,} byte) từ {peer}"
                )

                remaining = expected_size
                received = 0
                with tempfile.NamedTemporaryFile(
                    mode="wb",
                    dir=self.save_dir,
                    prefix=".part_",
                    suffix=".tmp",
                    delete=False,
                ) as tmp:
                    temp_path = Path(tmp.name)
                    while remaining > 0:
                        chunk = conn.recv(min(FILE_BUFFER_SIZE, remaining))
                        if not chunk:
                            raise ConnectionError("Client ngắt kết nối khi chưa gửi đủ số byte.")
                        tmp.write(chunk)
                        received += len(chunk)
                        remaining -= len(chunk)

                temp_path.replace(out_path)
                temp_path = None

                # Kiểm tra chế độ giả lập báo sai số byte 1 lần (Nâng cao B)
                reported_bytes = received
                tampered_ack = False
                with self.lock:
                    if self.simulate_wrong_ack_once:
                        self.simulate_wrong_ack_once = False
                        tampered_ack = True
                        reported_bytes = received + 17 if received >= 0 else 1
                    self.total_rx_bytes += received
                    self.received_files.append(
                        {
                            "name": out_path.name,
                            "bytes": received,
                            "reported_bytes": reported_bytes,
                            "tampered": tampered_ack,
                            "peer": peer,
                            "time": time.strftime("%H:%M:%S"),
                        }
                    )

                if tampered_ack:
                    self.hub.add_log(
                        "FILE",
                        f"[NC_B GIẢ LẬP SAI] Đã lưu nguyên vẹn '{out_path.name}' ({received:,} byte), "
                        f"nhưng cố ý trả lời OK|{out_path.name}|{reported_bytes} để kiểm tra Client!",
                    )
                else:
                    self.hub.add_log(
                        "FILE",
                        f"[FILE SERVER] Lưu thành công '{out_path.name}' ({received:,} byte) → Gửi OK|{out_path.name}|{reported_bytes}",
                    )

                send_line(conn, f"OK|{out_path.name}|{reported_bytes}")
                self._sync_state()
        except Exception as exc:
            self.hub.add_log("FILE", f"[FILE SERVER LỖI] {peer}: {exc}")
            try:
                send_line(conn, f"ERROR|{exc}")
            except OSError:
                pass
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)

    # ---------------- CLIENT GỬI TỆP ----------------
    def send_file_from_bytes(self, host: str, port: int, filename: str, data: bytes) -> dict[str, Any]:
        safe_name = filename.replace("\\", "/").rsplit("/", 1)[-1].strip() or "uploaded.bin"
        tmp_dir = Path(tempfile.mkdtemp(prefix="lab_upload_"))
        tmp_file = tmp_dir / safe_name
        tmp_file.write_bytes(data)
        return self.send_file_from_path(host, port, str(tmp_file), cleanup_dir=tmp_dir)

    def send_file_from_path(
        self, host: str, port: int, file_text: str, cleanup_dir: Path | None = None
    ) -> dict[str, Any]:
        host = (host or "").strip() or "127.0.0.1"
        if not (1 <= port <= 65535):
            if cleanup_dir:
                self._rm_tree(cleanup_dir)
            raise ValueError("Port phải nằm trong khoảng 1–65535.")

        cleaned = file_text.strip().strip('"').strip("'")
        fpath = Path(cleaned).expanduser()
        if not fpath.is_file():
            if cleanup_dir:
                self._rm_tree(cleanup_dir)
            raise FileNotFoundError(f"Không tìm thấy tệp: {fpath}")

        with self.lock:
            if self.sending:
                if cleanup_dir:
                    self._rm_tree(cleanup_dir)
                raise RuntimeError("Đang có một tiến trình gửi tệp khác chạy.")
            self.sending = True

        self._sync_state(tx_pct=0, tx_status=f"Đang kết nối {host}:{port}...", last_result=None)
        threading.Thread(
            target=self._send_worker,
            args=(host, port, fpath, cleanup_dir),
            daemon=True,
        ).start()
        return {"ok": True}

    @staticmethod
    def _rm_tree(path: Path) -> None:
        try:
            for p in path.iterdir():
                p.unlink(missing_ok=True)
            path.rmdir()
        except OSError:
            pass

    def _send_worker(
        self, host: str, port: int, fpath: Path, cleanup_dir: Path | None
    ) -> None:
        try:
            with fpath.open("rb") as f_in:
                file_size = os.fstat(f_in.fileno()).st_size
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.settimeout(8.0)
                try:
                    sock.connect((host, port))
                except OSError as exc:
                    safe_close(sock)
                    raise RuntimeError(format_connect_error(exc, host, port, 8.0)) from exc

                with sock:
                    sock.settimeout(30.0)
                    enable_tcp_nodelay(sock)
                    local_ep = format_endpoint(sock.getsockname())
                    header = f"{fpath.name}|{file_size}"
                    self.hub.add_log(
                        "FILE",
                        f"[FILE CLIENT] Kết nối {local_ep} → {host}:{port}. Gửi header: {header}",
                    )
                    send_line(sock, header)

                    sent = 0
                    t0 = time.monotonic()
                    while True:
                        chunk = f_in.read(FILE_BUFFER_SIZE)
                        if not chunk:
                            break
                        sock.sendall(chunk)
                        sent += len(chunk)
                        pct = 100.0 if file_size == 0 else min(100.0, (sent / file_size) * 100.0)
                        elapsed = max(0.001, time.monotonic() - t0)
                        self._sync_state(
                            tx_pct=round(pct, 1),
                            tx_speed_kb=round((sent / elapsed) / 1024.0, 1),
                            tx_status=f"Đang truyền {sent:,}/{file_size:,} byte...",
                        )

                    # Đọc dòng phản hồi OK|tên_tệp|số_byte
                    resp_buf = bytearray()
                    while len(resp_buf) < 4096:
                        b = sock.recv(1)
                        if not b or b == b"\n":
                            break
                        resp_buf.extend(b)
                    response = resp_buf.decode(ENCODING, errors="replace").rstrip("\r")

                if not response:
                    raise RuntimeError("Server đóng kết nối trước khi gửi dòng xác nhận.")
                if response.startswith("ERROR|"):
                    raise RuntimeError(f"Server từ chối: {response.split('|', 1)[1]}")

                # Phân tích OK|tên_tệp|số_byte theo đúng yêu cầu Nâng cao B
                parts = response.split("|")
                if len(parts) == 3 and parts[0] == "OK":
                    srv_filename = parts[1]
                    reported_bytes = int(parts[2])
                    matched = reported_bytes == file_size
                    verdict = "KHỚP" if matched else "KHÔNG KHỚP"
                else:
                    srv_filename = fpath.name
                    reported_bytes = -1
                    matched = False
                    verdict = "KHÔNG KHỚP (Phản hồi lạ)"

                record = {
                    "time": time.strftime("%H:%M:%S"),
                    "client_file": fpath.name,
                    "server_file": srv_filename,
                    "file_size": file_size,
                    "reported_bytes": reported_bytes,
                    "matched": matched,
                    "verdict": verdict,
                    "raw_response": response,
                    "target": f"{host}:{port}",
                }
                with self.lock:
                    self.sending = False
                    self.tx_history.append(record)

                self.hub.add_log(
                    "FILE",
                    f"[FILE CLIENT] Phản hồi '{response}' | Gửi={file_size:,}B vs Server báo={reported_bytes:,}B → Kết luận: {verdict}",
                )
                self._sync_state(
                    tx_pct=100.0,
                    tx_status=f"Hoàn tất · {verdict}",
                    last_result={"ok": True, **record},
                )
        except Exception as exc:
            with self.lock:
                self.sending = False
            self.hub.add_log("FILE", f"[FILE CLIENT LỖI] {exc}")
            self._sync_state(
                tx_pct=0.0,
                tx_status="Truyền tệp thất bại",
                last_result={"ok": False, "error": str(exc)},
            )
        finally:
            if cleanup_dir:
                self._rm_tree(cleanup_dir)

    def open_received_folder(self) -> None:
        self.save_dir.mkdir(parents=True, exist_ok=True)
        if sys.platform.startswith("win"):
            os.startfile(str(self.save_dir))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(self.save_dir)])
        else:
            subprocess.Popen(["xdg-open", str(self.save_dir)])
