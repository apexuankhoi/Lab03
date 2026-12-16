"""Bài 3 - Server phòng chat nhiều người bằng TCP + threading (Web UI, Voice/Video Nhóm, Minigames + --cli).

Protocol:
- Server gửi NAME?
- Client trả username
- Server trả OK|... hoặc ERROR|...
- Server đồng bộ danh sách online qua dòng USERS|ten1,ten2,...
- Tin nhắn thường broadcast [ten] noi_dung; tin riêng qua /dm <ten>|<noi_dung>
- Voice/Video phòng qua CALL_JOIN/CALL_LEAVE/CALL_USERS/AV_AUD/AV_VID; Minigames qua GAME|... & GSTATE|...
- /quit để rời phòng.
"""

from __future__ import annotations

import socket
import sys
import threading
from typing import Any

from group_features import RoomCoordinator, build_group_html
from ui_app import BufferedLineReader, WebUIController, get_local_ipv4_list, run_desktop_web_app

HOST = "0.0.0.0"
PORT = 5002
ENCODING = "utf-8"
MAX_CLIENTS = 20
MAX_LINE_BYTES = 1024 * 1024
LOGIN_TIMEOUT = 15.0

clients: dict[socket.socket, str] = {}
client_addrs: dict[socket.socket, str] = {}
client_locks: dict[socket.socket, threading.Lock] = {}
ready_clients: set[socket.socket] = set()
clients_lock = threading.Lock()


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
        raise ValueError("Tin nhắn quá dài.")

    try:
        return data.decode(ENCODING).rstrip("\r")
    except UnicodeDecodeError as exc:
        raise ValueError("Dữ liệu nhận được không phải UTF-8 hợp lệ.") from exc


def snapshot_members() -> list[dict[str, str]]:
    with clients_lock:
        return [
            {"name": clients[sock], "addr": client_addrs.get(sock, "")}
            for sock in ready_clients
            if sock in clients
        ]


def build_users_line() -> str:
    names = [m["name"] for m in snapshot_members()]
    return "USERS|" + ",".join(names)


def send_to_client(sock: socket.socket, text: str, on_event=None, coordinator: RoomCoordinator | None = None) -> bool:
    with clients_lock:
        sock_lock = client_locks.get(sock)
    if sock_lock is None:
        return False
    try:
        with sock_lock:
            send_line(sock, text)
        return True
    except OSError:
        remove_client(sock, announce=True, on_event=on_event, coordinator=coordinator)
        return False


def broadcast(text: str, exclude: socket.socket | None = None, on_event=None, coordinator: RoomCoordinator | None = None) -> None:
    with clients_lock:
        targets = [
            (sock, client_locks[sock])
            for sock in ready_clients
            if sock is not exclude and sock in client_locks
        ]

    dead_clients: list[socket.socket] = []
    for sock, sock_lock in targets:
        try:
            with sock_lock:
                send_line(sock, text)
        except OSError:
            dead_clients.append(sock)

    for sock in dead_clients:
        remove_client(sock, announce=True, on_event=on_event, coordinator=coordinator)


def sync_users(on_event=None, coordinator: RoomCoordinator | None = None) -> None:
    broadcast(build_users_line(), on_event=on_event, coordinator=coordinator)


def remove_client(
    sock: socket.socket,
    announce: bool = True,
    on_event=None,
    coordinator: RoomCoordinator | None = None,
) -> None:
    with clients_lock:
        username = clients.pop(sock, None)
        client_addrs.pop(sock, None)
        client_locks.pop(sock, None)
        was_ready = sock in ready_clients
        ready_clients.discard(sock)

    try:
        sock.close()
    except OSError:
        pass

    if username and was_ready and announce:
        if coordinator is not None:
            coordinator.on_member_left(username)
        msg = f"{username} đã rời phòng."
        if on_event is not None:
            on_event("sys", text=msg)
            on_event("members", members=snapshot_members())
        else:
            print(f"[LEAVE] {username}")
        broadcast(f"[HỆ THỐNG] {msg}", on_event=on_event, coordinator=coordinator)
        sync_users(on_event=on_event, coordinator=coordinator)


def find_ready_client_by_name(target_name: str) -> tuple[socket.socket | None, str | None]:
    needle = target_name.casefold()
    with clients_lock:
        for sock in ready_clients:
            name = clients.get(sock)
            if name and name.casefold() == needle:
                return sock, name
    return None, None


def handle_client(
    client_socket: socket.socket,
    client_address: tuple[str, int],
    on_event=None,
    coordinator: RoomCoordinator | None = None,
) -> None:
    joined = False
    peer = f"{client_address[0]}:{client_address[1]}"
    try:
        client_socket.settimeout(LOGIN_TIMEOUT)
        reader = BufferedLineReader(client_socket, max_bytes=MAX_LINE_BYTES)
        send_line(client_socket, "NAME?")
        proposed = reader.readline(ENCODING)
        if proposed is None:
            return

        username = proposed.strip()
        if (
            not username
            or len(username) > 20
            or "|" in username
            or "," in username
            or username.casefold() == "admin"
        ):
            send_line(client_socket, "ERROR|Tên phải có 1-20 ký tự, không trùng 'Admin' và không chứa '|', ','.")
            return

        sock_lock = threading.Lock()
        with clients_lock:
            if username.casefold() in {name.casefold() for name in clients.values()}:
                error_msg = "ERROR|Tên này đang được sử dụng."
            elif len(clients) >= MAX_CLIENTS:
                error_msg = "ERROR|Phòng chat đã đầy."
            else:
                error_msg = None
                clients[client_socket] = username
                client_addrs[client_socket] = peer
                client_locks[client_socket] = sock_lock

        if error_msg is not None:
            send_line(client_socket, error_msg)
            return

        client_socket.settimeout(None)
        with sock_lock:
            send_line(client_socket, f"OK|Chào mừng {username}. Gõ /quit để rời phòng.")

        with clients_lock:
            if client_socket not in clients:
                return
            ready_clients.add(client_socket)
            joined = True

        join_msg = f"{username} đã vào phòng ({peer})."
        if on_event is not None:
            on_event("sys", text=join_msg)
            on_event("members", members=snapshot_members())
        else:
            print(f"[JOIN] {username} từ {peer}")

        sync_users(on_event=on_event, coordinator=coordinator)
        if coordinator is not None:
            coordinator.sync_new_member(username)
        broadcast(f"[HỆ THỐNG] {username} đã vào phòng.", exclude=client_socket, on_event=on_event, coordinator=coordinator)

        while True:
            message = reader.readline(ENCODING)
            if message is None:
                break

            message = message.strip()
            if not message:
                continue
            if message.lower() == "/quit":
                break

            if coordinator is not None:
                if coordinator.handle_call_proto(username, message):
                    continue
                if coordinator.handle_game_proto(username, message):
                    continue

            if message.startswith("/dm "):
                rest = message[4:]
                if "|" not in rest:
                    send_to_client(client_socket, "[HỆ THỐNG] Cú pháp nhắn riêng: /dm <tên>|<nội dung>", on_event, coordinator)
                    continue
                target_raw, dm_body = rest.split("|", 1)
                target_raw = target_raw.strip()
                dm_body = dm_body.strip()
                if not target_raw or not dm_body:
                    continue
                target_sock, actual_name = find_ready_client_by_name(target_raw)
                if target_sock is None:
                    send_to_client(
                        client_socket,
                        f"[HỆ THỐNG] Không tìm thấy thành viên '{target_raw}' đang online.",
                        on_event,
                        coordinator,
                    )
                    continue
                send_to_client(target_sock, f"[Riêng từ {username}] {dm_body}", on_event, coordinator)
                if on_event is not None:
                    on_event("msg", sender=f"{username} → @{actual_name}", text=dm_body, is_me=False, is_dm=True)
                else:
                    print(f"[DM {username} -> {actual_name}] {dm_body}")
                continue

            chat_line = f"[{username}] {message}"
            if on_event is not None:
                on_event("msg", sender=username, text=message, is_me=False, is_dm=False)
            else:
                print(chat_line)
            broadcast(chat_line, exclude=client_socket, on_event=on_event, coordinator=coordinator)

    except (ConnectionError, OSError, TimeoutError, ValueError) as exc:
        err_msg = f"[ERROR] {client_address}: {exc}"
        if on_event is not None:
            on_event("sys", text=err_msg)
        else:
            print(err_msg)
    finally:
        remove_client(client_socket, announce=joined, on_event=on_event, coordinator=coordinator)


class GroupChatServerApp:
    def __init__(self) -> None:
        self.server_sock: socket.socket | None = None
        self.closing = False
        self.ui = WebUIController(
            build_group_html("server", PORT, MAX_CLIENTS),
            on_action=self.handle_action,
            on_media=self.handle_media,
            on_shutdown=self.shutdown,
        )
        self.coordinator = RoomCoordinator(
            send_to_user=self._send_to_user,
            broadcast_all=self._broadcast_all,
            on_admin_event=self._on_event,
            on_admin_media=self._on_admin_media,
        )
        self.ui.set_state(
            status=f"Đang lắng nghe :{PORT}",
            pill_kind="warn",
            ipv4s=get_local_ipv4_list(),
            members=[],
            game=self.coordinator.snapshot_game_state(),
            call_users=[],
            live={"streamers": [], "watchers": {}, "flags": {}},
        )
        threading.Thread(target=self._server_loop, daemon=True).start()

    def _send_to_user(self, username: str, line: str) -> None:
        sock, _ = find_ready_client_by_name(username)
        if sock is not None:
            send_to_client(sock, line, on_event=self._on_event, coordinator=self.coordinator)

    def _broadcast_all(self, line: str) -> None:
        broadcast(line, on_event=self._on_event, coordinator=self.coordinator)

    def _on_admin_media(self, kind: str, sender: str, data: str) -> None:
        self.ui.emit_media(kind, sender=sender, data=data)

    def handle_media(self, payload: dict[str, Any]) -> None:
        kind = payload.get("kind")
        if kind == "aud" and payload.get("data"):
            self.coordinator.handle_call_proto("Admin", f"AV_AUD|{payload['data']}")
        elif kind == "vid" and payload.get("data"):
            self.coordinator.handle_call_proto("Admin", f"AV_VID|{payload['data']}")
        elif kind == "vid_off":
            self.coordinator.handle_call_proto("Admin", "AV_VID|")
        elif kind == "live" and payload.get("data"):
            self.coordinator.handle_call_proto("Admin", f"AV_LIVE|{payload['data']}")
        elif kind == "live_stop":
            self.coordinator.handle_call_proto("Admin", "LIVE_STOP")

    def shutdown(self) -> None:
        self.closing = True
        with clients_lock:
            sockets = list(clients)
        for sock in sockets:
            remove_client(sock, announce=False)
        if self.server_sock is not None:
            try:
                self.server_sock.close()
            except OSError:
                pass

    def _on_event(self, kind: str, **payload: Any) -> None:
        if kind == "members":
            self.ui.set_state(members=payload["members"])
        elif kind == "gstate":
            self.ui.set_state(game=payload["data"])
        elif kind == "call_users":
            self.ui.set_state(call_users=payload["users"])
        elif kind == "live_sync":
            self.ui.set_state(live=payload["data"])
        else:
            self.ui.emit(kind, **payload)

    def handle_action(self, payload: dict[str, Any]) -> dict[str, Any]:
        action = payload.get("action")
        if action == "call_join":
            mode = "video" if payload.get("mode") == "video" else "voice"
            self.coordinator.handle_call_proto("Admin", f"CALL_JOIN|{mode}")
            return {"ok": True}
        if action == "call_leave":
            self.coordinator.handle_call_proto("Admin", "CALL_LEAVE")
            return {"ok": True}
        if action == "live_start":
            self.coordinator.handle_call_proto("Admin", "LIVE_START")
            return {"ok": True}
        if action == "live_stop":
            self.coordinator.handle_call_proto("Admin", "LIVE_STOP")
            return {"ok": True}
        if action == "live_watch":
            streamer = str(payload.get("streamer") or "").strip()
            self.coordinator.handle_call_proto("Admin", f"LIVE_WATCH|{streamer}")
            return {"ok": True}
        if action == "live_unwatch":
            streamer = str(payload.get("streamer") or "").strip()
            self.coordinator.handle_call_proto("Admin", f"LIVE_UNWATCH|{streamer}")
            return {"ok": True}
        if action == "voice_state":
            m = "1" if payload.get("muted") else "0"
            c = "1" if payload.get("cam") else "0"
            self.coordinator.handle_call_proto("Admin", f"VSTATE|{m}|{c}")
            return {"ok": True}
        if action == "game_caro_open":
            self.coordinator.handle_game_proto("Admin", "GAME|caro|open")
            return {"ok": True}
        if action == "game_caro_accept":
            self.coordinator.handle_game_proto("Admin", "GAME|caro|accept")
            return {"ok": True}
        if action == "game_caro_move":
            self.coordinator.handle_game_proto("Admin", f"GAME|caro|move|{int(payload['r'])}|{int(payload['c'])}")
            return {"ok": True}
        if action == "game_rps_open":
            self.coordinator.handle_game_proto("Admin", "GAME|rps|open")
            return {"ok": True}
        if action == "game_rps_pick":
            self.coordinator.handle_game_proto("Admin", f"GAME|rps|pick|{payload.get('choice','')}")
            return {"ok": True}
        if action == "game_guess_start":
            self.coordinator.handle_game_proto("Admin", "GAME|guess|start")
            return {"ok": True}
        if action == "game_guess_try":
            try:
                num = int(str(payload.get("num", "")).strip())
            except ValueError:
                return {"ok": False}
            self.coordinator.handle_game_proto("Admin", f"GAME|guess|try|{num}")
            return {"ok": True}
        if action == "game_math_start":
            self.coordinator.handle_game_proto("Admin", "GAME|math|start")
            return {"ok": True}
        if action == "game_math_ans":
            try:
                ans = int(str(payload.get("ans", "")).strip())
            except ValueError:
                return {"ok": False}
            self.coordinator.handle_game_proto("Admin", f"GAME|math|ans|{self.coordinator.math_qid}|{ans}")
            return {"ok": True}

        if action == "send_admin":
            text = str(payload.get("text") or "").strip()
            target = payload.get("target")
            if not text:
                return {"ok": False}
            if target:
                target_sock, actual_name = find_ready_client_by_name(str(target))
                if target_sock is None:
                    self.ui.emit("sys", text=f"Thành viên '{target}' không còn online.")
                    return {"ok": False}
                self.ui.emit("msg", sender=f"Admin → @{actual_name}", text=text, is_me=True, is_dm=True)
                threading.Thread(
                    target=send_to_client,
                    args=(target_sock, f"[Riêng từ Admin] {text}"),
                    kwargs={"on_event": self._on_event, "coordinator": self.coordinator},
                    daemon=True,
                ).start()
                return {"ok": True}

            self.ui.emit("msg", sender="Admin (Server)", text=text, is_me=True, is_dm=False)
            threading.Thread(
                target=broadcast,
                args=(f"[Admin] {text}",),
                kwargs={"on_event": self._on_event, "coordinator": self.coordinator},
                daemon=True,
            ).start()
            return {"ok": True}

        if action == "send_system":
            text = str(payload.get("text") or "").strip()
            if not text:
                return {"ok": False}
            self.ui.emit("sys", text=text)
            threading.Thread(
                target=broadcast,
                args=(f"[HỆ THỐNG] {text}",),
                kwargs={"on_event": self._on_event, "coordinator": self.coordinator},
                daemon=True,
            ).start()
            return {"ok": True}

        if action == "kick":
            target = str(payload.get("target") or "")
            target_sock, _ = find_ready_client_by_name(target)
            if target_sock is not None:
                threading.Thread(
                    target=remove_client,
                    args=(target_sock,),
                    kwargs={"announce": True, "on_event": self._on_event, "coordinator": self.coordinator},
                    daemon=True,
                ).start()
                return {"ok": True}
            return {"ok": False}

        if action == "refresh_ips":
            self.ui.set_state(ipv4s=get_local_ipv4_list())
            return {"ok": True}

        return {"ok": False}

    def _server_loop(self) -> None:
        try:
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind((HOST, PORT))
            srv.listen(MAX_CLIENTS)
            self.server_sock = srv
            self.ui.set_state(status=f"Đang lắng nghe :{PORT}", pill_kind="ok", members=[])
            self.ui.emit("sys", text=f"Server phòng chat đang lắng nghe tại {HOST}:{PORT}.")

            while not self.closing:
                try:
                    client_socket, client_address = srv.accept()
                except OSError:
                    break
                threading.Thread(
                    target=handle_client,
                    args=(client_socket, client_address),
                    kwargs={"on_event": self._on_event, "coordinator": self.coordinator},
                    daemon=True,
                ).start()
        except OSError as exc:
            code = getattr(exc, "winerror", None) or getattr(exc, "errno", None)
            prefix = f"[Mã lỗi: {code}] " if code is not None else ""
            err = f"Không khởi tạo được server {prefix}: {exc}"
            self.ui.set_state(status="Lỗi khởi tạo", pill_kind="err")
            self.ui.emit("sys", text=err)


def run_cli() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind((HOST, PORT))
        server.listen(MAX_CLIENTS)

        print(f"[SERVER] Group chat đang lắng nghe tại 0.0.0.0:{PORT}")
        print(f"[SERVER] IPv4 máy chủ (nhập ở Client): {', '.join(get_local_ipv4_list())}")
        print(f"[SERVER] Tối đa {MAX_CLIENTS} client. Nhấn Ctrl+C để dừng.\n")

        while True:
            client_socket, client_address = server.accept()
            thread = threading.Thread(target=handle_client, args=(client_socket, client_address), daemon=True)
            thread.start()


def main() -> None:
    if "--cli" in sys.argv:
        run_cli()
        return

    app = GroupChatServerApp()
    run_desktop_web_app(app.ui, width=1260, height=820)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n[SERVER] Đang đóng các kết nối...")
        with clients_lock:
            sockets = list(clients)
        for sock in sockets:
            remove_client(sock, announce=False)
        print("[SERVER] Đã dừng.")
    except OSError as exc:
        code = getattr(exc, "winerror", None) or getattr(exc, "errno", None)
        prefix = f"[Mã lỗi: {code}] " if code is not None else ""
        print(f"[SERVER] Lỗi khởi tạo/mạng {prefix}: {exc}")
