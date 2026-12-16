"""Shared Voice/Video Call Room + Multiplayer Minigames + UI cho Bài 3 (Group Chat TCP)."""

from __future__ import annotations

import json
import random
import threading
from typing import Any, Callable

from ui_app import AV_ENGINE_JS, COMMON_CLIENT_JS, DESIGN_SYSTEM_CSS, MINIGAME_JS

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


class RoomCoordinator:
    """Điều phối phòng Voice/Video và các Minigames cho 03_group_chat trên phía Server."""

    def __init__(
        self,
        send_to_user: Callable[[str, str], None],
        broadcast_all: Callable[[str], None],
        on_admin_event: Callable[..., None],
        on_admin_media: Callable[..., None],
        on_ingress_stats: Callable[[int, int], None] | None = None,
        send_media_to_user: Callable[[str, str, str, int, str], None] | None = None,
    ) -> None:
        self.send_to_user = send_to_user
        self.send_media_to_user = send_media_to_user
        self.broadcast_all = broadcast_all
        self.on_admin_event = on_admin_event
        self.on_admin_media = on_admin_media
        self.on_ingress_stats = on_ingress_stats
        self.lock = threading.Lock()
        self.ingress_drop_rate = 0.0
        self.ingress_accepted = 0
        self.ingress_dropped = 0

        self.call_members: dict[str, str] = {}  # username -> "voice" | "video"
        self.voice_flags: dict[str, dict[str, bool]] = {}  # username -> {muted, cam, live}
        self.live_streamers: set[str] = set()
        self.live_watchers: dict[str, set[str]] = {}  # streamer -> watcher usernames
        self.live_unwatched: dict[str, set[str]] = {}  # streamer -> call members who clicked unwatch
        self.scores: dict[str, int] = {}

        # Caro state
        self.caro: dict[str, Any] = self._empty_caro()

        # RPS state
        self.rps: dict[str, Any] = {
            "stage": "idle",  # idle | picking
            "p1": "",
            "p2": "",
            "p1_pick": "",
            "p2_pick": "",
            "status": "Chưa có kèo Oẳn Tù Tì nào.",
        }

        # Guess & Math state
        self.guess_secret: int | None = None
        self.guess_active = False
        self.guess_status = "Bấm 'Ván mới' để cả phòng cùng đoán số từ 1 đến 100!"
        self.math_qid = 0
        self.math_expr = ""
        self.math_answer: int | None = None
        self.math_status = "Bấm 'Câu mới' để cả phòng đua tính nhanh!"

    def _empty_caro(self) -> dict[str, Any]:
        return {
            "stage": "idle",  # idle | waiting | playing | done
            "x_player": "",
            "o_player": "",
            "turn": "X",
            "board": [[""] * 8 for _ in range(8)],
            "winner": "",
            "win_cells": [],
        }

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
            "server_drop_rate": self.ingress_drop_rate,
        }

    def sync_call_state(self) -> None:
        self._push_call_sync()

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
        call_peers: list[str] = []
        with self.lock:
            if username in self.call_members:
                call_peers = [m for m in self.call_members if m != username]
                del self.call_members[username]
                changed_call = True
            if username in self.voice_flags:
                del self.voice_flags[username]
                changed_call = True
            if username in self.live_streamers:
                self.live_streamers.discard(username)
                watchers = self.live_watchers.pop(username, set())
                stopped_watchers = list((watchers | set(call_peers)) - {username})
                self.live_unwatched.pop(username, None)
                changed_call = True
            for wset in self.live_watchers.values():
                if username in wset:
                    wset.discard(username)
                    changed_call = True
            for uset in self.live_unwatched.values():
                uset.discard(username)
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
        if call_peers:
            self._relay_media("vid", username, "", call_peers)
        if stopped_watchers:
            self._relay_media("live", username, "", stopped_watchers)
        if changed_call:
            self._push_call_sync()
        if changed_game:
            self._push_game_sync()

    def _should_drop_client_pkt(self, sender: str) -> bool:
        if sender == "Admin" or self.ingress_drop_rate <= 0.0:
            if sender != "Admin":
                self.ingress_accepted += 1
            return False
        dropped = self.ingress_drop_rate >= 100.0 or (random.random() * 100.0) < self.ingress_drop_rate
        if dropped:
            self.ingress_dropped += 1
        else:
            self.ingress_accepted += 1
        if self.on_ingress_stats is not None:
            self.on_ingress_stats(self.ingress_accepted, self.ingress_dropped)
        return dropped

    def _dispatch_user_media(self, target: str, media_kind: str, sender: str, fid: int, line: str) -> None:
        if self.send_media_to_user is not None:
            self.send_media_to_user(target, media_kind, sender, fid, line)
        else:
            self.send_to_user(target, line)

    def _relay_media(self, kind: str, sender: str, b64: str, targets: list[str]) -> None:
        proto = f"AV_{kind.upper()}"
        out_line = f"{proto}|{sender}|{b64}"
        m_kind = f"{kind}_clear" if (kind in ("vid", "live") and not b64) else kind
        for target in targets:
            if target == "Admin":
                self.on_admin_media(kind, sender, b64)
            else:
                self._dispatch_user_media(target, m_kind, sender, 0, out_line)

    def _request_keyframe_from(self, target_sender: str, requester: str, stream_id: int) -> None:
        if not target_sender or target_sender == requester:
            return
        if target_sender == "Admin":
            self.on_admin_media("keyreq", requester, "", stream_id=stream_id)
        else:
            self._dispatch_user_media(target_sender, "keyreq", requester, stream_id, f"AV_KEYREQ|{requester}|{stream_id}")

    def handle_call_proto(self, sender: str, line: str) -> bool:
        if line.startswith("CALL_JOIN|"):
            mode = "video" if line.split("|", 1)[1] == "video" else "voice"
            existing_cams: list[str] = []
            existing_lives: list[str] = []
            with self.lock:
                self.call_members[sender] = mode
                flags = self.voice_flags.setdefault(sender, {"muted": False, "cam": mode == "video", "live": False})
                flags["cam"] = mode == "video"
                flags["live"] = sender in self.live_streamers
                for m, f in self.voice_flags.items():
                    if m != sender and f.get("cam"):
                        existing_cams.append(m)
                for s in self.live_streamers:
                    if s != sender:
                        existing_lives.append(s)
            self._push_call_sync()
            for m in existing_cams:
                self._request_keyframe_from(m, sender, 0)
            for s in existing_lives:
                self._request_keyframe_from(s, sender, 1)
            msg = f"{sender} đã tham gia kênh {'Video' if mode == 'video' else 'Thoại'}."
            self.broadcast_all(f"[HỆ THỐNG] {msg}")
            self.on_admin_event("sys", text=msg)
            return True

        if line == "CALL_LEAVE":
            removed = False
            stopped_watchers: list[str] = []
            call_peers: list[str] = []
            with self.lock:
                if sender in self.call_members:
                    call_peers = [m for m in self.call_members if m != sender]
                    del self.call_members[sender]
                    removed = True
                if sender in self.voice_flags:
                    del self.voice_flags[sender]
                    removed = True
                if sender in self.live_streamers:
                    self.live_streamers.discard(sender)
                    watchers = self.live_watchers.pop(sender, set())
                    stopped_watchers = list((watchers | set(call_peers)) - {sender})
                    self.live_unwatched.pop(sender, None)
                    removed = True
                for uset in self.live_unwatched.values():
                    uset.discard(sender)
            if removed:
                if call_peers:
                    self._relay_media("vid", sender, "", call_peers)
                if stopped_watchers:
                    self._relay_media("live", sender, "", stopped_watchers)
                self._push_call_sync()
                msg = f"{sender} đã rời kênh thoại."
                self.broadcast_all(f"[HỆ THỐNG] {msg}")
                self.on_admin_event("sys", text=msg)
            return True

        if line.startswith("VSTATE|"):
            parts = line.split("|")
            if len(parts) >= 3:
                cam_turned_off_peers: list[str] = []
                with self.lock:
                    flags = self.voice_flags.setdefault(sender, {"muted": False, "cam": False, "live": False})
                    was_cam = bool(flags.get("cam"))
                    now_cam = parts[2] == "1"
                    flags["muted"] = parts[1] == "1"
                    flags["cam"] = now_cam
                    flags["live"] = sender in self.live_streamers
                    if was_cam and not now_cam:
                        cam_turned_off_peers = [m for m in self.call_members if m != sender]
                if cam_turned_off_peers:
                    self._relay_media("vid", sender, "", cam_turned_off_peers)
                self._push_call_sync()
            return True

        if line == "LIVE_START":
            with self.lock:
                self.live_streamers.add(sender)
                self.live_unwatched.pop(sender, None)
                flags = self.voice_flags.setdefault(sender, {"muted": False, "cam": False, "live": True})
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
            stopped_watchers: list[str] = []
            was_live = False
            with self.lock:
                if sender in self.live_streamers:
                    self.live_streamers.discard(sender)
                    was_live = True
                call_peers = [m for m in self.call_members if m != sender]
                watchers = self.live_watchers.pop(sender, set())
                stopped_watchers = list((watchers | set(call_peers)) - {sender})
                self.live_unwatched.pop(sender, None)
                if sender in self.voice_flags:
                    self.voice_flags[sender]["live"] = False
            if was_live:
                self._relay_media("live", sender, "", stopped_watchers)
                self._push_call_sync()
                msg = f"{sender} đã dừng Livestream."
                self.broadcast_all(f"[HỆ THỐNG] {msg}")
                self.on_admin_event("sys", text=msg)
            return True

        if line.startswith("LIVE_WATCH|"):
            streamer = line.split("|", 1)[1].strip()
            if streamer and streamer != sender:
                is_live_now = False
                with self.lock:
                    if streamer in self.live_streamers:
                        self.live_watchers.setdefault(streamer, set()).add(sender)
                        is_live_now = True
                    if streamer in self.live_unwatched:
                        self.live_unwatched[streamer].discard(sender)
                self._push_call_sync()
                if is_live_now:
                    self._request_keyframe_from(streamer, sender, 1)
            return True

        if line.startswith("LIVE_UNWATCH|"):
            streamer = line.split("|", 1)[1].strip()
            with self.lock:
                if streamer in self.live_watchers:
                    self.live_watchers[streamer].discard(sender)
                if streamer:
                    self.live_unwatched.setdefault(streamer, set()).add(sender)
            self._push_call_sync()
            if sender == "Admin":
                self.on_admin_media("live", streamer, "")
            else:
                self._dispatch_user_media(sender, "live_clear", streamer, 0, f"AV_LIVE|{streamer}|")
            return True

        if line.startswith("AV_KEYREQ|"):
            parts = line.split("|", 2)
            if len(parts) == 3:
                target_sender = parts[1].strip()
                try:
                    sid = int(parts[2])
                except ValueError:
                    sid = 0
                self._request_keyframe_from(target_sender, sender, sid)
            return True

        if line.startswith("AV_VP8|"):
            parts = line.split("|", 6)
            if len(parts) == 7:
                if self._should_drop_client_pkt(sender):
                    return True
                _, sid_s, key_s, w_s, h_s, ts_s, b64 = parts
                sid = 1 if sid_s == "1" else 0
                is_key = key_s == "1"
                with self.lock:
                    if sid == 1:
                        unwatched = self.live_unwatched.get(sender, set())
                        tset = set(self.live_watchers.get(sender, set()))
                        if sender in self.live_streamers:
                            for m in self.call_members:
                                if m != sender and m not in unwatched:
                                    tset.add(m)
                        tset.discard(sender)
                        targets = list(tset)
                    else:
                        targets = [name for name in self.call_members if name != sender]
                out_line = f"AV_VP8|{sender}|{sid_s}|{key_s}|{w_s}|{h_s}|{ts_s}|{b64}"
                m_kind = "vp8_live" if sid == 1 else "vp8_cam"
                key_flag = 1 if is_key else 0
                for target in targets:
                    if target == "Admin":
                        self.on_admin_media(
                            "vp8",
                            sender,
                            b64,
                            stream_id=sid,
                            is_key=is_key,
                            w=int(w_s),
                            h=int(h_s),
                            ts_ms=int(ts_s),
                        )
                    else:
                        self._dispatch_user_media(target, m_kind, sender, key_flag, out_line)
            return True

        if line.startswith("AV_JPG|"):
            parts = line.split("|", 4)
            if len(parts) == 5:
                if self._should_drop_client_pkt(sender):
                    return True
                _, sid_s, w_s, h_s, b64 = parts
                sid = 1 if sid_s == "1" else 0
                with self.lock:
                    if sid == 1:
                        unwatched = self.live_unwatched.get(sender, set())
                        tset = set(self.live_watchers.get(sender, set()))
                        if sender in self.live_streamers:
                            for m in self.call_members:
                                if m != sender and m not in unwatched:
                                    tset.add(m)
                        tset.discard(sender)
                        targets = list(tset)
                    else:
                        targets = [name for name in self.call_members if name != sender]
                out_line = f"AV_JPG|{sender}|{sid_s}|{w_s}|{h_s}|{b64}"
                m_kind = "jpg_live" if sid == 1 else "jpg_cam"
                for target in targets:
                    if target == "Admin":
                        self.on_admin_media("jpg", sender, b64, stream_id=sid, w=int(w_s), h=int(h_s))
                    else:
                        self._dispatch_user_media(target, m_kind, sender, 0, out_line)
            return True

        if line.startswith("AV_AUD|"):
            b64 = line[7:]
            if self._should_drop_client_pkt(sender):
                return True
            with self.lock:
                targets = set(name for name in self.call_members if name != sender)
                if sender in self.live_streamers:
                    targets.update(w for w in self.live_watchers.get(sender, set()) if w != sender)
            self._relay_media("aud", sender, b64, list(targets))
            return True

        if line.startswith("AV_VIDS|"):
            parts = line.split("|", 6)
            if len(parts) == 7:
                if self._should_drop_client_pkt(sender):
                    return True
                _, idx_s, tot_s, fid_s, w_s, h_s, b64 = parts
                fid_val = int(fid_s)
                with self.lock:
                    targets = [name for name in self.call_members if name != sender]
                out_line = f"AV_VIDS|{sender}|{idx_s}|{tot_s}|{fid_s}|{w_s}|{h_s}|{b64}"
                for target in targets:
                    if target == "Admin":
                        self.on_admin_media(
                            "vids",
                            sender,
                            b64,
                            slice_idx=int(idx_s),
                            total_slices=int(tot_s),
                            fid=fid_val,
                            w=int(w_s),
                            h=int(h_s),
                        )
                    else:
                        self._dispatch_user_media(target, "vids", sender, fid_val, out_line)
            return True

        if line.startswith("AV_LIVES|"):
            parts = line.split("|", 6)
            if len(parts) == 7:
                if self._should_drop_client_pkt(sender):
                    return True
                _, idx_s, tot_s, fid_s, w_s, h_s, b64 = parts
                fid_val = int(fid_s)
                with self.lock:
                    unwatched = self.live_unwatched.get(sender, set())
                    targets = set(self.live_watchers.get(sender, set()))
                    if sender in self.live_streamers:
                        for m in self.call_members:
                            if m != sender and m not in unwatched:
                                targets.add(m)
                    targets.discard(sender)
                out_line = f"AV_LIVES|{sender}|{idx_s}|{tot_s}|{fid_s}|{w_s}|{h_s}|{b64}"
                for target in targets:
                    if target == "Admin":
                        self.on_admin_media(
                            "lives",
                            sender,
                            b64,
                            slice_idx=int(idx_s),
                            total_slices=int(tot_s),
                            fid=fid_val,
                            w=int(w_s),
                            h=int(h_s),
                        )
                    else:
                        self._dispatch_user_media(target, "lives", sender, fid_val, out_line)
            return True

        if line.startswith("AV_VID|"):
            b64 = line[7:]
            if b64 and self._should_drop_client_pkt(sender):
                return True
            with self.lock:
                targets = [name for name in self.call_members if name != sender]
            self._relay_media("vid", sender, b64, targets)
            return True

        if line.startswith("AV_LIVE|"):
            b64 = line[8:]
            if b64 and self._should_drop_client_pkt(sender):
                return True
            with self.lock:
                unwatched = self.live_unwatched.get(sender, set())
                targets = set(self.live_watchers.get(sender, set()))
                if sender in self.live_streamers:
                    for m in self.call_members:
                        if m != sender and m not in unwatched:
                            targets.add(m)
                targets.discard(sender)
            self._relay_media("live", sender, b64, list(targets))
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
                        if sender == expected_player and 0 <= r < 8 and 0 <= c < 8 and not self.caro["board"][r][c]:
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


def build_group_html(role: str, port: int, max_clients: int) -> str:
    is_server = role == "server"
    title = "Server · Phòng Chat Discord" if is_server else "Phòng Chat Nhóm · Discord Client"
    guild_name = "Socket Lab Server" if is_server else "Socket Lab Room"
    me_fallback = "Admin" if is_server else "Khách"

    ip_panel = """
      <div class="dc-ip-box">
        <div class="dc-ip-title">
          <span>IPv4 Máy Chủ</span>
          <button class="ipv4-refresh" style="padding:2px 7px;font-size:10.5px;" onclick="refreshServerIps()" title="Quét lại IPv4">↻ Làm mới</button>
        </div>
        <div id="dcIpList" class="dc-ip-list"><span style="font-size:11px;color:#949ba4;">Đang dò IP...</span></div>
      </div>""" if is_server else ""

    conn_panel = "" if is_server else f"""
      <div class="dc-conn-card" id="connCard">
        <div class="dc-ip-title"><span>Kết Nối Máy Chủ</span><span id="connMiniStatus" style="color:#949ba4;">Chưa vào</span></div>
        <div style="display:grid;grid-template-columns:1fr 68px;gap:6px;">
          <input id="ipInput" class="input mono" style="padding:6px 8px;font-size:12px;" value="127.0.0.1" placeholder="IPv4" />
          <input id="portInput" class="input mono" style="padding:6px 8px;font-size:12px;" value="{port}" placeholder="Port" />
        </div>
        <input id="nameInput" class="input" style="padding:6px 8px;font-size:12.5px;" placeholder="Tên hiển thị (VD: Minh)..." maxlength="20" />
        <button id="joinBtn" class="btn btn-primary" style="width:100%;padding:7px 10px;background:#5865f2;" onclick="toggleJoin()">Vào Phòng</button>
      </div>"""

    online_badge = (
        f'<span id="countPill" class="dc-guild-badge" style="background:#23a55a;">0/{max_clients}</span>'
        if is_server
        else '<span id="statusPill" class="pill" style="padding:2px 8px;font-size:10.5px;"><span class="dot"></span><span id="statusText">Offline</span></span>'
    )
    server_status_badge = (
        '<div id="statusPill" class="pill warn" style="padding:3px 9px;font-size:11.5px;"><span class="dot pulse"></span><span id="statusText">Đang khởi tạo...</span></div>'
        if is_server
        else ""
    )
    kick_btn = (
        '<button id="kickBtn" class="btn btn-danger" onclick="kickSelected()" style="margin:8px;font-size:12px;" disabled>Kick người đang chọn</button>'
        if is_server
        else ""
    )
    sys_btn = (
        '<button class="btn btn-ghost" style="padding:5px 10px;font-size:12px;" onclick="sendSystem()">Thông báo</button>'
        if is_server
        else '<button id="quitBtn" class="btn btn-ghost" style="padding:5px 10px;font-size:12px;" onclick="leaveRoom()" disabled>/quit</button>'
    )

    return f"""<!doctype html>
<html lang="vi">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>{title}</title>
  <style>
    {DESIGN_SYSTEM_CSS}
    body {{ background-image: none; background: #313338; }}
    .unread-pill {{ background: #da373c; color: #fff; font-size: 10.5px; font-weight: 700; padding: 1px 6px; border-radius: 999px; }}
    .dm-strip {{
      display: none; align-items: center; justify-content: space-between;
      padding: 6px 16px; background: rgba(88, 101, 242, 0.16);
      border-top: 1px solid rgba(88, 101, 242, 0.35);
      font-size: 12.5px; color: #c7d2fe; font-weight: 600; flex-shrink: 0;
    }}
    .dm-strip.show {{ display: flex; }}
    .lb-strip {{
      display: flex; align-items: center; gap: 6px; flex-wrap: wrap;
      padding: 6px 10px; border-radius: 6px; background: #1e1f22; border: 1px solid rgba(255,255,255,0.06);
      font-size: 12px;
    }}
    .game-drawer {{ background: #2b2d31; border-color: rgba(88, 101, 242, 0.45); margin: 8px 14px 4px; }}
  </style>
</head>
<body>
  <div id="dcApp" class="dc-app with-members">
    <!-- LEFT DISCORD CHANNEL & DOCK RAIL -->
    <aside class="dc-rail">
      <div class="dc-guild-head">
        <div style="display:flex;align-items:center;gap:8px;min-width:0;">
          <span class="dc-guild-name">{guild_name}</span>
          <span class="dc-guild-badge">{'HOST :' + str(port) if is_server else ':' + str(port)}</span>
        </div>
        {online_badge}
      </div>

      {ip_panel}
      {conn_panel}

      <div class="dc-rail-scroll">
        <div class="dc-cat"><span>Kênh Văn Bản</span></div>
        <button id="roomBtn" class="dc-ch-btn active" onclick="selectTarget(null)">
          <span class="dc-ch-left"><span class="dc-hash">#</span><span class="dc-ch-name">phòng-chung</span></span>
        </button>

        <div class="dc-cat" style="margin-top:6px;">
          <span>Kênh Thoại & Stream</span>
          <span id="voiceCountTag" style="font-size:10px;color:#949ba4;">0</span>
        </div>
        <button id="voiceChanBtn" class="dc-ch-btn" onclick="joinVoiceChannel()" {'disabled' if not is_server else ''}>
          <span class="dc-ch-left">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#949ba4" stroke-width="2"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/></svg>
            <span class="dc-ch-name">Phòng Voice / Live</span>
          </span>
          <span id="voiceJoinHint" style="font-size:10.5px;color:#23a55a;font-weight:700;">Vào</span>
        </button>
        <div id="voiceTree" class="dc-voice-tree"></div>

        <div class="dc-cat" style="margin-top:6px;">
          <span>Tin Nhắn Riêng (DM)</span>
        </div>
        <div id="dmQuickList" style="display:flex;flex-direction:column;gap:2px;"></div>
      </div>

      <!-- BOTTOM DISCORD VOICE STATUS + USER DOCK -->
      <div class="dc-dock-wrap">
        <div id="voiceBar" class="dc-voice-bar">
          <div class="dc-vb-top">
            <div>
              <div class="dc-vb-status"><span class="dot pulse"></span><span id="voiceConnTitle">Voice Connected</span></div>
              <div class="dc-vb-sub"><span id="callDuration">00:00</span> · Phòng Voice / Live</div>
            </div>
            <button class="dc-icon-btn danger" onclick="leaveVoiceOrWatch()" title="Ngắt kết nối Voice/Xem Live">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M10.68 13.31a16 16 0 0 0 3.41 2.6l1.27-1.27a2 2 0 0 1 2.11-.45c.907.339 1.85.573 2.81.7A2 2 0 0 1 22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07"/><line x1="2" y1="2" x2="22" y2="22"/></svg>
            </button>
          </div>
          <div class="mic-meter" style="width:100%;height:4px;"><div id="micMeterFill" class="mic-meter-fill"></div></div>
          <div class="dc-vb-actions">
            <button id="dockCamBtn" class="dc-vb-btn" onclick="toggleDockCam()" title="Bật/Tắt Camera">📷 Cam</button>
            <button id="dockLiveBtn" class="dc-vb-btn" onclick="toggleLivestreamFlow()" title="Go Live chia sẻ màn hình">🖥️ Live</button>
            <button class="dc-vb-btn" onclick="toggleGameDrawer()" title="Chơi Minigames">🎮 Game</button>
          </div>
        </div>

        <div class="dc-user-dock">
          <div class="dc-me">
            <div id="meAvatar" class="dc-me-av" style="background:#5865f2;">{me_fallback[:1]}<span id="meDot" class="dc-me-dot{' ' if is_server else ' off'}"></span></div>
            <div class="dc-me-meta">
              <div id="meName" class="dc-me-name">{me_fallback}</div>
              <div id="meSub" class="dc-me-sub">{'Chủ phòng (Server)' if is_server else 'Chưa kết nối'}</div>
            </div>
          </div>
          <div class="dc-dock-btns">
            <button id="dockMuteBtn" class="dc-icon-btn" onclick="handleDockMic()" title="Tắt / Bật Mic">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 1a3 3 0 0 0-3 3v8a3 3 0 0 0 6 0V4a3 3 0 0 0-3-3z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><line x1="12" y1="19" x2="12" y2="23"/><line x1="8" y1="23" x2="16" y2="23"/></svg>
            </button>
            <button id="dockDeafenBtn" class="dc-icon-btn" onclick="handleDockDeafen()" title="Tắt / Nghe loa (Deafen)">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 18v-6a9 9 0 0 1 18 0v6"/><path d="M21 19a2 2 0 0 1-2 2h-1a2 2 0 0 1-2-2v-3a2 2 0 0 1 2-2h3zM3 19a2 2 0 0 0 2 2h1a2 2 0 0 0 2-2v-3a2 2 0 0 0-2-2H3z"/></svg>
            </button>
            <button id="dockGameBtn" class="dc-icon-btn" onclick="toggleGameDrawer()" title="Mở Minigames">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="2" y="6" width="20" height="12" rx="3"/><line x1="6" y1="12" x2="10" y2="12"/><line x1="8" y1="10" x2="8" y2="14"/><circle cx="15" cy="11" r="1"/><circle cx="17" cy="13" r="1"/></svg>
            </button>
          </div>
        </div>
      </div>
    </aside>

    <!-- CENTER STAGE & CHAT -->
    <section class="dc-main">
      <header class="dc-topbar">
        <div class="dc-tb-left">
          <span id="topChanIcon" style="color:#80848e;font-size:18px;font-weight:700;">#</span>
          <span id="topChanName" class="dc-tb-title">phòng-chung</span>
          <span id="topChanTopic" class="dc-tb-topic">Chat nhóm · Voice · Video · Livestream màn hình · Minigames</span>
        </div>
        <div class="dc-tb-actions">
          {server_status_badge}
          <button id="voiceBtn" class="btn btn-ghost" style="padding:5px 10px;font-size:12px;" onclick="joinCall('voice')" {'disabled' if not is_server else ''}>🔊 Thoại</button>
          <button id="videoBtn" class="btn btn-ghost" style="padding:5px 10px;font-size:12px;" onclick="joinCall('video')" {'disabled' if not is_server else ''}>📹 Video</button>
          <button id="liveTopBtn" class="btn btn-danger" style="padding:5px 10px;font-size:12px;" onclick="toggleLivestreamFlow()" {'disabled' if not is_server else ''}>🔴 Go Live</button>
          <button id="gameToggleBtn" class="btn btn-amber" style="padding:5px 10px;font-size:12px;" onclick="toggleGameDrawer()" {'disabled' if not is_server else ''}>🎮 Game</button>
          <button class="dc-icon-btn" onclick="toggleMembersRail()" title="Ẩn / Hiện danh sách thành viên">
            <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg>
          </button>
        </div>
      </header>

      <!-- THANH KÉO THẢ MỨC ĐỘ GIÁN ĐOẠN / DROP GÓI DỮ LIỆU CLIENT -> SERVER -->
      <div class="drop-sim-bar">
        <div class="drop-slider-wrap">
          <span style="font-weight:700;color:#fda4af;">⚡ {'Gián đoạn gói nhận từ Client → Server' if is_server else 'Gián đoạn gói gửi đi (Client → Server Drop)'}:</span>
          <input id="dropSlider" class="drop-range" type="range" min="0" max="100" step="1" value="0" oninput="onDropSliderChange(this.value)" />
          <span id="dropPctPill" class="drop-pct-pill">0%</span>
          <button class="drop-preset-btn" onclick="setDropPreset(0)">0%</button>
          <button class="drop-preset-btn" onclick="setDropPreset(25)">25%</button>
          <button class="drop-preset-btn" onclick="setDropPreset(55)">55%</button>
          <button class="drop-preset-btn" onclick="setDropPreset(85)">85%</button>
          <button class="drop-preset-btn" style="border-color:rgba(244,63,94,0.45);color:#fda4af;" onclick="setDropPreset(100)">100% (Ngắt)</button>
        </div>
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
          <label style="display:inline-flex;align-items:center;gap:5px;cursor:pointer;color:#dbdee1;font-size:11.5px;" title="Tái hiện vệt lệch/nhiễu khối ảnh tại đúng các dải gói bị rớt">
            <input id="glitchChk" type="checkbox" checked onchange="av.showGlitch = this.checked" />
            <span>Hiệu ứng vỡ dải mất gói</span>
          </label>
          <span style="font-family:var(--font-mono);font-size:11.5px;color:#949ba4;">
            Gửi lọt: <b id="statSentPkts" style="color:#4ade80;">0</b> · Drop: <b id="statDropPkts" style="color:#f43f5e;">0</b>
          </span>
        </div>
      </div>

      <div id="errorCard" class="error-card hidden" style="margin:8px 14px 0;">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#f43f5e" stroke-width="2" style="flex-shrink:0;margin-top:2px;"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>
        <div><div id="errorTitle" class="error-title"></div><div id="errorDetail" class="error-detail"></div></div>
      </div>

      <div id="liveBanner" class="dc-live-banner">
        <span id="liveBannerText" style="font-size:12.5px;font-weight:600;color:#fecdd3;">🔴 Có người đang Livestream!</span>
        <div id="liveBannerBtns" style="display:flex;gap:6px;"></div>
      </div>

      <!-- DISCORD CALL & LIVESTREAM STAGE -->
      <section id="callStage" class="call-stage">
        <div class="call-stage-head">
          <div style="display:flex;align-items:center;gap:8px;">
            <span id="stageTitleBadge" style="font-size:12px;font-weight:700;color:#dbdee1;">🔊 Kênh Voice / Livestream</span>
            <span id="stageFocusPill" style="display:none;font-size:11px;padding:2px 8px;border-radius:999px;background:#5865f2;color:#fff;font-weight:600;">Spotlight · Bấm tile để thu về lưới</span>
          </div>
          <div style="display:flex;align-items:center;gap:6px;">
            <button id="clearFocusBtn" class="btn btn-ghost" style="display:none;padding:4px 9px;font-size:11.5px;" onclick="setSpotlight(null)">Xem dạng Lưới</button>
            <button id="expandCallBtn" class="btn btn-ghost" style="padding:4px 9px;font-size:11.5px;" onclick="toggleExpandCall()">Mở rộng Stage</button>
          </div>
        </div>
        <div id="videoGrid" class="video-grid"></div>
        <div class="call-controls">
          <button id="muteBtn" class="dc-ctrl-pill" onclick="handleDockMic()">🎙️ Tắt Mic</button>
          <button id="camBtn" class="dc-ctrl-pill" onclick="toggleDockCam()">📷 Bật Cam</button>
          <button id="shareBtn" class="dc-ctrl-pill" onclick="toggleLivestreamFlow()">🖥️ Go Live</button>
          <button class="dc-ctrl-pill hangup" onclick="leaveVoiceOrWatch()">📞 Ngắt / Rời Stage</button>
        </div>
      </section>

      <!-- MINIGAME ACTIVITIES DRAWER -->
      <section id="gameDrawer" class="game-drawer">
        <div class="game-tabs">
          <div class="tab-group">
            <button class="tab-btn active" id="tab_caro" onclick="switchGameTab('caro')">❌⭕ Caro 8×8</button>
            <button class="tab-btn" id="tab_rps" onclick="switchGameTab('rps')">✊✌️🖐️ Oẳn Tù Tì</button>
            <button class="tab-btn" id="tab_guess" onclick="switchGameTab('guess')">🎯 Đoán Số</button>
            <button class="tab-btn" id="tab_math" onclick="switchGameTab('math')">⚡ Tính Nhanh</button>
          </div>
          <button class="btn btn-ghost" style="padding:4px 10px;font-size:11.5px;" onclick="toggleGameDrawer(false)">Đóng</button>
        </div>
        <div id="lbStrip" class="lb-strip"><span style="color:#949ba4;">🏆 BXH: Chưa có điểm</span></div>

        <div id="pane_caro">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;flex-wrap:wrap;gap:8px;">
            <span id="caroInfo" style="font-size:12.5px;font-weight:600;color:#dbdee1;">Chưa có bàn Caro nào.</span>
            <div style="display:flex;gap:8px;">
              <button id="caroAcceptBtn" class="btn btn-emerald" style="display:none;padding:5px 11px;font-size:12px;" onclick="postAction({{action:'game_caro_accept'}})">Nhận kèo (O)</button>
              <button class="btn btn-primary" style="padding:5px 11px;font-size:12px;" onclick="postAction({{action:'game_caro_open'}})">Mở bàn Caro</button>
            </div>
          </div>
          <div id="caroBoard" class="caro-board"></div>
        </div>

        <div id="pane_rps" style="display:none;text-align:center;">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;gap:8px;flex-wrap:wrap;">
            <span id="rpsStatus" style="font-size:13px;font-weight:600;color:#dbdee1;">Mở kèo hoặc chọn nước đi!</span>
            <button class="btn btn-primary" style="padding:5px 11px;font-size:12px;" onclick="postAction({{action:'game_rps_open'}})">Mở kèo mới</button>
          </div>
          <div class="rps-choices">
            <button class="rps-btn" onclick="postAction({{action:'game_rps_pick', choice:'rock'}})">✊ Búa</button>
            <button class="rps-btn" onclick="postAction({{action:'game_rps_pick', choice:'scissors'}})">✌️ Kéo</button>
            <button class="rps-btn" onclick="postAction({{action:'game_rps_pick', choice:'paper'}})">🖐️ Bao</button>
          </div>
        </div>

        <div id="pane_guess" style="display:none;">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;margin-bottom:8px;flex-wrap:wrap;">
            <span id="guessStatus" style="font-size:13px;font-weight:600;color:#fde68a;"></span>
            <button class="btn btn-primary" style="padding:5px 11px;font-size:12px;" onclick="postAction({{action:'game_guess_start'}})">Ván mới (1-100)</button>
          </div>
          <div style="display:flex;gap:8px;">
            <input id="guessInput" class="input mono" type="number" min="1" max="100" placeholder="Nhập số 1..100..." />
            <button class="btn btn-emerald" onclick="submitGuess()">Đoán!</button>
          </div>
        </div>

        <div id="pane_math" style="display:none;">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;margin-bottom:6px;">
            <span id="mathStatus" style="font-size:12.5px;color:#949ba4;"></span>
            <button class="btn btn-primary" style="padding:5px 11px;font-size:12px;" onclick="postAction({{action:'game_math_start'}})">Câu mới</button>
          </div>
          <div id="mathExpr" style="font-size:22px;font-weight:800;font-family:var(--font-mono);text-align:center;padding:6px 0;color:#c7d2fe;">—</div>
          <div style="display:flex;gap:8px;">
            <input id="mathInput" class="input mono" type="number" placeholder="Nhập đáp án..." />
            <button class="btn btn-emerald" onclick="submitMath()">Trả lời!</button>
          </div>
        </div>
      </section>

      <main id="chatList" class="dc-chat-scroll"></main>

      <div id="dmStrip" class="dm-strip">
        <span id="dmLabel">Đang nhắn riêng cho @</span>
        <button class="btn btn-primary" style="padding:3px 9px;font-size:11.5px;background:#5865f2;" onclick="selectTarget(null)">Về #phòng-chung</button>
      </div>

      <footer class="dc-composer-wrap">
        <div class="dc-composer">
          <button class="dc-composer-plus" onclick="toggleGameDrawer()" title="Mở Minigames / Activities">+</button>
          <input id="msgInput" class="composer-input" placeholder="{'Nhắn tới #phòng-chung (vai trò Admin)...' if is_server else 'Nhắn tới #phòng-chung...'}" {'' if is_server else 'disabled'} />
          {sys_btn}
          <button id="sendBtn" class="btn btn-emerald" style="padding:6px 12px;" onclick="sendMainMsg()" {'' if is_server else 'disabled'}>
            <span>Gửi</span>
          </button>
        </div>
      </footer>
    </section>

    <!-- RIGHT DISCORD MEMBER LIST RAIL -->
    <aside id="membersRail" class="dc-members-rail">
      <div class="dc-guild-head" style="padding:0 12px;">
        <span id="membersLabel" style="font-size:12px;font-weight:700;text-transform:uppercase;color:#949ba4;">Thành viên — 0</span>
      </div>
      <div id="membersList" class="dc-members-list"></div>
      {kick_btn}
    </aside>

    <button id="jumpBtn" class="jump-pill" onclick="scrollBottom(true)">↓ Tin nhắn mới</button>
    <div id="toast" class="toast"></div>
  </div>

  <script>
    {COMMON_CLIENT_JS}
    {AV_ENGINE_JS}
    {MINIGAME_JS}

    const IS_SERVER = {'true' if is_server else 'false'};
    let lastSeq = 0;
    let lastMediaSeq = 0;
    let currentState = {{}};
    let dmTarget = null;
    let unreadDm = {{}};
    let lastSender = null;
    let lastTime = null;
    let autoScroll = true;
    let focusedTileKey = null;
    let lastStageSig = "";
    const watchingSet = new Set();
    const unwatchedExplicit = new Set();
    const cachedVidFrames = {{}};
    const cachedLiveFrames = {{}};

    const chatList = document.getElementById("chatList");
    const jumpBtn = document.getElementById("jumpBtn");
    const msgInput = document.getElementById("msgInput");

    const av = new AVEngine(
      () => (IS_SERVER ? "Admin" : (currentState.username || "Bạn")),
      () => {{ updateCallButtons(); renderCallStage(); renderVoiceTree(); }},
      (isLive) => {{
        postAction({{ action: isLive ? "live_start" : "live_stop" }});
        if (isLive) {{
          const me = IS_SERVER ? "Admin" : (currentState.username || "");
          focusedTileKey = "live_" + me;
        }} else if (focusedTileKey && focusedTileKey.startsWith("live_")) {{
          focusedTileKey = null;
        }}
        renderCallStage();
      }}
    );

    function myName() {{
      return IS_SERVER ? "Admin" : (currentState.username || "Khách");
    }}

    function syncVoiceFlagsToServer() {{
      if (!av.active) return;
      postAction({{ action: "voice_state", muted: av.micMuted || av.deafened, cam: !av.camOff }});
    }}

    function handleDockMic() {{
      if (!av.active) {{
        joinCall("voice");
        return;
      }}
      av.toggleMic();
      syncVoiceFlagsToServer();
    }}

    function handleDockDeafen() {{
      av.toggleDeafen();
      syncVoiceFlagsToServer();
      showToast(av.deafened ? "Đã tắt âm thanh đến (Deafen)" : "Đã bật lại âm thanh");
    }}

    async function toggleDockCam() {{
      if (!av.active) {{
        await joinCall("video");
        return;
      }}
      await av.toggleCam();
      syncVoiceFlagsToServer();
    }}

    async function toggleLivestreamFlow() {{
      if (!IS_SERVER && !currentState.connected) return;
      if (!av.active && !av.livestreaming) {{
        await joinCall("voice");
      }}
      await av.toggleLivestream();
      renderCallStage();
      renderVoiceTree();
    }}

    function joinVoiceChannel() {{
      if (!IS_SERVER && !currentState.connected) return;
      if (av.active) {{
        const st = document.getElementById("callStage");
        st.scrollIntoView({{ behavior: "smooth" }});
        return;
      }}
      joinCall("voice");
    }}

    async function watchStream(streamer) {{
      if (!streamer) return;
      unwatchedExplicit.delete(streamer);
      watchingSet.add(streamer);
      av.canHear = true;
      focusedTileKey = "live_" + streamer;
      await postAction({{ action: "live_watch", streamer }});
      updateCallButtons();
      renderCallStage();
      renderVoiceTree();
      renderMembers();
      showToast(`Đang xem Livestream của ${{streamer}}`);
    }}

    async function unwatchStream(streamer) {{
      watchingSet.delete(streamer);
      unwatchedExplicit.add(streamer);
      delete cachedLiveFrames[streamer];
      av.clearPeerStream("lives", streamer);
      if (!av.active && watchingSet.size === 0 && !av.livestreaming) av.canHear = false;
      if (focusedTileKey === "live_" + streamer) focusedTileKey = null;
      await postAction({{ action: "live_unwatch", streamer }});
      updateCallButtons();
      renderCallStage();
      renderVoiceTree();
      renderMembers();
    }}

    function setSpotlight(tileKey) {{
      focusedTileKey = (focusedTileKey === tileKey) ? null : tileKey;
      renderCallStage();
    }}

    function updateCallButtons() {{
      const liveInfo = currentState.live || {{}};
      const streamers = liveInfo.streamers || [];
      const anyStage = av.active || av.livestreaming || watchingSet.size > 0;
      document.getElementById("voiceBar").classList.toggle("show", anyStage);
      document.getElementById("callStage").classList.toggle("show", anyStage);

      const vcTitle = document.getElementById("voiceConnTitle");
      if (av.livestreaming) vcTitle.textContent = "Đang Livestream";
      else if (av.active) vcTitle.textContent = "Voice Connected";
      else if (watchingSet.size > 0) vcTitle.textContent = "Đang xem Live";

      const muteBtn = document.getElementById("muteBtn");
      const dockMute = document.getElementById("dockMuteBtn");
      const isMuted = av.micMuted || av.deafened;
      muteBtn.textContent = isMuted ? "🎙️ Bật Mic" : "🎙️ Tắt Mic";
      muteBtn.className = "dc-ctrl-pill" + (isMuted ? " muted-red" : " on");
      dockMute.className = "dc-icon-btn" + (isMuted ? " danger" : "");

      const dockDeaf = document.getElementById("dockDeafenBtn");
      dockDeaf.className = "dc-icon-btn" + (av.deafened ? " danger" : "");

      const camBtn = document.getElementById("camBtn");
      const dockCam = document.getElementById("dockCamBtn");
      camBtn.textContent = av.camOff ? "📷 Bật Cam" : "📷 Tắt Cam";
      camBtn.className = "dc-ctrl-pill" + (av.camOff ? "" : " on");
      dockCam.className = "dc-vb-btn" + (av.camOff ? "" : " active");

      const shareBtn = document.getElementById("shareBtn");
      const dockLive = document.getElementById("dockLiveBtn");
      const topLive = document.getElementById("liveTopBtn");
      shareBtn.textContent = av.livestreaming ? "⏹️ Dừng Live" : "🖥️ Go Live";
      shareBtn.className = "dc-ctrl-pill" + (av.livestreaming ? " live-on" : "");
      dockLive.textContent = av.livestreaming ? "⏹️ Live" : "🖥️ Live";
      dockLive.className = "dc-vb-btn" + (av.livestreaming ? " live-active" : "");
      topLive.textContent = av.livestreaming ? "⏹️ Dừng Live" : "🔴 Go Live";

      document.getElementById("voiceChanBtn").className = "dc-ch-btn" + (av.active ? " active" : "");
      document.getElementById("voiceJoinHint").textContent = av.active ? "Đang trong kênh" : "Vào";

      // Check live alert banner for streams user hasn't opened yet
      const me = myName();
      const unjoinedStreams = streamers.filter(s => s !== me && !watchingSet.has(s) && !(av.active && !unwatchedExplicit.has(s)));
      const banner = document.getElementById("liveBanner");
      if (unjoinedStreams.length > 0 && (IS_SERVER || currentState.connected)) {{
        banner.classList.add("show");
        document.getElementById("liveBannerText").textContent = `🔴 ${{unjoinedStreams.join(", ")}} đang phát trực tiếp màn hình!`;
        document.getElementById("liveBannerBtns").innerHTML = unjoinedStreams.map(s =>
          `<button class="dc-pill-watch" onclick="watchStream('${{escHtml(s)}}')">Xem ${{escHtml(s)}}</button>`
        ).join("");
      }} else {{
        banner.classList.remove("show");
      }}
    }}

    function toggleExpandCall() {{
      const st = document.getElementById("callStage");
      const exp = st.classList.toggle("expanded");
      document.getElementById("expandCallBtn").textContent = exp ? "Thu gọn" : "Mở rộng Stage";
    }}

    function toggleMembersRail() {{
      const app = document.getElementById("dcApp");
      const rail = document.getElementById("membersRail");
      const hidden = rail.classList.toggle("collapsed");
      app.className = hidden ? "dc-app no-members" : "dc-app with-members";
    }}

    chatList.addEventListener("scroll", () => {{
      const near = chatList.scrollHeight - chatList.scrollTop - chatList.clientHeight < 60;
      autoScroll = near;
      if (near) jumpBtn.classList.remove("show");
    }});

    function scrollBottom(force) {{
      if (force || autoScroll) {{ chatList.scrollTop = chatList.scrollHeight; jumpBtn.classList.remove("show"); }}
      else jumpBtn.classList.add("show");
    }}

    function selectTarget(target) {{
      if (!IS_SERVER && !currentState.connected) return;
      if (!IS_SERVER && target && target === currentState.username) return;
      dmTarget = target;
      if (target) delete unreadDm[target];

      const strip = document.getElementById("dmStrip");
      const kickBtn = document.getElementById("kickBtn");
      if (dmTarget) {{
        document.getElementById("topChanIcon").textContent = "@";
        document.getElementById("topChanName").textContent = dmTarget;
        document.getElementById("topChanTopic").textContent = "Tin nhắn riêng tư (Direct Message)";
        document.getElementById("dmLabel").textContent = `Đang nhắn riêng tới @${{dmTarget}}`;
        strip.classList.add("show");
        msgInput.placeholder = `Nhắn riêng cho @${{dmTarget}}...`;
        if (kickBtn) kickBtn.disabled = false;
      }} else {{
        document.getElementById("topChanIcon").textContent = "#";
        document.getElementById("topChanName").textContent = "phòng-chung";
        document.getElementById("topChanTopic").textContent = "Chat nhóm · Voice · Video · Livestream màn hình · Minigames";
        strip.classList.remove("show");
        msgInput.placeholder = IS_SERVER ? "Nhắn tới #phòng-chung (vai trò Admin)..." : "Nhắn tới #phòng-chung...";
        if (kickBtn) kickBtn.disabled = true;
      }}
      renderMembers();
      msgInput.focus();
    }}

    function renderVoiceTree() {{
      const callUsers = currentState.call_users || [];
      const liveInfo = currentState.live || {{}};
      const streamers = new Set(liveInfo.streamers || []);
      const flags = liveInfo.flags || {{}};
      const me = myName();

      const voiceNames = new Set(callUsers.map(u => u.name));
      for (const s of streamers) voiceNames.add(s);
      if (av.active || av.livestreaming) voiceNames.add(me);
      document.getElementById("voiceCountTag").textContent = voiceNames.size;

      const tree = document.getElementById("voiceTree");
      tree.innerHTML = "";
      for (const name of voiceNames) {{
        const isSelf = name === me;
        const f = flags[name] || {{}};
        const isMuted = isSelf ? (av.micMuted || av.deafened) : !!f.muted;
        const hasCam = isSelf ? !av.camOff : !!f.cam;
        const isLive = isSelf ? av.livestreaming : streamers.has(name);
        const isWatching = !isSelf && (watchingSet.has(name) || (av.active && !unwatchedExplicit.has(name)));

        const row = document.createElement("div");
        row.className = "dc-voice-member";
        row.innerHTML = `
          <div class="dc-vm-left">
            <div class="dc-vm-av" style="background:${{avatarColor(name)}}">${{escHtml(name.slice(0,1).toUpperCase())}}</div>
            <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${{escHtml(name)}}</span>
          </div>
          <div class="dc-vm-icons">
            ${{isMuted ? '<span title="Đang tắt Mic" style="font-size:11px;color:#f23f42;">🔇</span>' : ''}}
            ${{hasCam ? '<span title="Đang bật Camera" style="font-size:11px;">📷</span>' : ''}}
            ${{isLive ? (isSelf ? '<span class="dc-pill-live">LIVE</span>' : `<button class="${{isWatching ? 'dc-pill-live' : 'dc-pill-watch'}}" onclick="${{isWatching ? `setSpotlight('live_${{escHtml(name)}}')` : `watchStream('${{escHtml(name)}}')`}}">${{isWatching ? 'LIVE' : 'Xem'}}</button>`) : ''}}
          </div>
        `;
        tree.appendChild(row);
      }}
    }}

    function renderMembers() {{
      const members = currentState.members || [];
      const me = myName();
      const callSet = new Set((currentState.call_users || []).map(u => u.name));
      const liveSet = new Set((currentState.live || {{}}).streamers || []);
      document.getElementById("membersLabel").textContent = `Thành viên — ${{members.length}}`;
      if (IS_SERVER) {{
        const cp = document.getElementById("countPill");
        if (cp) cp.textContent = `${{members.length}}/{max_clients}`;
      }}
      document.getElementById("roomBtn").className = "dc-ch-btn" + (dmTarget === null ? " active" : "");

      const box = document.getElementById("membersList");
      const dmBox = document.getElementById("dmQuickList");
      box.innerHTML = "";
      dmBox.innerHTML = "";

      for (const item of members) {{
        const name = typeof item === "string" ? item : item.name;
        const addr = typeof item === "string" ? "" : (item.addr || "");
        const isSelf = !IS_SERVER && name === me;
        const isSel = dmTarget === name;
        const count = unreadDm[name] || 0;
        const isLive = liveSet.has(name);
        const inVoice = callSet.has(name);

        // Right-hand member list item
        const card = document.createElement("div");
        card.className = "dc-member-card" + (isSel ? " active" : "");
        card.innerHTML = `
          <div class="dc-vm-left">
            <div class="dc-me-av" style="width:28px;height:28px;font-size:11px;background:${{avatarColor(name)}}">${{escHtml(name.slice(0,1).toUpperCase())}}<span class="dc-me-dot"></span></div>
            <div style="min-width:0;">
              <div style="font-size:13px;font-weight:600;color:#dbdee1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${{escHtml(name)}}${{isSelf ? ' <span style="color:#23a55a;font-size:10.5px;">(Bạn)</span>' : ''}}</div>
              ${{addr ? `<div style="font-size:10px;color:#949ba4;font-family:var(--font-mono);">${{escHtml(addr)}}</div>` : (inVoice ? '<div style="font-size:10px;color:#23a55a;">🔊 Đang thoại</div>' : '')}}
            </div>
          </div>
          <div style="display:flex;align-items:center;gap:4px;">
            ${{isLive ? `<button class="dc-pill-live" onclick="event.stopPropagation();watchStream('${{escHtml(name)}}')">LIVE</button>` : ''}}
            ${{count > 0 ? `<span class="unread-pill">${{count}}</span>` : ''}}
          </div>
        `;
        if (!isSelf) card.onclick = () => selectTarget(name);
        box.appendChild(card);

        // Left-rail DM quick item
        if (!isSelf) {{
          const dmBtn = document.createElement("button");
          dmBtn.className = "dc-ch-btn" + (isSel ? " active" : "");
          dmBtn.innerHTML = `
            <span class="dc-ch-left">
              <span class="dc-vm-av" style="width:20px;height:20px;font-size:10px;background:${{avatarColor(name)}}">${{escHtml(name.slice(0,1).toUpperCase())}}</span>
              <span class="dc-ch-name">@${{escHtml(name)}}</span>
            </span>
            ${{count > 0 ? `<span class="unread-pill">${{count}}</span>` : (isLive ? '<span class="dc-pill-live">LIVE</span>' : '')}}
          `;
          dmBtn.onclick = () => selectTarget(name);
          dmBox.appendChild(dmBtn);
        }}
      }}
    }}

    function buildTileList() {{
      const me = myName();
      const callUsers = currentState.call_users || [];
      const liveInfo = currentState.live || {{}};
      const streamers = new Set(liveInfo.streamers || []);
      const flags = liveInfo.flags || {{}};
      const tiles = [];

      // 1. Live Stream Tiles (own stream + remote watched streams)
      const activeStreamers = new Set(streamers);
      if (av.livestreaming) activeStreamers.add(me);
      for (const s of activeStreamers) {{
        const isSelf = s === me;
        const canSee = isSelf || watchingSet.has(s) || (av.active && !unwatchedExplicit.has(s));
        if (!canSee) continue;
        tiles.push({{ key: "live_" + s, kind: "live", name: s, isSelf }});
      }}

      // 2. Voice/Cam Participant Tiles
      if (av.active) {{
        const participantNames = new Set(callUsers.map(u => u.name));
        participantNames.add(me);
        for (const name of participantNames) {{
          const f = flags[name] || {{}};
          tiles.push({{
            key: "cam_" + name,
            kind: "cam",
            name,
            isSelf: name === me,
            muted: name === me ? (av.micMuted || av.deafened) : !!f.muted,
          }});
        }}
      }}
      return tiles;
    }}

    function createTileElement(item, isFocused) {{
      const tile = document.createElement("div");
      tile.className = "video-tile" + (item.kind === "live" ? " live-card" : "") + (isFocused ? " focused" : "");
      tile.dataset.key = item.key;
      if (item.kind === "cam") tile.id = "tile_" + item.name;
      else tile.id = "tile_live_" + item.name;

      if (item.kind === "live") {{
        if (item.isSelf) {{
          tile.innerHTML = `
            <span class="live-badge"><span class="live-badge-dot"></span>LIVE</span>
            <span id="loss_self_live" class="loss-badge"></span>
            <span class="tile-zoom-hint">${{isFocused ? 'Thu về lưới' : 'Phóng to'}}</span>
            <video id="localLivePreviewVid" muted autoplay playsinline></video>
            <canvas id="selfLiveDropCvs" style="display:none;"></canvas>
            <div class="video-label">🖥️ ${{escHtml(item.name)}} (Bạn đang Live)</div>`;
        }} else {{
          const cached = cachedLiveFrames[item.name] || "";
          const hasBuf = av.hasActivePeerVideo("lives", item.name);
          tile.innerHTML = `
            <span class="live-badge"><span class="live-badge-dot"></span>LIVE</span>
            <span id="loss_live_${{escHtml(item.name)}}" class="loss-badge"></span>
            <span class="tile-zoom-hint">${{isFocused ? 'Thu về lưới' : 'Phóng to'}}</span>
            <button onclick="event.stopPropagation();unwatchStream('${{escHtml(item.name)}}')" style="position:absolute;bottom:8px;right:8px;z-index:3;padding:3px 8px;border-radius:5px;border:none;background:rgba(218,55,60,0.9);color:#fff;font-size:11px;font-weight:700;cursor:pointer;">Ngừng xem</button>
            <div id="live_wait_${{escHtml(item.name)}}" class="video-avatar-fallback" style="width:auto;height:auto;border-radius:8px;padding:12px 16px;font-size:13px;background:#2b2d31;${{(cached || hasBuf) ? 'display:none;' : ''}}">Đang tải stream của ${{escHtml(item.name)}}...</div>
            <canvas id="live_cvs_${{escHtml(item.name)}}" style="display:${{hasBuf ? 'block' : 'none'}};"></canvas>
            <img id="live_img_${{escHtml(item.name)}}" src="${{cached ? 'data:image/jpeg;base64,' + cached : ''}}" style="display:${{(cached && !hasBuf) ? 'block' : 'none'}};" />
            <div class="video-label">🖥️ ${{escHtml(item.name)}} đang Live</div>`;
        }}
      }} else {{
        if (item.isSelf) {{
          const showVid = !av.camOff;
          tile.innerHTML = `
            <span id="loss_self_cam" class="loss-badge"></span>
            <span class="tile-zoom-hint">${{isFocused ? 'Thu về lưới' : 'Phóng to'}}</span>
            <div id="av_self" class="video-avatar-fallback" style="background:${{avatarColor(item.name)}};${{showVid ? 'display:none;' : ''}}">${{escHtml(item.name.slice(0,1).toUpperCase())}}</div>
            <video id="localPreviewVid" muted autoplay playsinline style="display:${{showVid ? 'block' : 'none'}};"></video>
            <canvas id="selfDropPreviewCvs" style="display:none;"></canvas>
            <div class="video-label">${{escHtml(item.name)}} (Bạn)${{item.muted ? ' 🔇' : ''}}</div>`;
        }} else {{
          const cached = cachedVidFrames[item.name] || "";
          const hasBuf = av.hasActivePeerVideo("vids", item.name);
          tile.innerHTML = `
            <span id="loss_vid_${{escHtml(item.name)}}" class="loss-badge"></span>
            <span class="tile-zoom-hint">${{isFocused ? 'Thu về lưới' : 'Phóng to'}}</span>
            <div id="av_${{escHtml(item.name)}}" class="video-avatar-fallback" style="background:${{avatarColor(item.name)}};${{(cached || hasBuf) ? 'display:none;' : ''}}">${{escHtml(item.name.slice(0,1).toUpperCase())}}</div>
            <canvas id="vid_cvs_${{escHtml(item.name)}}" style="display:${{hasBuf ? 'block' : 'none'}};"></canvas>
            <img id="vid_${{escHtml(item.name)}}" src="${{cached ? 'data:image/jpeg;base64,' + cached : ''}}" style="display:${{(cached && !hasBuf) ? 'block' : 'none'}};" />
            <div class="video-label">${{escHtml(item.name)}}${{item.muted ? ' 🔇' : ''}}</div>`;
        }}
      }}
      tile.onclick = () => setSpotlight(item.key);
      return tile;
    }}

    function renderCallStage() {{
      const anyStage = av.active || av.livestreaming || watchingSet.size > 0;
      document.getElementById("callStage").classList.toggle("show", anyStage);
      if (!anyStage) {{ lastStageSig = ""; return; }}

      const tiles = buildTileList();
      if (focusedTileKey && !tiles.some(t => t.key === focusedTileKey)) {{
        focusedTileKey = null;
      }}
      const focusItem = focusedTileKey ? tiles.find(t => t.key === focusedTileKey) : null;
      document.getElementById("stageFocusPill").style.display = focusItem ? "inline-flex" : "none";
      document.getElementById("clearFocusBtn").style.display = focusItem ? "inline-flex" : "none";

      const sig = tiles.map(t => t.key).join("|") + "::" + (focusItem ? focusItem.key : "");
      if (sig === lastStageSig) {{
        for (const t of tiles) {{
          if (t.kind === "cam") {{
            const tileEl = document.getElementById("tile_" + t.name);
            const lbl = tileEl ? tileEl.querySelector(".video-label") : null;
            if (lbl) lbl.textContent = t.name + (t.isSelf ? " (Bạn)" : "") + (t.muted ? " 🔇" : "");
          }}
        }}
        av.syncLocalPreviews();
        return;
      }}
      lastStageSig = sig;

      const grid = document.getElementById("videoGrid");
      av.snapshotVisibleCanvases();
      grid.innerHTML = "";
      if (focusItem) {{
        grid.className = "video-grid has-spotlight";
        const mainWrap = document.createElement("div");
        mainWrap.className = "spotlight-main";
        mainWrap.appendChild(createTileElement(focusItem, true));
        grid.appendChild(mainWrap);

        const others = tiles.filter(t => t.key !== focusItem.key);
        if (others.length > 0) {{
          const strip = document.createElement("div");
          strip.className = "spotlight-thumbs";
          for (const t of others) strip.appendChild(createTileElement(t, false));
          grid.appendChild(strip);
        }}
      }} else {{
        grid.className = "video-grid";
        for (const t of tiles) grid.appendChild(createTileElement(t, false));
      }}
      av.syncLocalPreviews();
      av.restorePeerCanvases();
    }}

    function appendSystem(text, time) {{
      lastSender = null;
      const el = document.createElement("div");
      el.className = "sys-pill";
      el.textContent = `${{time}} · ${{text}}`;
      chatList.appendChild(el);
      scrollBottom(false);
    }}

    function appendMessage(ev) {{
      const key = (ev.is_me ? "__ME__" : ev.sender) + (ev.is_dm ? "_DM" : "");
      const grouped = (lastSender === key && lastTime === ev.time);
      lastSender = key;
      lastTime = ev.time;

      if (ev.is_dm && !ev.is_me && dmTarget !== ev.sender) {{
        unreadDm[ev.sender] = (unreadDm[ev.sender] || 0) + 1;
        renderMembers();
      }}
      const row = document.createElement("div");
      row.className = `dc-msg${{grouped ? " grouped" : ""}}${{ev.is_dm ? " dm-row" : ""}}`;
      const avHtml = grouped
        ? `<div class="dc-msg-av spacer"></div>`
        : `<div class="dc-msg-av" style="background:${{ev.is_dm ? "#5865f2" : avatarColor(ev.sender)}}">${{escHtml(ev.sender.slice(0,1).toUpperCase())}}</div>`;
      const dmPill = ev.is_dm ? `<span class="dm-badge">${{ev.is_me ? "Riêng tư" : "Nhắn riêng"}}</span>` : "";
      const metaHtml = grouped ? "" : `<div class="dc-msg-head"><span class="dc-msg-author${{ev.is_me ? " self" : ""}}${{ev.is_dm ? " dm" : ""}}">${{escHtml(ev.sender)}}</span>${{dmPill}}<span class="dc-msg-time">${{ev.time}}</span></div>`;
      row.innerHTML = `
        ${{avHtml}}
        <div class="dc-msg-body">
          ${{metaHtml}}
          <div style="display:flex;align-items:flex-start;justify-content:space-between;gap:8px;">
            <div class="dc-msg-text">${{escHtml(ev.text)}}</div>
            <button class="copy-btn" title="Sao chép" onclick="copyText(${{JSON.stringify(ev.text)}})"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg></button>
          </div>
        </div>`;
      chatList.appendChild(row);
      scrollBottom(ev.is_me);
    }}

    function toggleGameDrawer(forceState) {{
      const d = document.getElementById("gameDrawer");
      const show = typeof forceState === "boolean" ? forceState : !d.classList.contains("show");
      d.classList.toggle("show", show);
    }}

    function switchGameTab(tab) {{
      for (const k of ["caro", "rps", "guess", "math"]) {{
        document.getElementById("tab_" + k).className = "tab-btn" + (k === tab ? " active" : "");
        document.getElementById("pane_" + k).style.display = k === tab ? "block" : "none";
      }}
    }}

    async function joinCall(mode) {{
      await av.start(mode === "video");
      await postAction({{ action: "call_join", mode }});
      syncVoiceFlagsToServer();
      updateCallButtons();
      renderCallStage();
      renderVoiceTree();
    }}

    function clearCachedRemoteMedia() {{
      for (const k of Object.keys(cachedVidFrames)) delete cachedVidFrames[k];
      for (const k of Object.keys(cachedLiveFrames)) delete cachedLiveFrames[k];
      av.clearAllPeerStreams();
    }}

    async function leaveVoiceOrWatch() {{
      const hadCall = av.active || av.livestreaming;
      av.stop();
      av.canHear = false;
      clearCachedRemoteMedia();
      for (const s of Array.from(watchingSet)) {{
        await postAction({{ action: "live_unwatch", streamer: s }});
      }}
      watchingSet.clear();
      focusedTileKey = null;
      if (hadCall) await postAction({{ action: "call_leave" }});
      updateCallButtons();
      renderCallStage();
      renderVoiceTree();
    }}

    function submitGuess() {{
      const inp = document.getElementById("guessInput");
      postAction({{ action: "game_guess_try", num: inp.value }});
      inp.value = ""; inp.focus();
    }}
    function submitMath() {{
      const inp = document.getElementById("mathInput");
      postAction({{ action: "game_math_ans", ans: inp.value }});
      inp.value = ""; inp.focus();
    }}
    document.getElementById("guessInput").addEventListener("keydown", e => {{ if (e.key === "Enter") submitGuess(); }});
    document.getElementById("mathInput").addEventListener("keydown", e => {{ if (e.key === "Enter") submitMath(); }});

    function renderGameState(g) {{
      if (!g) return;
      const me = myName();
      const scores = Object.entries(g.scores || {{}});
      document.getElementById("lbStrip").innerHTML = scores.length
        ? '<span>🏆 BXH:</span> ' + scores.map(([n, s]) => `<span class="pill ok" style="padding:2px 8px;font-size:11px;">${{escHtml(n)}}: ${{s}}đ</span>`).join("")
        : '<span style="color:#949ba4;">🏆 BXH: Chưa có điểm — thắng minigame để ghi +10đ!</span>';

      const c = g.caro || {{}};
      const acceptBtn = document.getElementById("caroAcceptBtn");
      acceptBtn.style.display = (c.stage === "waiting" && c.x_player !== me) ? "inline-flex" : "none";
      let cInfo = "Chưa có bàn Caro nào — bấm 'Mở bàn Caro' để rủ cả phòng!";
      if (c.stage === "waiting") cInfo = `${{c.x_player}} (X) đang chờ người nhận kèo O...`;
      else if (c.stage === "playing") {{
        const turnName = c.turn === "X" ? c.x_player : c.o_player;
        cInfo = `${{c.x_player}} (X) vs ${{c.o_player}} (O) · Lượt: ${{turnName}} (${{c.turn}})`;
      }} else if (c.stage === "done") {{
        cInfo = c.winner === "DRAW" ? "🤝 Hòa!" : `🏆 Người thắng: ${{c.winner === "X" ? c.x_player : c.o_player}} (${{c.winner}})!`;
      }}
      document.getElementById("caroInfo").textContent = cInfo;
      const myMark = c.x_player === me ? "X" : (c.o_player === me ? "O" : "");
      c.can_move = c.stage === "playing" && !c.winner && myMark === c.turn;
      renderCaroBoard("caroBoard", c, (r, col) => postAction({{ action: "game_caro_move", r, c: col }}));

      if (g.rps) document.getElementById("rpsStatus").textContent = g.rps.status || "";
      if (g.guess) document.getElementById("guessStatus").textContent = g.guess.status || "";
      if (g.math) {{
        document.getElementById("mathExpr").textContent = g.math.expr || "—";
        document.getElementById("mathStatus").textContent = g.math.status || "";
      }}
    }}

    function renderDiscordIps(ips) {{
      const el = document.getElementById("dcIpList");
      if (!el) return;
      const list = Array.isArray(ips) ? ips : [];
      el.innerHTML = list.map((ip, idx) => {{
        const cls = (idx === 0 && ip !== "127.0.0.1") ? "dc-ip-chip primary" : "dc-ip-chip";
        return `<button class="${{cls}}" onclick="copyText('${{escHtml(ip)}}', 'Đã copy IPv4: ${{escHtml(ip)}}')">${{escHtml(ip)}}</button>`;
      }}).join("") || '<span style="font-size:11px;color:#949ba4;">Đang dò...</span>';
    }}

    function applyState(st) {{
      currentState = st;
      if (IS_SERVER) renderDiscordIps(st.ipv4s || []);

      const pill = document.getElementById("statusPill");
      if (pill) {{
        pill.className = "pill " + (st.pill_kind || (IS_SERVER ? "warn" : ""));
        pill.querySelector(".dot").className = "dot" + (st.connected || st.connecting || IS_SERVER ? " pulse" : "");
        document.getElementById("statusText").textContent = st.status || "";
      }}

      const me = myName();
      document.getElementById("meName").textContent = me;
      document.getElementById("meAvatar").style.background = avatarColor(me);
      document.getElementById("meAvatar").childNodes[0].textContent = me.slice(0, 1).toUpperCase();
      document.getElementById("meDot").className = "dc-me-dot" + (IS_SERVER || st.connected ? "" : " off");
      document.getElementById("meSub").textContent = av.livestreaming ? "🔴 Đang Livestream" : (av.active ? "🔊 Đang trong Voice" : (IS_SERVER ? "Server đang chạy" : (st.connected ? "Đang online" : "Chưa kết nối")));

      if (!IS_SERVER) {{
        const mini = document.getElementById("connMiniStatus");
        if (mini) mini.textContent = st.status || "";
        const lock = !!(st.connected || st.connecting);
        document.getElementById("ipInput").disabled = lock;
        document.getElementById("portInput").disabled = lock;
        document.getElementById("nameInput").disabled = lock;
        const jb = document.getElementById("joinBtn");
        if (st.connecting) {{ jb.disabled = true; jb.textContent = "Đang vào..."; }}
        else if (st.connected) {{ jb.disabled = false; jb.textContent = "Rời Phòng"; jb.className = "btn btn-danger"; }}
        else {{
          jb.disabled = false; jb.textContent = "Vào Phòng"; jb.className = "btn btn-primary";
          dmTarget = null; document.getElementById("dmStrip").classList.remove("show");
          if (av.active || av.livestreaming) av.stop();
          clearCachedRemoteMedia();
          watchingSet.clear();
        }}
        msgInput.disabled = !st.connected;
        document.getElementById("sendBtn").disabled = !st.connected;
        document.getElementById("quitBtn").disabled = !st.connected;
        document.getElementById("voiceBtn").disabled = !st.connected;
        document.getElementById("videoBtn").disabled = !st.connected;
        document.getElementById("liveTopBtn").disabled = !st.connected;
        document.getElementById("voiceChanBtn").disabled = !st.connected;
        document.getElementById("gameToggleBtn").disabled = !st.connected;
        if (!st.connected) toggleGameDrawer(false);
      }}

      const memberNames = (st.members || []).map(m => typeof m === "string" ? m : m.name);
      if (dmTarget && !memberNames.includes(dmTarget)) selectTarget(null);
      else renderMembers();

      const liveStreamers = new Set((st.live || {{}}).streamers || []);
      if (st.live && typeof st.live.server_drop_rate === "number") {{
        av.setServerDropRate(st.live.server_drop_rate);
      }}
      for (const w of Array.from(watchingSet)) {{
        if (!liveStreamers.has(w)) watchingSet.delete(w);
      }}
      const callSetNow = new Set((st.call_users || []).map(u => u.name));
      const liveFlags = (st.live && st.live.flags) || {{}};
      for (const k of Object.keys(cachedVidFrames)) {{
        if (!callSetNow.has(k) || (liveFlags[k] && liveFlags[k].cam === false)) {{
          delete cachedVidFrames[k];
        }}
      }}
      for (const k of Object.keys(cachedLiveFrames)) {{
        if (!liveStreamers.has(k)) delete cachedLiveFrames[k];
      }}
      const activeKeys = new Set([...Object.keys(av.peerBuffers), ...Object.keys(av._vp8Active || {{}})]);
      for (const key of activeKeys) {{
        if (key.startsWith("vids:")) {{
          const peer = key.slice(5);
          if (!callSetNow.has(peer) || (liveFlags[peer] && liveFlags[peer].cam === false)) {{
            av.updateIncomingVideo(peer, "");
          }}
        }} else if (key.startsWith("lives:")) {{
          const peer = key.slice(6);
          if (!liveStreamers.has(peer)) {{
            av.updateIncomingLive(peer, "");
          }}
        }}
      }}

      const errCard = document.getElementById("errorCard");
      if (st.error) {{
        const lines = st.error.split("\\n");
        document.getElementById("errorTitle").textContent = lines[0] || st.error;
        document.getElementById("errorDetail").textContent = lines.slice(1).join("\\n");
        errCard.classList.remove("hidden");
      }} else {{
        errCard.classList.add("hidden");
      }}

      updateCallButtons();
      renderVoiceTree();
      renderCallStage();
      renderGameState(st.game);
    }}

    async function toggleJoin() {{
      if (currentState.connected) {{ await leaveRoom(); return; }}
      const host = document.getElementById("ipInput").value.trim() || "127.0.0.1";
      const port = document.getElementById("portInput").value.trim();
      const username = document.getElementById("nameInput").value.trim();
      const res = await postAction({{ action: "join", host, port, username }});
      if (res.ok) setTimeout(() => msgInput.focus(), 120);
    }}

    async function sendMainMsg() {{
      const text = msgInput.value.trim();
      if (!text) return;
      msgInput.value = "";
      if (!IS_SERVER && text.toLowerCase() === "/quit") {{ await leaveRoom(); return; }}
      await postAction({{ action: IS_SERVER ? "send_admin" : "send", text, target: dmTarget }});
      msgInput.focus();
    }}

    async function sendSystem() {{
      const text = msgInput.value.trim();
      if (!text) return;
      msgInput.value = "";
      await postAction({{ action: "send_system", text }});
      msgInput.focus();
    }}

    async function leaveRoom() {{
      if (av.active || av.livestreaming) av.stop();
      clearCachedRemoteMedia();
      watchingSet.clear();
      await postAction({{ action: "quit" }});
    }}

    async function kickSelected() {{
      if (dmTarget) await postAction({{ action: "kick", target: dmTarget }});
    }}

    if (!IS_SERVER) document.getElementById("nameInput").addEventListener("keydown", e => {{ if (e.key === "Enter") toggleJoin(); }});
    msgInput.addEventListener("keydown", e => {{ if (e.key === "Enter" && !e.shiftKey) {{ e.preventDefault(); sendMainMsg(); }} }});

    let _dropPostTimer = null;
    function styleDropPill(val) {{
      const pill = document.getElementById("dropPctPill");
      pill.textContent = val + "%";
      if (val === 0) {{
        pill.style.background = "rgba(35, 165, 90, 0.18)";
        pill.style.color = "#4ade80";
        pill.style.borderColor = "rgba(35, 165, 90, 0.4)";
      }} else if (val <= 35) {{
        pill.style.background = "rgba(245, 158, 11, 0.2)";
        pill.style.color = "#fbbf24";
        pill.style.borderColor = "rgba(245, 158, 11, 0.45)";
      }} else {{
        pill.style.background = "rgba(244, 63, 94, 0.22)";
        pill.style.color = "#fda4af";
        pill.style.borderColor = "rgba(244, 63, 94, 0.5)";
      }}
    }}

    function onDropSliderChange(rawVal) {{
      const val = Math.max(0, Math.min(100, parseInt(rawVal, 10) || 0));
      styleDropPill(val);
      av.setDropPreviewRate(val);
      clearTimeout(_dropPostTimer);
      _dropPostTimer = setTimeout(() => {{
        postAction({{ action: "set_drop_rate", rate: val }}).catch(() => {{}});
      }}, 35);
    }}

    function setDropPreset(val) {{
      const sl = document.getElementById("dropSlider");
      sl.value = val;
      onDropSliderChange(val);
    }}

    setInterval(async () => {{
      try {{
        const res = await fetch("/api/drop-stats");
        const st = await res.json();
        document.getElementById("statSentPkts").textContent = st.tx_sent || 0;
        document.getElementById("statDropPkts").textContent = st.tx_dropped || 0;
      }} catch (e) {{}}
    }}, 700);

    async function pollLoop() {{
      while (true) {{
        try {{
          const res = await fetch(`/api/events?since=${{lastSeq}}&msince=${{lastMediaSeq}}`);
          const data = await res.json();
          lastSeq = data.seq;
          lastMediaSeq = data.media_seq || lastMediaSeq;
          if (data.state && data.state_changed !== false) {{
            applyState(data.state);
          }}
          for (const ev of data.events) {{
            if (ev.kind === "msg") appendMessage(ev);
            else if (ev.kind === "sys") appendSystem(ev.text, ev.time);
            else if (ev.kind === "open_game") {{ toggleGameDrawer(true); switchGameTab(ev.tab); }}
          }}
          for (const m of (data.media || [])) {{
            if (m.kind === "aud") av.playIncomingAudio(m.sender, m.data);
            else if (m.kind === "vids" || m.kind === "lives" || m.kind === "self_vids" || m.kind === "self_lives") {{
              av.updateIncomingSlice(m);
            }} else if (m.kind === "vid") {{
              if (m.data) cachedVidFrames[m.sender] = m.data;
              else delete cachedVidFrames[m.sender];
              av.updateIncomingVideo(m.sender, m.data);
            }} else if (m.kind === "live") {{
              if (m.data) cachedLiveFrames[m.sender] = m.data;
              else delete cachedLiveFrames[m.sender];
              av.updateIncomingLive(m.sender, m.data);
            }}
          }}
        }} catch (e) {{
          await new Promise(r => setTimeout(r, 500));
        }}
      }}
    }}
    pollLoop();
  </script>
</body>
</html>"""
