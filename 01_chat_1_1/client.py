"""Bài 1 - Client chat 1:1 bằng TCP (Full-duplex, Voice/Video Call, Minigames + --cli)."""

from __future__ import annotations

import socket
import sys
import threading
from typing import Any

from chat_features import Chat11Features, build_chat11_html
from ui_app import BufferedLineReader, WebUIController, run_desktop_web_app

PORT = 5000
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


def send_line(sock: socket.socket, text: str) -> None:
    clean_text = text.replace("\r", " ").replace("\n", " ")
    sock.sendall((clean_text + "\n").encode(ENCODING))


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
        raise ValueError(f"Thông điệp vượt quá giới hạn {max_bytes} byte.")

    try:
        return data.decode(ENCODING).rstrip("\r")
    except UnicodeDecodeError as exc:
        raise ValueError("Dữ liệu nhận được không phải UTF-8 hợp lệ.") from exc


class Chat11ClientApp:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.send_lock = threading.Lock()
        self.sock: socket.socket | None = None
        self.stop_event = threading.Event()
        self.connected = False
        self.connecting = False
        self.ui = WebUIController(
            build_chat11_html("client", "127.0.0.1", PORT),
            on_action=self.handle_action,
            on_media=self.handle_media,
            on_shutdown=self.close_socket,
        )
        self.features = Chat11Features("client", self.ui, self._send_proto)
        self.ui.set_state(active_chat=False, connecting=False, status="Chưa kết nối", pill_kind="", error="")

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

    def handle_media(self, payload: dict[str, Any]) -> None:
        self.features.handle_ui_media(payload)

    def close_socket(self) -> None:
        self.stop_event.set()
        with self.lock:
            sock = self.sock
            self.sock = None
            self.connected = False
            self.connecting = False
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
        feat_res = self.features.handle_ui_action(payload)
        if feat_res is not None:
            return feat_res

        action = payload.get("action")
        if action == "connect":
            if self.connected or self.connecting:
                return {"ok": False}
            host = str(payload.get("host") or "127.0.0.1").strip() or "127.0.0.1"
            try:
                port = int(str(payload.get("port", "")).strip())
            except ValueError:
                err = f"Port '{payload.get('port')}' không hợp lệ. Hãy nhập số nguyên 1-65535."
                self.ui.set_state(status="Port không hợp lệ", pill_kind="err", error=err)
                return {"ok": False, "error": err}

            self.connecting = True
            self.stop_event.clear()
            self.ui.set_state(
                connecting=True,
                active_chat=False,
                status=f"Đang kết nối {host}:{port}...",
                pill_kind="warn",
                error="",
                local_ep="",
                remote_ep="",
            )
            threading.Thread(target=self._connect_and_recv, args=(host, port), daemon=True).start()
            return {"ok": True}

        if action == "send":
            text = str(payload.get("text") or "").strip()
            if not text:
                return {"ok": False}
            if self._send_proto(text):
                self.ui.emit("msg", sender="Bạn", text=text, is_me=True)
                return {"ok": True}
            self._on_disconnect("Mất kết nối khi gửi tin nhắn.")
            return {"ok": False}

        if action == "quit":
            self.stop_event.set()
            self._send_proto("/quit")
            self.ui.emit("call_evt", event="stop")
            self.ui.emit("sys", text="Bạn đã rời phiên chat (/quit).")
            self.close_socket()
            self.features.reset_all()
            self.ui.set_state(active_chat=False, connecting=False, status="Đã thoát phiên chat", pill_kind="", local_ep="", remote_ep="")
            return {"ok": True}

        return {"ok": False}

    def _connect_and_recv(self, host: str, port: int) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            connect_to_server(sock, host, port)
            reader = BufferedLineReader(sock, max_bytes=MAX_LINE_BYTES)
            welcome = reader.readline(ENCODING)
            if welcome is None:
                sock.close()
                self._fail_connect("Server đã đóng kết nối ngay sau khi bắt tay.")
                return
            if welcome.startswith("BUSY|"):
                sock.close()
                self._fail_connect(welcome.split("|", 1)[1])
                return

            local_ep = f"{sock.getsockname()[0]}:{sock.getsockname()[1]}"
            remote_ep = f"{sock.getpeername()[0]}:{sock.getpeername()[1]}"
            with self.lock:
                self.sock = sock
                self.connecting = False
                self.connected = True

            self.features.reset_all()
            self.ui.set_state(
                connecting=False,
                active_chat=True,
                status="Đã kết nối",
                pill_kind="ok",
                error="",
                local_ep=local_ep,
                remote_ep=remote_ep,
            )
            self.ui.emit("msg", sender="Server", text=welcome, is_me=False)

            while not self.stop_event.is_set():
                msg = reader.readline(ENCODING)
                if msg is None:
                    if not self.stop_event.is_set():
                        self._on_disconnect("Server đã kết thúc phiên chat.")
                    break
                if self.features.handle_incoming_proto(msg):
                    continue
                self.ui.emit("msg", sender="Server", text=msg, is_me=False)
        except ConnectError as exc:
            sock.close()
            self._fail_connect(str(exc))
        except ValueError as exc:
            sock.close()
            if not self.connected:
                self._fail_connect(f"Lỗi dữ liệu bắt tay: {exc}")
            elif not self.stop_event.is_set():
                self._on_disconnect(f"Lỗi dữ liệu từ server: {exc}")
        except OSError as exc:
            sock.close()
            code = get_error_code(exc)
            prefix = f"[Mã lỗi: {code}] " if code is not None else ""
            if not self.connected:
                self._fail_connect(f"Lỗi bắt tay kết nối {prefix}: {exc}")
            elif not self.stop_event.is_set():
                self._on_disconnect(f"Mất kết nối {prefix}: {exc}")

    def _fail_connect(self, err_msg: str) -> None:
        with self.lock:
            self.connecting = False
            self.connected = False
            self.sock = None
        self.ui.set_state(
            connecting=False,
            active_chat=False,
            status="Kết nối thất bại",
            pill_kind="err",
            error=err_msg,
            local_ep="",
            remote_ep="",
        )
        self.ui.emit("sys", text="Kết nối thất bại — xem chi tiết ở thẻ báo lỗi.")

    def _on_disconnect(self, reason: str) -> None:
        self.close_socket()
        self.ui.emit("call_evt", event="stop")
        self.features.reset_all()
        self.ui.set_state(
            connecting=False,
            active_chat=False,
            status="Đã ngắt kết nối",
            pill_kind="err",
            local_ep="",
            remote_ep="",
        )
        self.ui.emit("sys", text=reason)


def run_cli() -> None:
    server_ip = input("Nhập IPv4 của server [127.0.0.1]: ").strip() or "127.0.0.1"

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
        print(f"[CLIENT] Đang kết nối tới {server_ip}:{PORT} ...")
        connect_to_server(client, server_ip, PORT)

        reader = BufferedLineReader(client, max_bytes=MAX_LINE_BYTES)
        welcome = reader.readline(ENCODING)
        if welcome is None:
            print("[CLIENT] Server đã đóng kết nối ngay sau khi bắt tay.")
            return
        if welcome.startswith("BUSY|"):
            print(f"[SERVER] {welcome.split('|', 1)[1]}")
            return
        print(f"[SERVER] {welcome}")

        print(f"[CLIENT] Local endpoint : {client.getsockname()[0]}:{client.getsockname()[1]}")
        print(f"[CLIENT] Remote endpoint: {client.getpeername()[0]}:{client.getpeername()[1]}\n")

        stop_event = threading.Event()

        def recv_loop() -> None:
            try:
                while not stop_event.is_set():
                    msg = reader.readline(ENCODING)
                    if msg is None:
                        if not stop_event.is_set():
                            print("\n[CLIENT] Server đã đóng kết nối. Nhấn Enter để thoát.")
                            stop_event.set()
                        break
                    if msg.startswith(("CALL_", "AV_", "LIVE_", "GAME|")):
                        continue
                    print(f"\nServer > {msg}\nBạn > ", end="", flush=True)
            except (OSError, ValueError):
                stop_event.set()

        t = threading.Thread(target=recv_loop, daemon=True)
        t.start()

        try:
            while not stop_event.is_set():
                message = input("Bạn > ").strip()
                if stop_event.is_set():
                    break
                if not message:
                    continue
                if message.lower() == "/quit":
                    stop_event.set()
                    send_line(client, message)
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
        t.join(timeout=1.0)


def main() -> None:
    if "--cli" in sys.argv:
        run_cli()
        return

    app = Chat11ClientApp()
    run_desktop_web_app(app.ui, width=1100, height=800)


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
