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

import base64
import collections
import random
import socket
import struct
import sys
import threading
from typing import Any, Callable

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
client_outboxes: dict[socket.socket, "ClientMediaOutbox"] = {}
name_to_sock: dict[str, socket.socket] = {}
ready_clients: set[socket.socket] = set()
clients_lock = threading.Lock()


def encode_line(text: str) -> bytes:
    clean_text = text.replace("\r", " ").replace("\n", " ")
    return (clean_text + "\n").encode(ENCODING)


def send_line(sock: socket.socket, text: str) -> None:
    sock.sendall(encode_line(text))


class ClientMediaOutbox:
    """Hàng đợi gửi media riêng cho từng client: ưu tiên âm thanh, không xé lẻ frame đang gửi và tự bỏ frame cũ chưa gửi."""

    def __init__(
        self,
        sock: socket.socket,
        sock_lock: threading.Lock,
        on_dead: Callable[[socket.socket], None],
    ) -> None:
        self.sock = sock
        self.sock_lock = sock_lock
        self.on_dead = on_dead
        self._cond = threading.Condition()
        self._closed = False
        self._clears: collections.deque[bytes] = collections.deque()
        self._aud: collections.deque[bytes] = collections.deque(maxlen=24)
        self._vp8_queues: dict[tuple[str, str], collections.deque[tuple[bool, bytes]]] = {}
        self._vp8_wait_key: set[tuple[str, str]] = set()
        self._active_fid: dict[tuple[str, str], int] = {}
        self._finishing_slices: dict[tuple[str, str], list[bytes]] = {}
        self._pending_frame: dict[tuple[str, str], tuple[int, list[bytes]]] = {}
        self._single_frames: dict[tuple[str, str], bytes] = {}
        threading.Thread(target=self._writer_loop, daemon=True).start()

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._clears.clear()
            self._aud.clear()
            self._vp8_queues.clear()
            self._vp8_wait_key.clear()
            self._finishing_slices.clear()
            self._pending_frame.clear()
            self._single_frames.clear()
            self._cond.notify_all()

    def enqueue(self, media_kind: str, sender: str, fid: int, encoded: bytes) -> None:
        with self._cond:
            if self._closed:
                return
            if media_kind == "aud":
                self._aud.append(encoded)
            elif media_kind == "keyreq":
                self._clears.append(encoded)
            elif media_kind in ("vid_clear", "live_clear"):
                s_kind = "vids" if media_kind == "vid_clear" else "lives"
                l_kind = "vid" if media_kind == "vid_clear" else "live"
                v_kind = "vp8_cam" if media_kind == "vid_clear" else "vp8_live"
                j_kind = "jpg_cam" if media_kind == "vid_clear" else "jpg_live"
                self._active_fid.pop((s_kind, sender), None)
                self._finishing_slices.pop((s_kind, sender), None)
                self._pending_frame.pop((s_kind, sender), None)
                self._single_frames.pop((l_kind, sender), None)
                self._single_frames.pop((j_kind, sender), None)
                self._vp8_queues.pop((v_kind, sender), None)
                self._vp8_wait_key.discard((v_kind, sender))
                self._clears.append(encoded)
            elif media_kind in ("vp8_cam", "vp8_live"):
                skey = (media_kind, sender)
                is_key = fid == 1
                q = self._vp8_queues.setdefault(skey, collections.deque())
                if is_key:
                    q.clear()
                    self._vp8_wait_key.discard(skey)
                    q.append((True, encoded))
                else:
                    if skey in self._vp8_wait_key:
                        return
                    if len(q) >= 24:
                        q.clear()
                        self._vp8_wait_key.add(skey)
                        return
                    q.append((False, encoded))
            elif media_kind in ("vids", "lives"):
                skey = (media_kind, sender)
                act = self._active_fid.get(skey, -1)
                if act > fid and (act - fid) > 4:
                    act = -1
                    self._active_fid.pop(skey, None)
                    self._finishing_slices.pop(skey, None)
                    self._pending_frame.pop(skey, None)
                if fid == act:
                    self._finishing_slices.setdefault(skey, []).append(encoded)
                elif fid > act:
                    pend = self._pending_frame.get(skey)
                    if pend is None or fid > pend[0] or (pend[0] > fid and (pend[0] - fid) > 4):
                        self._pending_frame[skey] = (fid, [encoded])
                    elif fid == pend[0]:
                        pend[1].append(encoded)
            else:
                self._single_frames[(media_kind, sender)] = encoded
            self._cond.notify()

    def _has_work_unlocked(self) -> bool:
        return bool(
            self._clears
            or self._aud
            or self._vp8_queues
            or self._finishing_slices
            or self._pending_frame
            or self._single_frames
        )

    def _pop_next_unlocked(self) -> bytes | None:
        if self._clears:
            items = list(self._clears)
            self._clears.clear()
            return b"".join(items)
        if self._aud:
            chunks: list[bytes] = []
            while self._aud and len(chunks) < 4:
                chunks.append(self._aud.popleft())
            return b"".join(chunks)
        if self._vp8_queues:
            skey = next(iter(self._vp8_queues))
            q = self._vp8_queues.pop(skey)
            _, frame_bytes = q.popleft()
            if q:
                self._vp8_queues[skey] = q
            return frame_bytes
        if self._finishing_slices:
            skey = next(iter(self._finishing_slices))
            return b"".join(self._finishing_slices.pop(skey))
        if self._pending_frame:
            skey = next(iter(self._pending_frame))
            fid, batch = self._pending_frame.pop(skey)
            self._active_fid[skey] = fid
            return b"".join(batch)
        if self._single_frames:
            skey = next(iter(self._single_frames))
            return self._single_frames.pop(skey)
        return None

    def _writer_loop(self) -> None:
        while True:
            with self._cond:
                while not self._closed and not self._has_work_unlocked():
                    self._cond.wait()
                if self._closed:
                    return
                payload = self._pop_next_unlocked()
            if not payload:
                continue
            try:
                with self.sock_lock:
                    self.sock.sendall(payload)
            except OSError:
                self.close()
                self.on_dead(self.sock)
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
    encoded = encode_line(text)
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
                sock.sendall(encoded)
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
        if username:
            mapped = name_to_sock.get(username.casefold())
            if mapped is sock:
                name_to_sock.pop(username.casefold(), None)
        client_addrs.pop(sock, None)
        client_locks.pop(sock, None)
        outbox = client_outboxes.pop(sock, None)
        was_ready = sock in ready_clients
        ready_clients.discard(sock)

    if outbox is not None:
        outbox.close()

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
        sock = name_to_sock.get(needle)
        if sock is not None and sock in ready_clients:
            return sock, clients.get(sock)
        for s in ready_clients:
            name = clients.get(s)
            if name and name.casefold() == needle:
                return s, name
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
            if username.casefold() in name_to_sock:
                error_msg = "ERROR|Tên này đang được sử dụng."
            elif len(clients) >= MAX_CLIENTS:
                error_msg = "ERROR|Phòng chat đã đầy."
            else:
                error_msg = None
                clients[client_socket] = username
                name_to_sock[username.casefold()] = client_socket
                client_addrs[client_socket] = peer
                client_locks[client_socket] = sock_lock
                client_outboxes[client_socket] = ClientMediaOutbox(
                    client_socket,
                    sock_lock,
                    on_dead=lambda dead_sock: remove_client(
                        dead_sock, announce=True, on_event=on_event, coordinator=coordinator
                    ),
                )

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
        self.rx_drop_rate = 0.0  # Cho phép mô phỏng rớt gói Client -> Server ngay từ phía Server nếu kéo ở Server
        self.rx_accepted_pkts = 0
        self.rx_dropped_pkts = 0
        self.ui = WebUIController(
            build_group_html("server", PORT, MAX_CLIENTS),
            on_action=self.handle_action,
            on_media=self.handle_media,
            on_binary_media=self.handle_binary_media,
            on_shutdown=self.shutdown,
        )
        self.coordinator = RoomCoordinator(
            send_to_user=self._send_to_user,
            send_media_to_user=self._send_media_to_user,
            broadcast_all=self._broadcast_all,
            on_admin_event=self._on_event,
            on_admin_media=self._on_admin_media,
            on_ingress_stats=lambda acc, drp: self.ui.set_drop_stats(
                drop_rate=self.rx_drop_rate,
                tx_sent=self.rx_accepted_pkts + acc,
                tx_dropped=self.rx_dropped_pkts + drp,
            ),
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

    def _send_media_to_user(self, username: str, media_kind: str, sender: str, fid: int, line: str) -> None:
        needle = username.casefold()
        with clients_lock:
            sock = name_to_sock.get(needle)
            outbox = client_outboxes.get(sock) if (sock is not None and sock in ready_clients) else None
        if outbox is not None:
            outbox.enqueue(media_kind, sender, fid, encode_line(line))

    def _broadcast_all(self, line: str) -> None:
        broadcast(line, on_event=self._on_event, coordinator=self.coordinator)

    def _on_admin_media(self, kind: str, sender: str, data: str, **meta: Any) -> None:
        if kind == "vp8":
            if self.ui.has_ws_client():
                try:
                    raw = base64.b64decode(data)
                    self.ui.push_vp8_frame(
                        sender,
                        int(meta.get("stream_id", 0)),
                        bool(meta.get("is_key", False)),
                        int(meta.get("w", 640)),
                        int(meta.get("h", 480)),
                        int(meta.get("ts_ms", 0)),
                        raw,
                    )
                except Exception:
                    pass
            return
        if kind == "jpg":
            if self.ui.has_ws_client():
                try:
                    raw = base64.b64decode(data)
                    self.ui.push_jpeg_frame(
                        sender,
                        int(meta.get("stream_id", 0)),
                        int(meta.get("w", 640)),
                        int(meta.get("h", 480)),
                        raw,
                    )
                except Exception:
                    pass
            return
        if kind == "keyreq":
            sid = int(meta.get("stream_id", 0))
            self.ui.push_ws_control(3 if sid == 1 else 2, sender)
            return
        if kind == "aud" and self.ui.has_ws_client():
            try:
                self.ui.push_pcm_audio(sender, base64.b64decode(data))
                return
            except Exception:
                pass
        if kind in ("vid", "live") and not data:
            self.ui.push_ws_control(0 if kind == "vid" else 1, sender)
        self.ui.emit_media(kind, sender=sender, data=data, **meta)

    def handle_binary_media(self, payload: bytes) -> None:
        if not payload:
            return
        mtype = payload[0]
        if mtype == 0x01 and len(payload) > 11:
            _, sid, is_key, w, h, ts_ms = struct.unpack("!BBBHHI", payload[:11])
            if self._should_drop_tx():
                self.rx_dropped_pkts += 1
            else:
                self.rx_accepted_pkts += 1
                b64 = base64.b64encode(payload[11:]).decode("ascii")
                self.coordinator.handle_call_proto("Admin", f"AV_VP8|{sid}|{is_key}|{w}|{h}|{ts_ms}|{b64}")
            self._push_drop_stats()
        elif mtype == 0x02 and len(payload) > 6:
            _, sid, w, h = struct.unpack("!BBHH", payload[:6])
            if self._should_drop_tx():
                self.rx_dropped_pkts += 1
            else:
                self.rx_accepted_pkts += 1
                b64 = base64.b64encode(payload[6:]).decode("ascii")
                self.coordinator.handle_call_proto("Admin", f"AV_JPG|{sid}|{w}|{h}|{b64}")
            self._push_drop_stats()
        elif mtype == 0x03 and len(payload) > 1:
            if self._should_drop_tx():
                self.rx_dropped_pkts += 1
            else:
                self.rx_accepted_pkts += 1
                b64 = base64.b64encode(payload[1:]).decode("ascii")
                self.coordinator.handle_call_proto("Admin", f"AV_AUD|{b64}")
            self._push_drop_stats()
        elif mtype == 0x04 and len(payload) >= 2:
            cmd = payload[1]
            target = payload[2:].decode("utf-8", errors="ignore").strip()
            if cmd == 0:
                self.coordinator.handle_call_proto("Admin", "AV_VID|")
            elif cmd == 1:
                self.coordinator.handle_call_proto("Admin", "LIVE_STOP")
            elif cmd == 2 and target:
                self.coordinator.handle_call_proto("Admin", f"AV_KEYREQ|{target}|0")
            elif cmd == 3 and target:
                self.coordinator.handle_call_proto("Admin", f"AV_KEYREQ|{target}|1")

    def _should_drop_tx(self) -> bool:
        rate = self.rx_drop_rate
        if rate <= 0.0:
            return False
        if rate >= 100.0:
            return True
        return (random.random() * 100.0) < rate

    def _push_drop_stats(self) -> None:
        self.ui.set_drop_stats(
            drop_rate=self.rx_drop_rate,
            tx_sent=self.rx_accepted_pkts + self.coordinator.ingress_accepted,
            tx_dropped=self.rx_dropped_pkts + self.coordinator.ingress_dropped,
        )

    def handle_media(self, payload: dict[str, Any]) -> None:
        kind = payload.get("kind")
        if kind == "aud" and payload.get("data"):
            if self._should_drop_tx():
                self.rx_dropped_pkts += 1
            else:
                self.rx_accepted_pkts += 1
                self.coordinator.handle_call_proto("Admin", f"AV_AUD|{payload['data']}")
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
            drop_active = self.rx_drop_rate > 0.0
            for idx, b64_slice in enumerate(slices):
                if not b64_slice:
                    continue
                if self._should_drop_tx():
                    self.rx_dropped_pkts += 1
                    if drop_active:
                        self.ui.emit_media(
                            self_kind,
                            sender="Admin",
                            slice_idx=idx,
                            total_slices=total,
                            fid=fid,
                            w=w,
                            h=h,
                            dropped=True,
                            data="",
                        )
                else:
                    self.rx_accepted_pkts += 1
                    self.coordinator.handle_call_proto(
                        "Admin", f"{proto_prefix}|{idx}|{total}|{fid}|{w}|{h}|{b64_slice}"
                    )
                    if drop_active:
                        self.ui.emit_media(
                            self_kind,
                            sender="Admin",
                            slice_idx=idx,
                            total_slices=total,
                            fid=fid,
                            w=w,
                            h=h,
                            dropped=False,
                            data=b64_slice,
                        )
            self._push_drop_stats()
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
        if action == "set_drop_rate":
            rate = float(payload.get("rate", 0.0))
            self.rx_drop_rate = max(0.0, min(100.0, rate))
            self.coordinator.ingress_drop_rate = self.rx_drop_rate
            if payload.get("reset_counts"):
                self.rx_accepted_pkts = 0
                self.rx_dropped_pkts = 0
                self.coordinator.ingress_accepted = 0
                self.coordinator.ingress_dropped = 0
            self._push_drop_stats()
            self.coordinator.sync_call_state()
            return {"ok": True, "rate": self.rx_drop_rate}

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
                try:
                    client_socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                except OSError:
                    pass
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
            try:
                client_socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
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
