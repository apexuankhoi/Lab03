"""Bài 1 - Server chat 1:1 bằng TCP (Full-duplex, Voice/Video Call, Minigames + --cli)."""

from __future__ import annotations

import socket
import sys
import threading
from typing import Any

from chat_features import Chat11Features, build_chat11_html
from ui_app import BufferedLineReader, WebUIController, get_local_ipv4_list, run_desktop_web_app

HOST = "0.0.0.0"
PORT = 5000
ENCODING = "utf-8"
MAX_LINE_BYTES = 1024 * 1024


def send_line(sock: socket.socket, text: str) -> None:
    """Gửi một thông điệp kết thúc bằng ký tự xuống dòng."""
    clean_text = text.replace("\r", " ").replace("\n", " ")
    sock.sendall((clean_text + "\n").encode(ENCODING))


def recv_line(sock: socket.socket, max_bytes: int = MAX_LINE_BYTES) -> str | None:
    """Nhận đúng một dòng. Trả về None nếu phía bên kia đã đóng kết nối."""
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


class Chat11ServerApp:
    def __init__(self) -> None:
        self.active_lock = threading.Lock()
        self.send_lock = threading.Lock()
        self.server_sock: socket.socket | None = None
        self.client_sock: socket.socket | None = None
        self.closing = False
        self.ui = WebUIController(
            build_chat11_html("server", HOST, PORT),
            on_action=self.handle_action,
            on_media=self.handle_media,
            on_shutdown=self.shutdown,
        )
        self.features = Chat11Features("server", self.ui, self._send_proto)
        self.ui.set_state(
            active_chat=False,
            peer="",
            ipv4s=get_local_ipv4_list(),
            status=f"Đang lắng nghe :{PORT}",
            pill_kind="warn",
            error="",
        )
        threading.Thread(target=self._accept_loop, daemon=True).start()

    def _send_proto(self, line: str) -> bool:
        with self.active_lock:
            sock = self.client_sock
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

    def shutdown(self) -> None:
        self.closing = True
        with self.active_lock:
            c_sock = self.client_sock
            self.client_sock = None
        for s in (c_sock, self.server_sock):
            if s is not None:
                try:
                    s.close()
                except OSError:
                    pass

    def handle_action(self, payload: dict[str, Any]) -> dict[str, Any]:
        feat_res = self.features.handle_ui_action(payload)
        if feat_res is not None:
            return feat_res

        action = payload.get("action")
        if action == "send":
            text = str(payload.get("text") or "").strip()
            if not text:
                return {"ok": False}
            if self._send_proto(text):
                self.ui.emit("msg", sender="Server (Bạn)", text=text, is_me=True)
                return {"ok": True}
            self.ui.emit("sys", text="Không gửi được tin: client đã ngắt kết nối.")
            return {"ok": False}

        if action == "kick":
            with self.active_lock:
                sock = self.client_sock
                self.client_sock = None
            if sock is not None:
                try:
                    with self.send_lock:
                        send_line(sock, "Server đã kết thúc phiên chat.")
                except OSError:
                    pass
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    sock.close()
                except OSError:
                    pass
            self.ui.emit("call_evt", event="stop")
            self.features.reset_all()
            self.ui.set_state(active_chat=False, peer="", status=f"Đang lắng nghe :{PORT}", pill_kind="warn")
            self.ui.emit("sys", text="Server đã đóng phiên chat hiện tại.")
            return {"ok": True}

        if action == "refresh_ips":
            self.ui.set_state(ipv4s=get_local_ipv4_list())
            return {"ok": True}

        return {"ok": False}

    def _accept_loop(self) -> None:
        try:
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind((HOST, PORT))
            srv.listen(4)
            self.server_sock = srv
            self.ui.set_state(
                active_chat=False,
                peer="",
                ipv4s=get_local_ipv4_list(),
                status=f"Đang lắng nghe :{PORT}",
                pill_kind="warn",
                error="",
            )
            self.ui.emit("sys", text=f"Server đang lắng nghe tại {HOST}:{PORT}.")

            while not self.closing:
                try:
                    sock, addr = srv.accept()
                except OSError:
                    break

                with self.active_lock:
                    is_busy = self.client_sock is not None
                    if not is_busy:
                        self.client_sock = sock

                if is_busy:
                    try:
                        send_line(sock, "BUSY|Server đang bận chat 1:1 với một client khác, vui lòng thử lại sau.")
                    except OSError:
                        pass
                    try:
                        sock.close()
                    except OSError:
                        pass
                    self.ui.emit("sys", text=f"Đã từ chối kết nối thứ hai từ {addr[0]}:{addr[1]} (đang bận).")
                    continue

                threading.Thread(target=self._handle_client, args=(sock, addr), daemon=True).start()
        except OSError as exc:
            code = getattr(exc, "winerror", None) or getattr(exc, "errno", None)
            prefix = f"[Mã lỗi: {code}] " if code is not None else ""
            err = f"Không khởi tạo được server {prefix}: {exc}"
            self.ui.set_state(active_chat=False, status="Lỗi khởi tạo", pill_kind="err", error=err)

    def _handle_client(self, sock: socket.socket, addr: tuple[str, int]) -> None:
        peer = f"{addr[0]}:{addr[1]}"
        self.features.reset_all()
        self.ui.set_state(active_chat=True, peer=peer, status=f"Đang chat ({peer})", pill_kind="ok", error="")
        self.ui.emit("sys", text=f"Client {peer} đã kết nối. Có thể chat, gọi Voice/Video hoặc chơi Minigame!")
        try:
            with self.send_lock:
                send_line(sock, "Kết nối thành công. Có thể nhắn tin, gọi Voice/Video hoặc chơi game!")
            reader = BufferedLineReader(sock, max_bytes=MAX_LINE_BYTES)
            while not self.closing:
                message = reader.readline(ENCODING)
                if message is None:
                    self.ui.emit("sys", text="Client đã đóng kết nối.")
                    break
                if message.strip().lower() == "/quit":
                    try:
                        with self.send_lock:
                            send_line(sock, "Tạm biệt!")
                    except OSError:
                        pass
                    self.ui.emit("sys", text="Client đã rời phiên chat (/quit).")
                    break
                if self.features.handle_incoming_proto(message):
                    continue
                self.ui.emit("msg", sender="Client", text=message, is_me=False)
        except (ConnectionError, OSError):
            if not self.closing:
                self.ui.emit("sys", text="Kết nối tới client đã bị ngắt.")
        except ValueError as exc:
            self.ui.emit("sys", text=f"Lỗi dữ liệu từ client: {exc}")
        finally:
            with self.active_lock:
                if self.client_sock is sock:
                    self.client_sock = None
            try:
                sock.close()
            except OSError:
                pass
            if not self.closing:
                self.ui.emit("call_evt", event="stop")
                self.features.reset_all()
                self.ui.set_state(active_chat=False, peer="", status=f"Đang lắng nghe :{PORT}", pill_kind="warn")


def run_cli() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind((HOST, PORT))
        server.listen(1)

        print(f"[SERVER] Đang lắng nghe tại 0.0.0.0:{PORT}")
        print(f"[SERVER] IPv4 máy chủ (nhập ở Client): {', '.join(get_local_ipv4_list())}")
        print("[SERVER] Nhấn Ctrl+C để dừng chương trình.\n")

        client_socket, client_address = server.accept()
        with client_socket:
            print(f"[SERVER] Client đã kết nối từ {client_address[0]}:{client_address[1]}")
            send_line(client_socket, "Kết nối thành công. Gõ /quit để thoát.")

            reader = BufferedLineReader(client_socket, max_bytes=MAX_LINE_BYTES)
            stop_event = threading.Event()

            def recv_loop() -> None:
                try:
                    while not stop_event.is_set():
                        message = reader.readline(ENCODING)
                        if message is None:
                            if not stop_event.is_set():
                                print("\n[SERVER] Client đã đóng kết nối. Nhấn Enter để kết thúc.")
                                stop_event.set()
                            break
                        if message.strip().lower() == "/quit":
                            send_line(client_socket, "Tạm biệt!")
                            print("\n[SERVER] Kết thúc phiên chat.")
                            stop_event.set()
                            break
                        if message.startswith(("CALL_", "AV_", "LIVE_", "GAME|")):
                            continue
                        print(f"\nClient > {message}\nServer > ", end="", flush=True)
                except (ConnectionError, OSError, ValueError):
                    stop_event.set()

            t = threading.Thread(target=recv_loop, daemon=True)
            t.start()

            try:
                while not stop_event.is_set():
                    reply = input("Server > ").strip()
                    if stop_event.is_set():
                        break
                    if not reply:
                        continue
                    send_line(client_socket, reply)
            except (EOFError, KeyboardInterrupt):
                stop_event.set()

            try:
                client_socket.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            t.join(timeout=1.0)


def main() -> None:
    if "--cli" in sys.argv:
        run_cli()
        return

    app = Chat11ServerApp()
    run_desktop_web_app(app.ui, width=1100, height=800)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n[SERVER] Đã dừng.")
    except OSError as exc:
        code = getattr(exc, "winerror", None) or getattr(exc, "errno", None)
        prefix = f"[Mã lỗi: {code}] " if code is not None else ""
        print(f"[SERVER] Lỗi khởi tạo/mạng {prefix}: {exc}")
