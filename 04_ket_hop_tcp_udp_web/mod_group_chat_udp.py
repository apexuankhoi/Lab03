# -*- coding: utf-8 -*-
"""Phân hệ Lab Buổi 2 (Bài 3 + Nâng cao C) kết hợp Kênh Media UDP Thời Gian Thực (Buổi 3):
- TCP Control Plane (Port 5002, TCP_NODELAY):
  + Đăng nhập `NAME?` -> `OK|...`, đồng bộ `USERS|...`, chat chung, nhắn riêng `/dm <tên>|<nội dung>`.
  + Lệnh `/who` trả danh sách người đang online RIÊNG cho người hỏi (chuẩn Nâng cao C Buổi 2).
  + Lệnh `/help`, `/quit` và 4 Minigames đồng bộ phòng (Caro 8×8, Oẳn Tù Tì, Đoán Số, Tính Nhanh).
- UDP Real-time Media Plane (Port UDP 5002 song song với TCP 5002):
  + Tách hoàn toàn Audio (32 ms raw PCM chunks), Webcam Video và Screen Livestream sang UDP nhị phân (`GAV1`).
  + Khắc phục triệt để Head-of-Line Blocking trên TCP, loại bỏ mã hóa Base64 qua mạng và relay tuần tự blocking.
  + Cho phép chuyển đổi trực tiếp `UDP Real-time` ↔ `TCP Legacy` và mô phỏng mất gói UDP (0-30%) để đối chiếu.
"""

from __future__ import annotations

import base64
import json
import random
import socket
import struct
import threading
import time
from typing import Any, Callable

from core_ui import (
    ENCODING,
    BufferedLineReader,
    UnifiedHub,
    enable_tcp_nodelay,
    format_connect_error,
    format_endpoint,
    safe_close,
    send_line,
)

MAX_CLIENTS = 20
MAX_LINE_BYTES = 1024 * 1024
LOGIN_TIMEOUT = 15.0

# Giao thức nhị phân UDP Media: magic(4s) | ptype(B) | sender_len(B) | seq(I) | chunk_idx(H) | total_chunks(H)
GAV_MAGIC = b"GAV1"
GAV_HDR = struct.Struct("!4sBBIHH")
UDP_CHUNK_PAYLOAD = 1200  # Dưới ngưỡng MTU Wi-Fi/Ethernet (1500B), không bị phân mảnh IP
AUDIO_SLICE_BYTES = 1024  # 512 mẫu int16 @ 16kHz = 32 ms âm thanh mỗi UDP datagram

PTYPE_HELLO = 1
PTYPE_HELLO_ACK = 2
PTYPE_AUD = 3
PTYPE_VID = 4
PTYPE_LIVE = 5
PTYPE_VID_OFF = 6
PTYPE_LIVE_OFF = 7

RPS_BEATS = {"rock": "scissors", "scissors": "paper", "paper": "rock"}
RPS_LABELS = {"rock": "✊ Búa", "paper": "🖐️ Bao", "scissors": "✌️ Kéo"}


def check_caro_winner(board: list[list[str]], r: int, c: int, mark: str) -> list[list[int]] | None:
    n = len(board)
    for dr, dc in ((0, 1), (1, 0), (1, 1), (1, -1)):
        cells = [[r, c]]
        for step in (-1, 1):
            nr, nc = r + dr * step, c + dc * step
            while 0 <= nr < n and 0 <= nc < n and board[nr][nc] == mark:
                cells.append([nr, nc])
                nr += dr * step
                nc += dc * step
        if len(cells) >= 4:
            return cells
    return None


class UdpMediaAssembler:
    """Ghép mảnh khung hình JPEG qua UDP và kiểm tra thứ tự Sequence Number cho Audio.

    Nếu một khung hình cũ bị rớt mảnh trên Wi-Fi, ngay khi khung hình mới hơn hoàn tất,
    khung hình cũ bị hủy tức thì — không bao giờ chặn hàng đợi như TCP.
    """

    def __init__(self, hub: UnifiedHub) -> None:
        self.hub = hub
        self.lock = threading.Lock()
        self.audio_expected: dict[str, int] = {}
        # (ptype, sender) -> {"last_done": int, "partial": {fid: {"ts": float, "total": int, "chunks": {idx: bytes}}}}
        self.video_states: dict[tuple[int, str], dict[str, Any]] = {}
        self.stats = {
            "tx_pkts": 0,
            "rx_pkts": 0,
            "rx_missing": 0,
            "rx_late": 0,
            "rx_simdrop": 0,
            "rx_frames": 0,
            "dropped_stale_frames": 0,
        }

    def reset(self) -> None:
        with self.lock:
            self.audio_expected.clear()
            self.video_states.clear()
            for k in self.stats:
                self.stats[k] = 0

    def inc_tx(self, count: int = 1) -> None:
        with self.lock:
            self.stats["tx_pkts"] += count

    def get_stats(self) -> dict[str, int]:
        with self.lock:
            return dict(self.stats)

    def ingest_packet(
        self,
        ptype: int,
        sender: str,
        seq: int,
        chunk_idx: int,
        total_chunks: int,
        payload: bytes,
        drop_rate_pct: float = 0.0,
    ) -> None:
        if ptype in (PTYPE_AUD, PTYPE_VID, PTYPE_LIVE) and drop_rate_pct > 0.0:
            if random.random() < (drop_rate_pct / 100.0):
                with self.lock:
                    self.stats["rx_simdrop"] += 1
                return

        if ptype == PTYPE_VID_OFF:
            self.hub.push_frame_b64("group", "vid", sender, "")
            return
        if ptype == PTYPE_LIVE_OFF:
            self.hub.push_frame_b64("group", "live", sender, "")
            return

        if ptype == PTYPE_AUD:
            if not payload:
                return
            with self.lock:
                self.stats["rx_pkts"] += 1
                exp = self.audio_expected.get(sender)
                if exp is not None:
                    diff = (seq - exp) & 0xFFFFFFFF
                    if 0 < diff < 0x80000000:
                        self.stats["rx_missing"] += min(diff, 200)
                    elif diff >= 0x80000000:
                        self.stats["rx_late"] += 1
                        return
                self.audio_expected[sender] = (seq + 1) & 0xFFFFFFFF
            self.hub.push_audio_pcm("group", sender, payload)
            return

        if ptype in (PTYPE_VID, PTYPE_LIVE):
            if total_chunks == 0 or total_chunks > 256 or chunk_idx >= total_chunks:
                return
            completed_jpeg: bytes | None = None
            now = time.monotonic()
            with self.lock:
                self.stats["rx_pkts"] += 1
                st = self.video_states.setdefault(
                    (ptype, sender), {"last_done": -1, "partial": {}}
                )
                if st["last_done"] != -1 and seq <= st["last_done"] and (st["last_done"] - seq) < 100000:
                    return

                partial: dict[int, dict[str, Any]] = st["partial"]
                entry = partial.get(seq)
                if entry is None:
                    # Dọn các frame dở dang quá 250ms hoặc giữ tối đa 2 frame đang ghép
                    stale_ids = [
                        fid for fid, info in partial.items() if (now - info["ts"]) > 0.25
                    ]
                    for fid in stale_ids:
                        del partial[fid]
                        self.stats["dropped_stale_frames"] += 1
                    while len(partial) >= 2:
                        oldest_fid = min(partial.keys())
                        del partial[oldest_fid]
                        self.stats["dropped_stale_frames"] += 1
                    entry = {"ts": now, "total": total_chunks, "chunks": {}}
                    partial[seq] = entry

                entry["chunks"][chunk_idx] = payload
                if len(entry["chunks"]) == entry["total"]:
                    completed_jpeg = b"".join(
                        entry["chunks"][i] for i in range(entry["total"])
                    )
                    st["last_done"] = seq
                    # Hủy ngay mọi frame cũ chưa ghép xong
                    older = [fid for fid in partial if fid <= seq]
                    for fid in older:
                        if fid < seq:
                            self.stats["dropped_stale_frames"] += 1
                        del partial[fid]
                    self.stats["rx_frames"] += 1

            if completed_jpeg is not None:
                kind_str = "vid" if ptype == PTYPE_VID else "live"
                self.hub.push_frame_bytes("group", kind_str, sender, completed_jpeg)


def pack_gav_chunks(ptype: int, sender: str, seq: int, data: bytes) -> list[bytes]:
    sender_b = sender.encode(ENCODING)[:60]
    slen = len(sender_b)
    if not data:
        return [GAV_HDR.pack(GAV_MAGIC, ptype, slen, seq & 0xFFFFFFFF, 0, 1) + sender_b]

    chunks = [
        data[i : i + UDP_CHUNK_PAYLOAD] for i in range(0, len(data), UDP_CHUNK_PAYLOAD)
    ]
    total = len(chunks)
    out: list[bytes] = []
    for idx, part in enumerate(chunks):
        hdr = GAV_HDR.pack(GAV_MAGIC, ptype, slen, seq & 0xFFFFFFFF, idx, total)
        out.append(hdr + sender_b + part)
    return out


class RoomCoordinator:
    """Điều phối phòng Voice/Video/Livestream và 4 Minigames trên phía Server."""

    def __init__(
        self,
        send_to_user: Callable[[str, str], None],
        broadcast_all: Callable[[str], None],
        on_admin_event: Callable[..., None],
        on_admin_media_b64: Callable[[str, str, str], None],
    ) -> None:
        self.send_to_user = send_to_user
        self.broadcast_all = broadcast_all
        self.on_admin_event = on_admin_event
        self.on_admin_media_b64 = on_admin_media_b64
        self.lock = threading.Lock()

        self.call_members: dict[str, str] = {}
        self.voice_flags: dict[str, dict[str, bool]] = {}
        self.live_streamers: set[str] = set()
        self.live_watchers: dict[str, set[str]] = {}
        self.scores: dict[str, int] = {}

        self.caro: dict[str, Any] = self._empty_caro()
        self.rps: dict[str, Any] = {
            "stage": "idle",
            "p1": "",
            "p2": "",
            "p1_pick": "",
            "p2_pick": "",
            "status": "Chưa có kèo Oẳn Tù Tì nào.",
        }
        self.guess_secret: int | None = None
        self.guess_active = False
        self.guess_status = "Bấm 'Ván mới' để cả phòng cùng đoán số từ 1 đến 100!"
        self.math_qid = 0
        self.math_expr = ""
        self.math_answer: int | None = None
        self.math_status = "Bấm 'Câu mới' để cả phòng đua tính nhanh!"

    def _empty_caro(self) -> dict[str, Any]:
        return {
            "stage": "idle",
            "x_player": "",
            "o_player": "",
            "turn": "X",
            "board": [[""] * 8 for _ in range(8)],
            "winner": "",
            "win_cells": [],
        }

    def media_targets_for(self, ptype: int, sender: str) -> list[str]:
        with self.lock:
            if ptype == PTYPE_AUD:
                targets = {n for n in self.call_members if n != sender}
                if sender in self.live_streamers:
                    targets.update(w for w in self.live_watchers.get(sender, set()) if w != sender)
                return list(targets)
            if ptype in (PTYPE_VID, PTYPE_VID_OFF):
                return [n for n in self.call_members if n != sender]
            if ptype in (PTYPE_LIVE, PTYPE_LIVE_OFF):
                targets = set(self.live_watchers.get(sender, set()))
                if sender in self.live_streamers:
                    for m in self.call_members:
                        if m != sender:
                            targets.add(m)
                targets.discard(sender)
                return list(targets)
            return []

    def snapshot_game_state(self) -> dict[str, Any]:
        with self.lock:
            return {
                "scores": dict(sorted(self.scores.items(), key=lambda kv: (-kv[1], kv[0]))),
                "caro": {**self.caro, "board": [row[:] for row in self.caro["board"]]},
                "rps": {
                    "stage": self.rps["stage"],
                    "p1": self.rps["p1"],
                    "p2": self.rps["p2"],
                    "p1_locked": bool(self.rps["p1_pick"]),
                    "p2_locked": bool(self.rps["p2_pick"]),
                    "status": self.rps["status"],
                },
                "guess": {"active": self.guess_active, "status": self.guess_status},
                "math": {"qid": self.math_qid, "expr": self.math_expr, "status": self.math_status},
                "call_users": [{"name": k, "mode": v} for k, v in self.call_members.items()],
            }

    def _push_game_sync(self, open_tab: str | None = None) -> None:
        snap = self.snapshot_game_state()
        payload = json.dumps(snap, ensure_ascii=False)
        self.broadcast_all(f"GSTATE|{payload}")
        self.on_admin_event("gstate", data=snap)
        if open_tab:
            self.broadcast_all(f"GOPEN|{open_tab}")
            self.on_admin_event("open_game", tab=open_tab)

    def _live_payload_unlocked(self) -> dict[str, Any]:
        return {
            "streamers": sorted(self.live_streamers),
            "watchers": {k: sorted(v) for k, v in self.live_watchers.items()},
            "flags": {k: dict(v) for k, v in self.voice_flags.items()},
        }

    def _push_call_sync(self) -> None:
        with self.lock:
            items = [{"name": k, "mode": v} for k, v in self.call_members.items()]
            live_data = self._live_payload_unlocked()
        encoded = ",".join(f"{it['name']}:{it['mode']}" for it in items)
        self.broadcast_all(f"CALL_USERS|{encoded}")
        self.broadcast_all("LIVE_SYNC|" + json.dumps(live_data, ensure_ascii=False))
        self.on_admin_event("call_users", users=items)
        self.on_admin_event("live_sync", data=live_data)

    def sync_new_member(self, username: str) -> None:
        snap = self.snapshot_game_state()
        self.send_to_user(username, "GSTATE|" + json.dumps(snap, ensure_ascii=False))
        with self.lock:
            encoded = ",".join(f"{k}:{v}" for k, v in self.call_members.items())
            live_data = self._live_payload_unlocked()
        self.send_to_user(username, f"CALL_USERS|{encoded}")
        self.send_to_user(username, "LIVE_SYNC|" + json.dumps(live_data, ensure_ascii=False))

    def on_member_left(self, username: str) -> None:
        changed_call = False
        changed_game = False
        stopped_watchers: list[str] = []
        with self.lock:
            if username in self.call_members:
                del self.call_members[username]
                changed_call = True
            if username in self.voice_flags:
                del self.voice_flags[username]
                changed_call = True
            if username in self.live_streamers:
                self.live_streamers.discard(username)
                stopped_watchers = list(self.live_watchers.pop(username, set()))
                changed_call = True
            for wset in self.live_watchers.values():
                if username in wset:
                    wset.discard(username)
                    changed_call = True
            if self.caro["stage"] in ("waiting", "playing") and username in (
                self.caro["x_player"],
                self.caro["o_player"],
            ):
                self.caro = self._empty_caro()
                changed_game = True
            if self.rps["stage"] == "picking" and username in (self.rps["p1"], self.rps["p2"]):
                self.rps = {
                    "stage": "idle",
                    "p1": "",
                    "p2": "",
                    "p1_pick": "",
                    "p2_pick": "",
                    "status": f"{username} đã rời phòng nên kèo Oẳn Tù Tì kết thúc.",
                }
                changed_game = True
        for target in stopped_watchers:
            if target == "Admin":
                self.on_admin_media_b64("live", username, "")
            else:
                self.send_to_user(target, f"AV_LIVE|{username}|")
        if changed_call:
            self._push_call_sync()
        if changed_game:
            self._push_game_sync()

    def _relay_tcp_media(self, kind: str, sender: str, b64: str, targets: list[str]) -> None:
        proto = f"AV_{kind.upper()}"
        line = f"{proto}|{sender}|{b64}"
        for target in targets:
            if target == "Admin":
                self.on_admin_media_b64(kind, sender, b64)
            else:
                self.send_to_user(target, line)

    def handle_call_proto(self, sender: str, line: str) -> bool:
        if line.startswith("CALL_JOIN|"):
            mode = "video" if line.split("|", 1)[1] == "video" else "voice"
            with self.lock:
                self.call_members[sender] = mode
                flags = self.voice_flags.setdefault(
                    sender, {"muted": False, "cam": mode == "video", "live": False}
                )
                flags["cam"] = mode == "video"
                flags["live"] = sender in self.live_streamers
            self._push_call_sync()
            msg = f"{sender} đã tham gia kênh {'Video' if mode == 'video' else 'Thoại'}."
            self.broadcast_all(f"[HỆ THỐNG] {msg}")
            self.on_admin_event("sys", text=msg)
            return True

        if line == "CALL_LEAVE":
            removed = False
            stopped_watchers: list[str] = []
            with self.lock:
                if sender in self.call_members:
                    del self.call_members[sender]
                    removed = True
                if sender in self.voice_flags:
                    del self.voice_flags[sender]
                    removed = True
                if sender in self.live_streamers:
                    self.live_streamers.discard(sender)
                    stopped_watchers = list(self.live_watchers.pop(sender, set()))
                    removed = True
            if removed:
                self._relay_tcp_media("live", sender, "", stopped_watchers)
                self._push_call_sync()
                msg = f"{sender} đã rời kênh thoại."
                self.broadcast_all(f"[HỆ THỐNG] {msg}")
                self.on_admin_event("sys", text=msg)
            return True

        if line.startswith("VSTATE|"):
            parts = line.split("|")
            if len(parts) >= 3:
                with self.lock:
                    flags = self.voice_flags.setdefault(
                        sender, {"muted": False, "cam": False, "live": False}
                    )
                    flags["muted"] = parts[1] == "1"
                    flags["cam"] = parts[2] == "1"
                    flags["live"] = sender in self.live_streamers
                self._push_call_sync()
            return True

        if line == "LIVE_START":
            with self.lock:
                self.live_streamers.add(sender)
                flags = self.voice_flags.setdefault(
                    sender, {"muted": False, "cam": False, "live": True}
                )
                flags["live"] = True
                watchers = self.live_watchers.setdefault(sender, set())
                for m in self.call_members:
                    if m != sender:
                        watchers.add(m)
            self._push_call_sync()
            msg = f"🔴 {sender} đã bắt đầu Livestream màn hình! Bấm 'Xem Live' để theo dõi."
            self.broadcast_all(f"[HỆ THỐNG] {msg}")
            self.on_admin_event("sys", text=msg)
            return True

        if line == "LIVE_STOP":
            stopped_watchers = []
            was_live = False
            with self.lock:
                if sender in self.live_streamers:
                    self.live_streamers.discard(sender)
                    was_live = True
                stopped_watchers = list(self.live_watchers.pop(sender, set()))
                if sender in self.voice_flags:
                    self.voice_flags[sender]["live"] = False
            if was_live:
                self._relay_tcp_media("live", sender, "", stopped_watchers)
                self._push_call_sync()
                msg = f"{sender} đã dừng Livestream."
                self.broadcast_all(f"[HỆ THỐNG] {msg}")
                self.on_admin_event("sys", text=msg)
            return True

        if line.startswith("LIVE_WATCH|"):
            streamer = line.split("|", 1)[1].strip()
            if streamer and streamer != sender:
                with self.lock:
                    if streamer in self.live_streamers:
                        self.live_watchers.setdefault(streamer, set()).add(sender)
                self._push_call_sync()
            return True

        if line.startswith("LIVE_UNWATCH|"):
            streamer = line.split("|", 1)[1].strip()
            with self.lock:
                if streamer in self.live_watchers:
                    self.live_watchers[streamer].discard(sender)
            self._push_call_sync()
            if sender == "Admin":
                self.on_admin_media_b64("live", streamer, "")
            else:
                self.send_to_user(sender, f"AV_LIVE|{streamer}|")
            return True

        # Nhánh TCP Legacy (tương thích ngược client cũ hoặc khi người dùng chọn chế độ TCP để so sánh)
        if line.startswith("AV_AUD|"):
            b64 = line[7:]
            targets = self.media_targets_for(PTYPE_AUD, sender)
            self._relay_tcp_media("aud", sender, b64, targets)
            return True

        if line.startswith("AV_VID|"):
            b64 = line[7:]
            targets = self.media_targets_for(PTYPE_VID, sender)
            self._relay_tcp_media("vid", sender, b64, targets)
            return True

        if line.startswith("AV_LIVE|"):
            b64 = line[8:]
            targets = self.media_targets_for(PTYPE_LIVE, sender)
            self._relay_tcp_media("live", sender, b64, targets)
            return True

        return False

    def handle_game_proto(self, sender: str, line: str) -> bool:
        if not line.startswith("GAME|"):
            return False
        parts = line.split("|")
        if len(parts) < 3:
            return True
        gtype, gact = parts[1], parts[2]

        if gtype == "caro":
            if gact == "open":
                with self.lock:
                    self.caro = self._empty_caro()
                    self.caro["stage"] = "waiting"
                    self.caro["x_player"] = sender
                msg = f"🎮 {sender} đã mở bàn Caro 8×8 — ai vào nhận kèo O đi!"
                self.broadcast_all(f"[HỆ THỐNG] {msg}")
                self.on_admin_event("sys", text=msg)
                self._push_game_sync(open_tab="caro")
            elif gact == "accept":
                started = False
                x_p = ""
                with self.lock:
                    if self.caro["stage"] == "waiting" and self.caro["x_player"] != sender:
                        self.caro["stage"] = "playing"
                        self.caro["o_player"] = sender
                        self.caro["turn"] = "X"
                        x_p = self.caro["x_player"]
                        started = True
                if started:
                    msg = f"⚔️ Trận Caro 8×8 bắt đầu: {x_p} (X) vs {sender} (O)!"
                    self.broadcast_all(f"[HỆ THỐNG] {msg}")
                    self.on_admin_event("sys", text=msg)
                    self._push_game_sync(open_tab="caro")
            elif gact == "move" and len(parts) >= 5:
                r, c = int(parts[3]), int(parts[4])
                announce = None
                changed = False
                with self.lock:
                    if self.caro["stage"] == "playing" and not self.caro["winner"]:
                        expected_mark = self.caro["turn"]
                        expected_player = (
                            self.caro["x_player"] if expected_mark == "X" else self.caro["o_player"]
                        )
                        if (
                            sender == expected_player
                            and 0 <= r < 8
                            and 0 <= c < 8
                            and not self.caro["board"][r][c]
                        ):
                            self.caro["board"][r][c] = expected_mark
                            changed = True
                            win = check_caro_winner(self.caro["board"], r, c, expected_mark)
                            if win:
                                self.caro["winner"] = expected_mark
                                self.caro["win_cells"] = win
                                self.caro["stage"] = "done"
                                self.scores[sender] = self.scores.get(sender, 0) + 10
                                announce = f"🏆 {sender} ({expected_mark}) thắng trận Caro 8×8! (+10 điểm)"
                            elif all(cell for row in self.caro["board"] for cell in row):
                                self.caro["winner"] = "DRAW"
                                self.caro["stage"] = "done"
                                announce = "🤝 Trận Caro 8×8 kết thúc hòa!"
                            else:
                                self.caro["turn"] = "O" if expected_mark == "X" else "X"
                if changed:
                    if announce:
                        self.broadcast_all(f"[HỆ THỐNG] {announce}")
                        self.on_admin_event("sys", text=announce)
                    self._push_game_sync()
            return True

        if gtype == "rps":
            if gact == "open":
                with self.lock:
                    self.rps = {
                        "stage": "picking",
                        "p1": sender,
                        "p2": "",
                        "p1_pick": "",
                        "p2_pick": "",
                        "status": f"{sender} mở kèo Oẳn Tù Tì! Chọn nước đi để đấu ngay.",
                    }
                msg = f"✊✌️🖐️ {sender} mở kèo Oẳn Tù Tì trong phòng!"
                self.broadcast_all(f"[HỆ THỐNG] {msg}")
                self.on_admin_event("sys", text=msg)
                self._push_game_sync(open_tab="rps")
            elif gact == "pick" and len(parts) >= 4:
                choice = parts[3]
                if choice not in RPS_BEATS:
                    return True
                outcome = None
                with self.lock:
                    if self.rps["stage"] != "picking":
                        self.rps = {
                            "stage": "picking",
                            "p1": sender,
                            "p2": "",
                            "p1_pick": choice,
                            "p2_pick": "",
                            "status": f"{sender} đã ra đòn bí mật! Ai dám nhận kèo?",
                        }
                    elif sender == self.rps["p1"]:
                        self.rps["p1_pick"] = choice
                        self.rps["status"] = f"{self.rps['p1']} đã chốt nước! Đang chờ đối thủ..."
                    elif not self.rps["p2"] or sender == self.rps["p2"]:
                        self.rps["p2"] = sender
                        self.rps["p2_pick"] = choice

                    if self.rps["p1_pick"] and self.rps["p2_pick"]:
                        p1, p2 = self.rps["p1"], self.rps["p2"]
                        c1, c2 = self.rps["p1_pick"], self.rps["p2_pick"]
                        if c1 == c2:
                            outcome = f"🤝 Oẳn Tù Tì: {p1} ({RPS_LABELS[c1]}) hòa {p2} ({RPS_LABELS[c2]})!"
                        elif RPS_BEATS[c1] == c2:
                            self.scores[p1] = self.scores.get(p1, 0) + 10
                            outcome = f"🏆 {p1} ({RPS_LABELS[c1]}) thắng {p2} ({RPS_LABELS[c2]})! (+10 điểm)"
                        else:
                            self.scores[p2] = self.scores.get(p2, 0) + 10
                            outcome = f"🏆 {p2} ({RPS_LABELS[c2]}) thắng {p1} ({RPS_LABELS[c1]})! (+10 điểm)"
                        self.rps = {
                            "stage": "idle",
                            "p1": "",
                            "p2": "",
                            "p1_pick": "",
                            "p2_pick": "",
                            "status": outcome,
                        }
                if outcome:
                    self.broadcast_all(f"[HỆ THỐNG] {outcome}")
                    self.on_admin_event("sys", text=outcome)
                self._push_game_sync()
            return True

        if gtype == "guess":
            if gact == "start":
                with self.lock:
                    self.guess_secret = random.randint(1, 100)
                    self.guess_active = True
                    self.guess_status = f"{sender} đã mở ván Đoán Số 1–100! Cả phòng cùng đoán nào!"
                self.broadcast_all(f"[HỆ THỐNG] 🎯 {self.guess_status}")
                self.on_admin_event("sys", text=f"🎯 {self.guess_status}")
                self._push_game_sync(open_tab="guess")
            elif gact == "try" and len(parts) >= 4:
                num = int(parts[3])
                won_msg = None
                with self.lock:
                    if not self.guess_active or self.guess_secret is None:
                        return True
                    secret = self.guess_secret
                    if num == secret:
                        self.guess_active = False
                        self.guess_secret = None
                        self.scores[sender] = self.scores.get(sender, 0) + 10
                        won_msg = f"🎯 {sender} đoán trúng phóc số bí mật {secret}! (+10 điểm)"
                        self.guess_status = won_msg
                    elif num < secret:
                        self.guess_status = f"{sender} đoán {num} → Số bí mật LỚN HƠN."
                    else:
                        self.guess_status = f"{sender} đoán {num} → Số bí mật NHỎ HƠN."
                if won_msg:
                    self.broadcast_all(f"[HỆ THỐNG] {won_msg}")
                    self.on_admin_event("sys", text=won_msg)
                self._push_game_sync()
            return True

        if gtype == "math":
            if gact == "start":
                op = random.choice(("+", "-", "×"))
                if op == "×":
                    a, b = random.randint(6, 19), random.randint(4, 14)
                    ans, expr = a * b, f"{a} × {b} = ?"
                elif op == "+":
                    a, b = random.randint(15, 75), random.randint(12, 65)
                    ans, expr = a + b, f"{a} + {b} = ?"
                else:
                    a, b = random.randint(35, 99), random.randint(11, 34)
                    ans, expr = a - b, f"{a} - {b} = ?"
                with self.lock:
                    self.math_qid += 1
                    self.math_expr = expr
                    self.math_answer = ans
                    self.math_status = f"{sender} ra đề: {expr} (Nhanh tay nhất +10đ!)"
                self.broadcast_all(f"[HỆ THỐNG] ⚡ Đố tính nhanh: {expr}")
                self.on_admin_event("sys", text=f"⚡ Đố tính nhanh: {expr}")
                self._push_game_sync(open_tab="math")
            elif gact == "ans" and len(parts) >= 5:
                qid, ans = int(parts[3]), int(parts[4])
                won_msg = None
                with self.lock:
                    if qid == self.math_qid and self.math_answer is not None and ans == self.math_answer:
                        self.scores[sender] = self.scores.get(sender, 0) + 10
                        won_msg = f"⚡ {sender} giải đúng nhanh nhất: {self.math_expr.replace('?', str(ans))} (+10 điểm)"
                        self.math_answer = None
                        self.math_status = won_msg
                if won_msg:
                    self.broadcast_all(f"[HỆ THỐNG] {won_msg}")
                    self.on_admin_event("sys", text=won_msg)
                    self._push_game_sync()
            return True

        return True


class GroupChatUdpModule:
    """Bài 3 (Buổi 2) + Kênh UDP Media Thời Gian Thực (Buổi 3)."""

    def __init__(self, hub: UnifiedHub) -> None:
        self.hub = hub
        self.assembler = UdpMediaAssembler(hub)
        self.lock = threading.RLock()

        # Cấu hình chung của node hiện tại: "idle" | "server" | "client"
        self.mode = "idle"
        self.media_transport = "udp"  # "udp" (mặc định, độ trễ cực thấp) | "tcp" (để đối chiếu)
        self.udp_drop_sim = 0.0
        self.port = 5002
        self.username = ""
        self.local_ep = "—"
        self.remote_ep = "—"
        self.udp_active = False
        self.error = ""

        # Trạng thái bộ đếm gói gửi cho node này
        self._aud_seq = 0
        self._vid_fid = 0
        self._live_fid = 0

        # Phía Server
        self.srv_tcp_sock: socket.socket | None = None
        self.srv_udp_sock: socket.socket | None = None
        self.srv_stop = threading.Event()
        self.clients_lock = threading.Lock()
        self.clients: dict[socket.socket, str] = {}
        self.name_to_sock: dict[str, tuple[socket.socket, threading.Lock, str]] = {}
        self.client_addrs: dict[socket.socket, str] = {}
        self.ready_clients: set[socket.socket] = set()
        self.udp_peers: dict[str, tuple[tuple[str, int], float]] = {}
        self.coordinator: RoomCoordinator | None = None

        # Phía Client
        self.cli_tcp_sock: socket.socket | None = None
        self.cli_udp_sock: socket.socket | None = None
        self.cli_send_lock = threading.Lock()
        self.cli_stop = threading.Event()
        self.cli_server_udp_addr: tuple[str, int] | None = None
        self.math_qid = 0

        # Trạng thái phòng hiển thị trên UI
        self.members: list[Any] = []
        self.call_users: list[dict[str, str]] = []
        self.live_state: dict[str, Any] = {"streamers": [], "watchers": {}, "flags": {}}
        self.game_state: dict[str, Any] | None = None

        self._push_state()

    def _push_state(self) -> None:
        self.hub.update_state(
            "group",
            mode=self.mode,
            active=self.mode in ("server", "client"),
            is_server=(self.mode == "server"),
            port=self.port,
            username="Admin" if self.mode == "server" else self.username,
            local_ep=self.local_ep,
            remote_ep=self.remote_ep,
            media_transport=self.media_transport,
            udp_active=self.udp_active,
            udp_drop_sim=self.udp_drop_sim,
            members=list(self.members),
            call_users=list(self.call_users),
            live=dict(self.live_state),
            game=self.game_state,
            error=self.error,
        )

    def get_metrics(self) -> dict[str, Any]:
        st = self.assembler.get_stats()
        with self.clients_lock:
            udp_peer_count = len(self.udp_peers) if self.mode == "server" else (1 if self.udp_active else 0)
        return {
            "mode": self.mode,
            "transport": self.media_transport,
            "udp_active": self.udp_active,
            "udp_peers": udp_peer_count,
            "udp_drop_sim": self.udp_drop_sim,
            **st,
        }

    def set_transport_options(self, transport: str | None = None, drop_sim: float | None = None) -> None:
        if transport in ("udp", "tcp"):
            self.media_transport = transport
            self.hub.add_log(
                "UDP-AV",
                f"Đã chuyển kênh truyền Voice/Video Group Chat sang: "
                f"{'UDP Real-time (Độ trễ thấp)' if transport == 'udp' else 'TCP Multiplexed (Chế độ cũ để đối chiếu)'}",
            )
        if drop_sim is not None:
            self.udp_drop_sim = max(0.0, min(50.0, float(drop_sim)))
        self._push_state()

    def stop_all(self, announce: bool = True) -> None:
        prev_mode = self.mode
        self.mode = "idle"
        self.srv_stop.set()
        self.cli_stop.set()

        # Đóng Client nếu có
        c_tcp, c_udp = self.cli_tcp_sock, self.cli_udp_sock
        self.cli_tcp_sock = None
        self.cli_udp_sock = None
        self.cli_server_udp_addr = None
        if c_tcp is not None and announce:
            try:
                with self.cli_send_lock:
                    send_line(c_tcp, "/quit")
            except OSError:
                pass
        safe_close(c_tcp)
        safe_close(c_udp)

        # Đóng Server nếu có
        with self.clients_lock:
            socks = list(self.clients.keys())
            self.clients.clear()
            self.name_to_sock.clear()
            self.client_addrs.clear()
            self.ready_clients.clear()
            self.udp_peers.clear()
        for s in socks:
            safe_close(s)

        s_tcp, s_udp = self.srv_tcp_sock, self.srv_udp_sock
        self.srv_tcp_sock = None
        self.srv_udp_sock = None
        safe_close(s_tcp)
        safe_close(s_udp)

        self.coordinator = None
        self.udp_active = False
        self.username = ""
        self.local_ep = "—"
        self.remote_ep = "—"
        self.members = []
        self.call_users = []
        self.live_state = {"streamers": [], "watchers": {}, "flags": {}}
        self.game_state = None
        self.assembler.reset()

        if prev_mode != "idle" and announce:
            self.hub.add_log("GROUP", f"Đã dừng phiên Group Chat ({prev_mode.upper()}).")
        self._push_state()

    # ==================================================================
    # CHẾ ĐỘ 1: SERVER PHÒNG CHAT (VAI TRÒ ADMIN + RELAY TCP & UDP)
    # ==================================================================
    def start_server(self, port: int = 5002) -> None:
        if not (1 <= port <= 65535):
            raise ValueError("Port phải nằm trong khoảng 1–65535.")
        self.stop_all(announce=False)

        tcp_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        tcp_srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        tcp_srv.bind(("0.0.0.0", port))
        tcp_srv.listen(MAX_CLIENTS)
        tcp_srv.settimeout(0.7)

        udp_srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        udp_srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            udp_srv.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 512 * 1024)
            udp_srv.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 512 * 1024)
        except OSError:
            pass
        udp_srv.bind(("0.0.0.0", port))
        udp_srv.settimeout(0.5)

        self.srv_stop = threading.Event()
        self.srv_tcp_sock = tcp_srv
        self.srv_udp_sock = udp_srv
        self.port = port
        self.mode = "server"
        self.username = "Admin"
        self.udp_active = True
        self.local_ep = f"TCP+UDP 0.0.0.0:{port}"
        self.remote_ep = "Đa kết nối (Phòng nhóm)"
        self.error = ""

        self.coordinator = RoomCoordinator(
            send_to_user=self._srv_send_to_user,
            broadcast_all=self._srv_broadcast_all,
            on_admin_event=self._on_admin_event,
            on_admin_media_b64=self._on_admin_media_b64,
        )
        self.game_state = self.coordinator.snapshot_game_state()
        self.hub.add_log(
            "GROUP",
            f"[GROUP SERVER] Đang chạy song song TCP:{port} (Chat/Control) & UDP:{port} (Voice/Video Real-time).",
        )
        self.hub.emit_event(
            "group",
            "sys",
            text=f"Server phòng chat đã mở tại cổng TCP & UDP {port} (Bạn là Admin).",
        )
        self._push_state()

        threading.Thread(
            target=self._srv_accept_loop, args=(tcp_srv, self.srv_stop), daemon=True
        ).start()
        threading.Thread(
            target=self._srv_udp_loop, args=(udp_srv, self.srv_stop), daemon=True
        ).start()

    def _snapshot_members(self) -> list[dict[str, str]]:
        with self.clients_lock:
            return [
                {"name": self.clients[s], "addr": self.client_addrs.get(s, "")}
                for s in self.ready_clients
                if s in self.clients
            ]

    def _online_names_for_who(self) -> list[str]:
        with self.clients_lock:
            names = [self.clients[s] for s in self.ready_clients if s in self.clients]
        return ["Admin"] + names

    def _srv_send_sock(self, sock: socket.socket, sock_lock: threading.Lock, raw_bytes: bytes) -> bool:
        try:
            with sock_lock:
                sock.sendall(raw_bytes)
            return True
        except OSError:
            self._srv_remove_client(sock, announce=True)
            return False

    def _srv_send_to_user(self, username: str, line: str) -> None:
        clean = line.replace("\r", " ").replace("\n", " ")
        encoded = (clean + "\n").encode(ENCODING)
        with self.clients_lock:
            entry = self.name_to_sock.get(username.casefold())
        if entry is not None:
            sock, slock, _ = entry
            self._srv_send_sock(sock, slock, encoded)

    def _srv_broadcast_all(self, line: str, exclude: socket.socket | None = None) -> None:
        # Encode UTF-8 đúng 1 lần duy nhất thay vì lặp lại N lần cho từng người nhận
        clean = line.replace("\r", " ").replace("\n", " ")
        encoded = (clean + "\n").encode(ENCODING)
        with self.clients_lock:
            targets = [
                (sock, self.name_to_sock[self.clients[sock].casefold()][1])
                for sock in self.ready_clients
                if sock is not exclude
                and sock in self.clients
                and self.clients[sock].casefold() in self.name_to_sock
            ]
        dead: list[socket.socket] = []
        for sock, slock in targets:
            try:
                with slock:
                    sock.sendall(encoded)
            except OSError:
                dead.append(sock)
        for sock in dead:
            self._srv_remove_client(sock, announce=True)

    def _srv_sync_users(self) -> None:
        members = self._snapshot_members()
        self.members = members
        names = [m["name"] for m in members]
        self._srv_broadcast_all("USERS|" + ",".join(names))
        self._push_state()

    def _srv_remove_client(self, sock: socket.socket, announce: bool = True) -> None:
        with self.clients_lock:
            username = self.clients.pop(sock, None)
            self.client_addrs.pop(sock, None)
            was_ready = sock in self.ready_clients
            self.ready_clients.discard(sock)
            if username:
                self.name_to_sock.pop(username.casefold(), None)
                self.udp_peers.pop(username, None)
        safe_close(sock)

        if username and was_ready and announce and self.mode == "server":
            if self.coordinator is not None:
                self.coordinator.on_member_left(username)
            msg = f"{username} đã rời phòng."
            self.hub.add_log("GROUP", f"[LEAVE] {username}")
            self.hub.emit_event("group", "sys", text=msg)
            self._srv_broadcast_all(f"[HỆ THỐNG] {msg}")
            self._srv_sync_users()

    def _on_admin_event(self, kind: str, **payload: Any) -> None:
        if kind == "gstate":
            self.game_state = payload["data"]
            self._push_state()
        elif kind == "call_users":
            self.call_users = payload["users"]
            self._push_state()
        elif kind == "live_sync":
            self.live_state = payload["data"]
            self._push_state()
        else:
            self.hub.emit_event("group", kind, **payload)

    def _on_admin_media_b64(self, kind: str, sender: str, b64: str) -> None:
        if kind == "aud":
            self.hub.push_audio_b64("group", sender, b64)
        else:
            self.hub.push_frame_b64("group", kind, sender, b64)

    def _srv_accept_loop(self, srv: socket.socket, stop_ev: threading.Event) -> None:
        while not stop_ev.is_set():
            try:
                conn, addr = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            enable_tcp_nodelay(conn)
            threading.Thread(
                target=self._srv_handle_client, args=(conn, addr, stop_ev), daemon=True
            ).start()

    def _srv_handle_client(
        self, client_socket: socket.socket, client_address: tuple[str, int], stop_ev: threading.Event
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
                send_line(
                    client_socket,
                    "ERROR|Tên phải có 1-20 ký tự, không trùng 'Admin' và không chứa '|', ','.",
                )
                return

            sock_lock = threading.Lock()
            with self.clients_lock:
                if username.casefold() in self.name_to_sock:
                    err = "ERROR|Tên này đang được sử dụng."
                elif len(self.clients) >= MAX_CLIENTS:
                    err = "ERROR|Phòng chat đã đầy."
                else:
                    err = None
                    self.clients[client_socket] = username
                    self.client_addrs[client_socket] = peer
                    self.name_to_sock[username.casefold()] = (client_socket, sock_lock, username)

            if err is not None:
                send_line(client_socket, err)
                return

            client_socket.settimeout(None)
            with sock_lock:
                send_line(
                    client_socket,
                    f"OK|Chào mừng {username}! Hỗ trợ /who (xem người online), /help, /dm <tên>|<nội dung>, /quit.",
                )

            with self.clients_lock:
                if client_socket not in self.clients:
                    return
                self.ready_clients.add(client_socket)
                joined = True

            self.hub.add_log("GROUP", f"[JOIN] {username} ({peer}) đã vào phòng.")
            self.hub.emit_event("group", "sys", text=f"{username} đã vào phòng ({peer}).")
            self._srv_sync_users()
            if self.coordinator is not None:
                self.coordinator.sync_new_member(username)
            self._srv_broadcast_all(
                f"[HỆ THỐNG] {username} đã vào phòng.", exclude=client_socket
            )

            while not stop_ev.is_set():
                message = reader.readline(ENCODING)
                if message is None:
                    break
                message = message.strip()
                if not message:
                    continue
                low = message.lower()
                if low == "/quit":
                    break

                # Lệnh /who chuẩn Nâng cao C Buổi 2: trả riêng danh sách người online cho client hỏi
                if low == "/who":
                    online_list = self._online_names_for_who()
                    reply = f"[HỆ THỐNG] Thành viên đang online ({len(online_list)}): {', '.join(online_list)}"
                    self._srv_send_to_user(username, reply)
                    self.hub.add_log(
                        "GROUP",
                        f"[NC_C /who] {username} hỏi danh sách online → trả riêng ({len(online_list)} người): {', '.join(online_list)}",
                    )
                    continue

                if low == "/help":
                    self._srv_send_to_user(
                        username,
                        "[HỆ THỐNG] Lệnh phòng chat: /who (xem danh sách online riêng), /dm <tên>|<tin nhắn>, /help, /quit.",
                    )
                    continue

                if self.coordinator is not None:
                    if self.coordinator.handle_call_proto(username, message):
                        continue
                    if self.coordinator.handle_game_proto(username, message):
                        continue

                if message.startswith("/dm "):
                    rest = message[4:]
                    if "|" not in rest:
                        self._srv_send_to_user(
                            username, "[HỆ THỐNG] Cú pháp nhắn riêng: /dm <tên>|<nội dung>"
                        )
                        continue
                    target_raw, dm_body = rest.split("|", 1)
                    target_raw, dm_body = target_raw.strip(), dm_body.strip()
                    if not target_raw or not dm_body:
                        continue
                    if target_raw.casefold() == "admin":
                        self.hub.emit_event(
                            "group", "msg", sender=username, text=dm_body, is_me=False, is_dm=True
                        )
                        continue
                    with self.clients_lock:
                        target_entry = self.name_to_sock.get(target_raw.casefold())
                    if target_entry is None:
                        self._srv_send_to_user(
                            username,
                            f"[HỆ THỐNG] Không tìm thấy thành viên '{target_raw}' đang online.",
                        )
                        continue
                    t_sock, t_lock, actual_name = target_entry
                    self._srv_send_sock(
                        t_sock,
                        t_lock,
                        f"[Riêng từ {username}] {dm_body}\n".encode(ENCODING),
                    )
                    self.hub.emit_event(
                        "group",
                        "msg",
                        sender=f"{username} → @{actual_name}",
                        text=dm_body,
                        is_me=False,
                        is_dm=True,
                    )
                    continue

                chat_line = f"[{username}] {message}"
                self.hub.add_log("GROUP", chat_line)
                self.hub.emit_event(
                    "group", "msg", sender=username, text=message, is_me=False, is_dm=False
                )
                self._srv_broadcast_all(chat_line, exclude=client_socket)
        except (ConnectionError, OSError, TimeoutError, ValueError) as exc:
            if not stop_ev.is_set():
                self.hub.add_log("GROUP", f"[LỖI CLIENT {peer}] {exc}")
        finally:
            self._srv_remove_client(client_socket, announce=joined)

    def _srv_udp_loop(self, udp_sock: socket.socket, stop_ev: threading.Event) -> None:
        """Nhận UDP datagram `GAV1` và chuyển tiếp non-blocking O(1) tới các thành viên đang nghe/xem."""
        hdr_size = GAV_HDR.size
        while not stop_ev.is_set():
            try:
                packet, addr = udp_sock.recvfrom(65535)
            except (socket.timeout, ConnectionResetError):
                continue
            except OSError:
                break

            if len(packet) < hdr_size or packet[:4] != GAV_MAGIC:
                continue

            _, ptype, slen, seq, chunk_idx, total_chunks = GAV_HDR.unpack(packet[:hdr_size])
            if len(packet) < hdr_size + slen:
                continue
            raw_sender = packet[hdr_size : hdr_size + slen].decode(ENCODING, errors="ignore")
            payload = packet[hdr_size + slen :]

            # Xác thực tên thành viên hợp lệ đang online
            with self.clients_lock:
                entry = self.name_to_sock.get(raw_sender.casefold())
                if entry is None:
                    continue
                canonical_sender = entry[2]
                is_new_udp = canonical_sender not in self.udp_peers
                self.udp_peers[canonical_sender] = (addr, time.monotonic())

            if is_new_udp:
                self.hub.add_log(
                    "UDP-AV",
                    f"Đã đăng ký endpoint UDP thời gian thực cho @{canonical_sender} tại {addr[0]}:{addr[1]}.",
                )

            if ptype == PTYPE_HELLO:
                ack = GAV_HDR.pack(GAV_MAGIC, PTYPE_HELLO_ACK, 0, seq, 0, 1)
                try:
                    udp_sock.sendto(ack, addr)
                except OSError:
                    pass
                continue

            coord = self.coordinator
            if coord is None:
                continue

            targets = coord.media_targets_for(ptype, canonical_sender)
            if not targets:
                continue

            now = time.monotonic()
            with self.clients_lock:
                peer_addrs = [
                    self.udp_peers[t][0]
                    for t in targets
                    if t != "Admin"
                    and t in self.udp_peers
                    and (now - self.udp_peers[t][1]) < 20.0
                ]

            # Fan-out nguyên gói UDP nhị phân (không decode/encode lại chuỗi, không giữ lock!)
            for p_addr in peer_addrs:
                try:
                    udp_sock.sendto(packet, p_addr)
                    self.assembler.inc_tx(1)
                except OSError:
                    pass

            if "Admin" in targets:
                self.assembler.ingest_packet(
                    ptype,
                    canonical_sender,
                    seq,
                    chunk_idx,
                    total_chunks,
                    payload,
                    drop_rate_pct=self.udp_drop_sim,
                )

    # ==================================================================
    # CHẾ ĐỘ 2: CLIENT THÀNH VIÊN (TCP CHAT + UDP MEDIA REAL-TIME)
    # ==================================================================
    def join_client(self, host: str, port: int, username: str) -> None:
        host = (host or "").strip() or "127.0.0.1"
        username = (username or "").strip()
        if not username:
            raise ValueError("Bạn chưa nhập tên hiển thị.")
        if not (1 <= port <= 65535):
            raise ValueError(f"Port không hợp lệ ({port}).")

        self.stop_all(announce=False)

        tcp_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        tcp_sock.settimeout(8.0)
        try:
            tcp_sock.connect((host, port))
        except OSError as exc:
            safe_close(tcp_sock)
            err = format_connect_error(exc, host, port, 8.0)
            self.error = err
            self._push_state()
            raise RuntimeError(err) from exc

        enable_tcp_nodelay(tcp_sock)
        reader = BufferedLineReader(tcp_sock, max_bytes=MAX_LINE_BYTES)
        prompt = reader.readline(ENCODING)
        if prompt != "NAME?":
            safe_close(tcp_sock)
            err = "Server không phản hồi đúng giao thức Group Chat (NAME?)."
            self.error = err
            self._push_state()
            raise RuntimeError(err)

        send_line(tcp_sock, username)
        result = reader.readline(ENCODING)
        if result is None:
            safe_close(tcp_sock)
            raise RuntimeError("Server đóng kết nối trước khi hoàn tất đăng nhập.")
        if result.startswith("ERROR|"):
            safe_close(tcp_sock)
            err = result.split("|", 1)[1]
            self.error = err
            self._push_state()
            raise RuntimeError(err)
        if not result.startswith("OK|"):
            safe_close(tcp_sock)
            raise RuntimeError(f"Phản hồi đăng nhập lạ: {result}")

        tcp_sock.settimeout(None)
        udp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            udp_sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 512 * 1024)
            udp_sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 512 * 1024)
        except OSError:
            pass
        udp_sock.bind(("0.0.0.0", 0))
        udp_sock.settimeout(0.5)

        stop_ev = threading.Event()
        self.cli_stop = stop_ev
        self.cli_tcp_sock = tcp_sock
        self.cli_udp_sock = udp_sock
        self.cli_server_udp_addr = (host, port)
        self.mode = "client"
        self.port = port
        self.username = username
        self.udp_active = False
        self.local_ep = f"TCP {format_endpoint(tcp_sock.getsockname())} | UDP :{udp_sock.getsockname()[1]}"
        self.remote_ep = f"{host}:{port}"
        self.members = [username]
        self.error = ""

        welcome = result.split("|", 1)[1]
        self.hub.add_log(
            "GROUP",
            f"[CLIENT @{username}] Đã vào phòng {host}:{port} ({self.local_ep}).",
        )
        self.hub.emit_event("group", "sys", text=welcome)
        self._push_state()

        threading.Thread(
            target=self._cli_tcp_recv_loop, args=(tcp_sock, reader, stop_ev), daemon=True
        ).start()
        threading.Thread(
            target=self._cli_udp_heartbeat_loop, args=(udp_sock, (host, port), username, stop_ev), daemon=True
        ).start()
        threading.Thread(
            target=self._cli_udp_recv_loop, args=(udp_sock, stop_ev), daemon=True
        ).start()

    def _cli_send_proto(self, line: str) -> bool:
        sock = self.cli_tcp_sock
        if sock is None:
            return False
        try:
            with self.cli_send_lock:
                send_line(sock, line)
            return True
        except OSError:
            return False

    def _cli_udp_heartbeat_loop(
        self,
        udp_sock: socket.socket,
        server_addr: tuple[str, int],
        username: str,
        stop_ev: threading.Event,
    ) -> None:
        hb_seq = 0
        while not stop_ev.is_set():
            for pkt in pack_gav_chunks(PTYPE_HELLO, username, hb_seq, b""):
                try:
                    udp_sock.sendto(pkt, server_addr)
                except OSError:
                    return
            hb_seq = (hb_seq + 1) & 0xFFFFFFFF
            stop_ev.wait(1.5)

    def _cli_udp_recv_loop(self, udp_sock: socket.socket, stop_ev: threading.Event) -> None:
        hdr_size = GAV_HDR.size
        while not stop_ev.is_set():
            try:
                packet, _ = udp_sock.recvfrom(65535)
            except (socket.timeout, ConnectionResetError):
                continue
            except OSError:
                break

            if len(packet) < hdr_size or packet[:4] != GAV_MAGIC:
                continue
            _, ptype, slen, seq, chunk_idx, total_chunks = GAV_HDR.unpack(packet[:hdr_size])
            if ptype == PTYPE_HELLO_ACK:
                if not self.udp_active:
                    self.udp_active = True
                    self.hub.add_log(
                        "UDP-AV",
                        f"Kênh UDP Media tới {self.remote_ep} đã thông suốt (HELLO_ACK nhận thành công).",
                    )
                    self._push_state()
                continue

            if len(packet) < hdr_size + slen:
                continue
            sender = packet[hdr_size : hdr_size + slen].decode(ENCODING, errors="ignore")
            payload = packet[hdr_size + slen :]
            self.assembler.ingest_packet(
                ptype,
                sender,
                seq,
                chunk_idx,
                total_chunks,
                payload,
                drop_rate_pct=self.udp_drop_sim,
            )

    def _cli_tcp_recv_loop(
        self, sock: socket.socket, reader: BufferedLineReader, stop_ev: threading.Event
    ) -> None:
        try:
            while not stop_ev.is_set():
                raw = reader.readline(ENCODING)
                if raw is None:
                    if not stop_ev.is_set():
                        self.hub.emit_event("group", "sys", text="Server đã đóng kết nối.")
                    break
                if raw.startswith("USERS|"):
                    self.members = [n for n in raw.split("|", 1)[1].split(",") if n]
                    self._push_state()
                elif raw.startswith("GSTATE|"):
                    gdata = json.loads(raw[7:])
                    self.math_qid = int(gdata.get("math", {}).get("qid", 0))
                    self.game_state = gdata
                    self._push_state()
                elif raw.startswith("GOPEN|"):
                    self.hub.emit_event("group", "open_game", tab=raw[6:])
                elif raw.startswith("CALL_USERS|"):
                    encoded = raw[11:]
                    users = []
                    for item in encoded.split(","):
                        if ":" in item:
                            n, m = item.split(":", 1)
                            users.append({"name": n, "mode": m})
                    self.call_users = users
                    self._push_state()
                elif raw.startswith("LIVE_SYNC|"):
                    self.live_state = json.loads(raw[10:])
                    self._push_state()
                elif raw.startswith("AV_AUD|"):
                    parts = raw.split("|", 2)
                    if len(parts) == 3:
                        self.hub.push_audio_b64("group", parts[1], parts[2])
                elif raw.startswith("AV_VID|"):
                    parts = raw.split("|", 2)
                    if len(parts) == 3:
                        self.hub.push_frame_b64("group", "vid", parts[1], parts[2])
                elif raw.startswith("AV_LIVE|"):
                    parts = raw.split("|", 2)
                    if len(parts) == 3:
                        self.hub.push_frame_b64("group", "live", parts[1], parts[2])
                elif raw.startswith("[HỆ THỐNG]"):
                    txt = raw.removeprefix("[HỆ THỐNG]").strip()
                    self.hub.add_log("GROUP", f"[HỆ THỐNG] {txt}")
                    self.hub.emit_event("group", "sys", text=txt)
                elif raw.startswith("[Riêng từ ") and "] " in raw:
                    sender, body = raw[len("[Riêng từ ") :].split("] ", 1)
                    self.hub.emit_event("group", "msg", sender=sender, text=body, is_me=False, is_dm=True)
                elif raw.startswith("[") and "] " in raw:
                    sender, body = raw[1:].split("] ", 1)
                    self.hub.emit_event("group", "msg", sender=sender, text=body, is_me=False, is_dm=False)
                else:
                    self.hub.emit_event("group", "sys", text=raw)
        except (OSError, ValueError) as exc:
            if not stop_ev.is_set():
                self.hub.emit_event("group", "sys", text=f"Mất kết nối tới Server: {exc}")
        finally:
            if self.cli_tcp_sock is sock and not stop_ev.is_set():
                self.stop_all(announce=False)

    # ==================================================================
    # GỬI MEDIA NHỊ PHÂN (AUDIO PCM / VIDEO JPEG / LIVE JPEG) QUA UDP HOẶC TCP
    # ==================================================================
    def send_local_media_binary(self, kind: str, raw_bytes: bytes) -> None:
        if self.mode == "idle":
            return
        me = "Admin" if self.mode == "server" else self.username
        use_udp = self.media_transport == "udp" and (
            self.mode == "server" or (self.cli_udp_sock is not None and self.cli_server_udp_addr is not None)
        )

        if kind == "vid_off":
            if use_udp:
                self._emit_udp_packets(PTYPE_VID_OFF, me, 0, b"")
            self._send_control_line("AV_VID|")
            return

        if kind == "live_stop":
            if use_udp:
                self._emit_udp_packets(PTYPE_LIVE_OFF, me, 0, b"")
            self._send_control_line("LIVE_STOP")
            return

        if not raw_bytes:
            return

        if not use_udp:
            # Chế độ TCP Legacy để đối chiếu độ trễ với UDP
            b64 = base64.b64encode(raw_bytes).decode("ascii")
            prefix = {"aud": "AV_AUD", "vid": "AV_VID", "live": "AV_LIVE"}.get(kind)
            if prefix:
                self._send_control_line(f"{prefix}|{b64}")
            return

        if kind == "aud":
            # Tách thành các gói UDP 32 ms (1024 byte) dưới ngưỡng MTU Wi-Fi
            for offset in range(0, len(raw_bytes), AUDIO_SLICE_BYTES):
                part = raw_bytes[offset : offset + AUDIO_SLICE_BYTES]
                if not part:
                    continue
                self._aud_seq = (self._aud_seq + 1) & 0xFFFFFFFF
                self._emit_udp_packets(PTYPE_AUD, me, self._aud_seq, part)
        elif kind == "vid":
            self._vid_fid = (self._vid_fid + 1) & 0xFFFFFFFF
            self._emit_udp_packets(PTYPE_VID, me, self._vid_fid, raw_bytes)
        elif kind == "live":
            self._live_fid = (self._live_fid + 1) & 0xFFFFFFFF
            self._emit_udp_packets(PTYPE_LIVE, me, self._live_fid, raw_bytes)

    def _emit_udp_packets(self, ptype: int, sender: str, seq: int, payload: bytes) -> None:
        packets = pack_gav_chunks(ptype, sender, seq, payload)
        if self.mode == "client":
            u_sock = self.cli_udp_sock
            dest = self.cli_server_udp_addr
            if u_sock is None or dest is None:
                return
            for pkt in packets:
                try:
                    u_sock.sendto(pkt, dest)
                    self.assembler.inc_tx(1)
                except OSError:
                    break
        elif self.mode == "server":
            u_sock = self.srv_udp_sock
            coord = self.coordinator
            if u_sock is None or coord is None:
                return
            targets = coord.media_targets_for(ptype, "Admin")
            if not targets:
                return
            now = time.monotonic()
            with self.clients_lock:
                peer_addrs = [
                    self.udp_peers[t][0]
                    for t in targets
                    if t in self.udp_peers and (now - self.udp_peers[t][1]) < 20.0
                ]
            for pkt in packets:
                for p_addr in peer_addrs:
                    try:
                        u_sock.sendto(pkt, p_addr)
                        self.assembler.inc_tx(1)
                    except OSError:
                        pass

    def _send_control_line(self, proto_line: str) -> bool:
        if self.mode == "server" and self.coordinator is not None:
            self.coordinator.handle_call_proto("Admin", proto_line)
            return True
        if self.mode == "client":
            return self._cli_send_proto(proto_line)
        return False

    # ==================================================================
    # XỬ LÝ HÀNH ĐỘNG TỪ GIAO DIỆN WEB (CHAT, /WHO, CALL, LIVE, GAME)
    # ==================================================================
    def handle_action(self, payload: dict[str, Any]) -> dict[str, Any]:
        act = payload.get("action")

        if act == "start_server":
            port = int(payload.get("port", 5002))
            self.start_server(port)
            return {"ok": True}

        if act == "join_client":
            host = str(payload.get("host") or "127.0.0.1")
            port = int(payload.get("port", 5002))
            username = str(payload.get("username") or "")
            self.join_client(host, port, username)
            return {"ok": True}

        if act == "leave_or_stop":
            self.stop_all(announce=True)
            return {"ok": True}

        if act == "set_transport":
            self.set_transport_options(
                transport=payload.get("transport"),
                drop_sim=payload.get("drop_sim"),
            )
            return {"ok": True}

        if self.mode == "idle":
            raise RuntimeError("Phòng Group Chat chưa khởi động hoặc chưa kết nối.")

        if act == "send_chat":
            text = str(payload.get("text") or "").strip()
            target = payload.get("target")
            if not text:
                return {"ok": False}

            low = text.lower()
            if self.mode == "client":
                if low == "/quit":
                    self.stop_all(announce=True)
                    return {"ok": True}
                if target:
                    if self._cli_send_proto(f"/dm {target}|{text}"):
                        self.hub.emit_event(
                            "group", "msg", sender=f"Bạn → @{target}", text=text, is_me=True, is_dm=True
                        )
                        return {"ok": True}
                else:
                    if self._cli_send_proto(text):
                        # Không in lặp câu lệnh hệ thống /who, /help như tin chat thường
                        if low not in ("/who", "/help"):
                            self.hub.emit_event(
                                "group",
                                "msg",
                                sender=f"Bạn ({self.username})",
                                text=text,
                                is_me=True,
                                is_dm=False,
                            )
                        return {"ok": True}
                raise RuntimeError("Không gửi được tin tới Server.")

            # Phía Server (Admin)
            if low == "/who" and not target:
                names = self._online_names_for_who()
                reply = f"Thành viên đang online ({len(names)}): {', '.join(names)}"
                self.hub.add_log("GROUP", f"[ADMIN /who] {reply}")
                self.hub.emit_event("group", "sys", text=reply)
                return {"ok": True}

            if target:
                with self.clients_lock:
                    entry = self.name_to_sock.get(str(target).casefold())
                if entry is None:
                    self.hub.emit_event("group", "sys", text=f"Thành viên '{target}' không còn online.")
                    return {"ok": False}
                t_sock, t_lock, actual_name = entry
                self._srv_send_sock(t_sock, t_lock, f"[Riêng từ Admin] {text}\n".encode(ENCODING))
                self.hub.emit_event(
                    "group", "msg", sender=f"Admin → @{actual_name}", text=text, is_me=True, is_dm=True
                )
                return {"ok": True}

            self.hub.emit_event("group", "msg", sender="Admin (Server)", text=text, is_me=True, is_dm=False)
            self._srv_broadcast_all(f"[Admin] {text}")
            return {"ok": True}

        if act == "send_system" and self.mode == "server":
            text = str(payload.get("text") or "").strip()
            if not text:
                return {"ok": False}
            self.hub.emit_event("group", "sys", text=text)
            self._srv_broadcast_all(f"[HỆ THỐNG] {text}")
            return {"ok": True}

        if act == "kick" and self.mode == "server":
            target = str(payload.get("target") or "").strip()
            with self.clients_lock:
                entry = self.name_to_sock.get(target.casefold())
            if entry is not None:
                self._srv_remove_client(entry[0], announce=True)
                return {"ok": True}
            return {"ok": False}

        # Các lệnh điều khiển Call & Livestream
        proto_map: dict[str, str] = {}
        if act == "call_join":
            m = "video" if payload.get("mode") == "video" else "voice"
            proto_map[act] = f"CALL_JOIN|{m}"
        elif act == "call_leave":
            proto_map[act] = "CALL_LEAVE"
        elif act == "live_start":
            proto_map[act] = "LIVE_START"
        elif act == "live_stop":
            proto_map[act] = "LIVE_STOP"
        elif act == "live_watch":
            proto_map[act] = f"LIVE_WATCH|{str(payload.get('streamer') or '').strip()}"
        elif act == "live_unwatch":
            proto_map[act] = f"LIVE_UNWATCH|{str(payload.get('streamer') or '').strip()}"
        elif act == "voice_state":
            m = "1" if payload.get("muted") else "0"
            c = "1" if payload.get("cam") else "0"
            proto_map[act] = f"VSTATE|{m}|{c}"

        if act in proto_map:
            return {"ok": self._send_control_line(proto_map[act])}

        # Các lệnh Minigames
        game_cmd: str | None = None
        if act == "game_caro_open":
            game_cmd = "GAME|caro|open"
        elif act == "game_caro_accept":
            game_cmd = "GAME|caro|accept"
        elif act == "game_caro_move":
            game_cmd = f"GAME|caro|move|{int(payload['r'])}|{int(payload['c'])}"
        elif act == "game_rps_open":
            game_cmd = "GAME|rps|open"
        elif act == "game_rps_pick":
            game_cmd = f"GAME|rps|pick|{payload.get('choice', '')}"
        elif act == "game_guess_start":
            game_cmd = "GAME|guess|start"
        elif act == "game_guess_try":
            game_cmd = f"GAME|guess|try|{int(str(payload.get('num', '')).strip())}"
        elif act == "game_math_start":
            game_cmd = "GAME|math|start"
        elif act == "game_math_ans":
            ans = int(str(payload.get("ans", "")).strip())
            qid = self.coordinator.math_qid if (self.mode == "server" and self.coordinator) else self.math_qid
            game_cmd = f"GAME|math|ans|{qid}|{ans}"

        if game_cmd is not None:
            if self.mode == "server" and self.coordinator is not None:
                self.coordinator.handle_game_proto("Admin", game_cmd)
                return {"ok": True}
            return {"ok": self._cli_send_proto(game_cmd)}

        return {"ok": False}
