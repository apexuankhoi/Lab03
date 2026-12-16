"""Shared Voice/Video Call + Minigames + Chat UI engine cho Bài 1 (Chat 1:1 TCP)."""

from __future__ import annotations

import random
import threading
from typing import Any, Callable

from ui_app import AV_ENGINE_JS, COMMON_CLIENT_JS, DESIGN_SYSTEM_CSS, MINIGAME_JS, WebUIController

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


class Chat11Features:
    """Quản lý trạng thái Call (Voice/Video) và 3 Minigames đồng bộ qua TCP cho 01_chat_1_1."""

    def __init__(
        self,
        role: str,
        ui: WebUIController,
        send_proto: Callable[[str], bool],
    ) -> None:
        self.role = role  # "client" hoặc "server"
        self.peer_role = "server" if role == "client" else "client"
        self.peer_label = "Server" if role == "client" else "Client"
        self.me_label = "Client" if role == "client" else "Server"
        self.ui = ui
        self.send_proto = send_proto
        self.lock = threading.Lock()
        self.reset_all()

    def reset_all(self) -> None:
        with self.lock:
            self.call_state = "idle"  # idle | outgoing | incoming | active
            self.call_mode = "voice"
            self.me_live = False
            self.peer_live = False
            self.caro = self._empty_caro()
            self.rps_my_pick: str | None = None
            self.rps_peer_pick: str | None = None
            self.rps_scores = {"me": 0, "peer": 0}
            self.rps_last = ""
            self.guess_secret: int | None = None
            self.guess_status = "Bấm 'Ván mới' để bắt đầu đoán số bí mật từ 1 đến 100."
            self.guess_active = False
            self.math_qid = 0
            self.math_expr = ""
            self.math_answer: int | None = None
            self.math_scores = {"me": 0, "peer": 0}
            self.math_status = "Bấm 'Câu mới' để thi tính nhanh!"
        self._push_state()

    def _empty_caro(self) -> dict[str, Any]:
        return {
            "board": [[""] * 8 for _ in range(8)],
            "my_mark": "X",
            "turn": "X",
            "winner": "",
            "win_cells": [],
            "can_move": False,
            "active": False,
            "scores": {"X": 0, "O": 0},
        }

    def _push_state(self) -> None:
        with self.lock:
            caro = {
                **self.caro,
                "can_move": self.caro["active"] and not self.caro["winner"] and self.caro["turn"] == self.caro["my_mark"],
            }
            rps = {
                "my_pick": self.rps_my_pick or "",
                "peer_ready": self.rps_peer_pick is not None,
                "scores": dict(self.rps_scores),
                "last": self.rps_last,
            }
            guess = {"active": self.guess_active, "status": self.guess_status}
            math_g = {
                "qid": self.math_qid,
                "expr": self.math_expr,
                "scores": dict(self.math_scores),
                "status": self.math_status,
            }
            call_st = {"state": self.call_state, "mode": self.call_mode}
            live_st = {"me": self.me_live, "peer": self.peer_live}
        self.ui.set_state(call=call_st, live=live_st, caro=caro, rps=rps, guess=guess, math_g=math_g)

    def handle_ui_media(self, payload: dict[str, Any]) -> None:
        kind = payload.get("kind")
        if kind == "live":
            b64 = str(payload.get("data") or "")
            if b64 and (self.me_live or self.call_state == "active"):
                self.send_proto(f"AV_LIVE|{b64}")
            return
        if kind == "live_stop":
            with self.lock:
                self.me_live = False
            self.send_proto("LIVE_STOP")
            self._push_state()
            return
        if self.call_state != "active":
            return
        if kind == "aud":
            b64 = str(payload.get("data") or "")
            if b64:
                self.send_proto(f"AV_AUD|{b64}")
        elif kind == "vid":
            b64 = str(payload.get("data") or "")
            if b64:
                self.send_proto(f"AV_VID|{b64}")
        elif kind == "vid_off":
            self.send_proto("AV_VID|")

    def handle_ui_action(self, payload: dict[str, Any]) -> dict[str, Any] | None:
        action = payload.get("action")
        if action == "call_start":
            mode = "video" if payload.get("mode") == "video" else "voice"
            with self.lock:
                if self.call_state != "idle":
                    return {"ok": False, "error": "Đang trong cuộc gọi khác."}
                self.call_state = "outgoing"
                self.call_mode = mode
            if not self.send_proto(f"CALL_REQ|{mode}"):
                with self.lock:
                    self.call_state = "idle"
                self._push_state()
                return {"ok": False}
            self.ui.emit("sys", text=f"Đang gọi {'Video' if mode == 'video' else 'Thoại'} tới {self.peer_label}...")
            self._push_state()
            return {"ok": True}

        if action == "call_accept":
            with self.lock:
                if self.call_state != "incoming":
                    return {"ok": False}
                mode = self.call_mode
                self.call_state = "active"
            self.send_proto(f"CALL_ACC|{mode}")
            self.ui.emit("call_evt", event="start", mode=mode)
            self.ui.emit("sys", text=f"Đã kết nối cuộc gọi {'Video' if mode == 'video' else 'Thoại'}.")
            self._push_state()
            return {"ok": True}

        if action == "call_reject":
            with self.lock:
                self.call_state = "idle"
            self.send_proto("CALL_REJ")
            self.ui.emit("call_evt", event="stop")
            self.ui.emit("sys", text="Đã từ chối cuộc gọi.")
            self._push_state()
            return {"ok": True}

        if action == "call_end":
            with self.lock:
                was = self.call_state
                was_live = self.me_live
                self.call_state = "idle"
                self.me_live = False
                self.peer_live = False
            if was != "idle":
                self.send_proto("CALL_END")
            if was_live:
                self.send_proto("LIVE_STOP")
            self.ui.emit("call_evt", event="stop")
            self.ui.emit("sys", text="Đã kết thúc cuộc gọi.")
            self._push_state()
            return {"ok": True}

        if action == "live_start":
            with self.lock:
                self.me_live = True
            self.send_proto("LIVE_START")
            self.ui.emit("sys", text="🔴 Bạn đã bắt đầu Livestream màn hình.")
            self._push_state()
            return {"ok": True}

        if action == "live_stop":
            with self.lock:
                was_live = self.me_live
                self.me_live = False
            if was_live:
                self.send_proto("LIVE_STOP")
                self.ui.emit("sys", text="Đã dừng Livestream màn hình.")
                self._push_state()
            return {"ok": True}

        if action == "game_caro_start":
            with self.lock:
                scores = dict(self.caro["scores"])
                self.caro = self._empty_caro()
                self.caro["scores"] = scores
                self.caro["active"] = True
                self.caro["my_mark"] = "X"
                self.caro["turn"] = "X"
            self.send_proto("GAME|caro|start")
            self.ui.emit("sys", text="Bạn đã mở ván Caro 8×8 (Bạn đi trước: X).")
            self._push_state()
            return {"ok": True}

        if action == "game_caro_move":
            r, c = int(payload["r"]), int(payload["c"])
            with self.lock:
                if not self.caro["active"] or self.caro["winner"] or self.caro["turn"] != self.caro["my_mark"]:
                    return {"ok": False}
                if not (0 <= r < 8 and 0 <= c < 8) or self.caro["board"][r][c]:
                    return {"ok": False}
                mark = self.caro["my_mark"]
                self.caro["board"][r][c] = mark
                win = check_caro_winner(self.caro["board"], r, c, mark)
                if win:
                    self.caro["winner"] = mark
                    self.caro["win_cells"] = win
                    self.caro["scores"][mark] += 1
                    self.ui.emit("sys", text=f"🏆 Bạn ({mark}) đã thắng ván Caro!")
                elif all(cell for row in self.caro["board"] for cell in row):
                    self.caro["winner"] = "DRAW"
                    self.ui.emit("sys", text="🤝 Ván Caro hòa!")
                else:
                    self.caro["turn"] = "O" if mark == "X" else "X"
            self.send_proto(f"GAME|caro|move|{r}|{c}")
            self._push_state()
            return {"ok": True}

        if action == "game_rps_pick":
            choice = str(payload.get("choice") or "")
            if choice not in RPS_BEATS:
                return {"ok": False}
            reveal = False
            with self.lock:
                self.rps_my_pick = choice
                if self.rps_peer_pick is not None:
                    reveal = True
            self.send_proto(f"GAME|rps|pick|{choice}")
            if reveal:
                self._resolve_rps()
            else:
                self._push_state()
            return {"ok": True}

        if action == "game_guess_start":
            if self.role == "server":
                self._start_guess_as_server()
            else:
                self.send_proto("GAME|guess|req_start")
            return {"ok": True}

        if action == "game_guess_try":
            try:
                num = int(str(payload.get("num", "")).strip())
            except ValueError:
                return {"ok": False, "error": "Nhập số nguyên 1-100."}
            if not (1 <= num <= 100):
                return {"ok": False, "error": "Số phải từ 1 đến 100."}
            if self.role == "server":
                self._eval_guess_as_server(self.me_label, num)
            else:
                self.send_proto(f"GAME|guess|try|{num}")
            return {"ok": True}

        if action == "game_math_start":
            if self.role == "server":
                self._start_math_as_server()
            else:
                self.send_proto("GAME|math|req_start")
            return {"ok": True}

        if action == "game_math_ans":
            try:
                ans = int(str(payload.get("ans", "")).strip())
            except ValueError:
                return {"ok": False}
            if self.role == "server":
                self._eval_math_as_server(self.me_label, self.math_qid, ans)
            else:
                self.send_proto(f"GAME|math|ans|{self.math_qid}|{ans}")
            return {"ok": True}

        return None

    def handle_incoming_proto(self, line: str) -> bool:
        """Trả về True nếu dòng thuộc giao thức Call/AV/Game (đã xử lý)."""
        if line.startswith("CALL_REQ|"):
            mode = "video" if line.split("|", 1)[1] == "video" else "voice"
            with self.lock:
                if self.call_state != "idle":
                    self.send_proto("CALL_REJ")
                    return True
                self.call_state = "incoming"
                self.call_mode = mode
            self.ui.emit("call_evt", event="ring", mode=mode)
            self.ui.emit("sys", text=f"{self.peer_label} đang gọi {'Video' if mode == 'video' else 'Thoại'}...")
            self._push_state()
            return True

        if line.startswith("CALL_ACC|"):
            mode = "video" if line.split("|", 1)[1] == "video" else "voice"
            with self.lock:
                self.call_state = "active"
                self.call_mode = mode
            self.ui.emit("call_evt", event="start", mode=mode)
            self.ui.emit("sys", text=f"{self.peer_label} đã nhận cuộc gọi {'Video' if mode == 'video' else 'Thoại'}.")
            self._push_state()
            return True

        if line == "CALL_REJ":
            with self.lock:
                self.call_state = "idle"
            self.ui.emit("call_evt", event="stop")
            self.ui.emit("sys", text=f"{self.peer_label} đã từ chối cuộc gọi.")
            self._push_state()
            return True

        if line == "CALL_END":
            with self.lock:
                self.call_state = "idle"
                self.me_live = False
                self.peer_live = False
            self.ui.emit("call_evt", event="stop")
            self.ui.emit("sys", text=f"{self.peer_label} đã kết thúc cuộc gọi.")
            self._push_state()
            return True

        if line == "LIVE_START":
            with self.lock:
                self.peer_live = True
            self.ui.emit("sys", text=f"🔴 {self.peer_label} đã bắt đầu Livestream màn hình! Bấm 'Xem Live' để theo dõi.")
            self._push_state()
            return True

        if line == "LIVE_STOP":
            with self.lock:
                self.peer_live = False
            self.ui.emit_media("live", sender="peer", data="")
            self.ui.emit("sys", text=f"{self.peer_label} đã dừng Livestream.")
            self._push_state()
            return True

        if line.startswith("AV_AUD|"):
            if self.call_state == "active":
                self.ui.emit_media("aud", sender="peer", data=line[7:])
            return True

        if line.startswith("AV_VID|"):
            if self.call_state == "active":
                self.ui.emit_media("vid", sender="peer", data=line[7:])
            return True

        if line.startswith("AV_LIVE|"):
            if self.peer_live or self.call_state == "active":
                self.ui.emit_media("live", sender="peer", data=line[8:])
            return True

        if not line.startswith("GAME|"):
            return False

        parts = line.split("|")
        if len(parts) < 3:
            return True
        gtype, gact = parts[1], parts[2]

        if gtype == "caro":
            if gact == "start":
                with self.lock:
                    scores = dict(self.caro["scores"])
                    self.caro = self._empty_caro()
                    self.caro["scores"] = scores
                    self.caro["active"] = True
                    self.caro["my_mark"] = "O"
                    self.caro["turn"] = "X"
                self.ui.emit("sys", text=f"{self.peer_label} đã mở ván Caro 8×8 (Bạn là O).")
                self.ui.emit("open_game", tab="caro")
                self._push_state()
            elif gact == "move" and len(parts) >= 5:
                r, c = int(parts[3]), int(parts[4])
                with self.lock:
                    if not self.caro["active"] or self.caro["winner"]:
                        return True
                    peer_mark = "O" if self.caro["my_mark"] == "X" else "X"
                    if self.caro["turn"] != peer_mark or self.caro["board"][r][c]:
                        return True
                    self.caro["board"][r][c] = peer_mark
                    win = check_caro_winner(self.caro["board"], r, c, peer_mark)
                    if win:
                        self.caro["winner"] = peer_mark
                        self.caro["win_cells"] = win
                        self.caro["scores"][peer_mark] += 1
                        self.ui.emit("sys", text=f"🎮 {self.peer_label} ({peer_mark}) thắng ván Caro!")
                    elif all(cell for row in self.caro["board"] for cell in row):
                        self.caro["winner"] = "DRAW"
                        self.ui.emit("sys", text="🤝 Ván Caro hòa!")
                    else:
                        self.caro["turn"] = self.caro["my_mark"]
                self._push_state()
            return True

        if gtype == "rps" and gact == "pick" and len(parts) >= 4:
            choice = parts[3]
            if choice not in RPS_BEATS:
                return True
            reveal = False
            with self.lock:
                self.rps_peer_pick = choice
                if self.rps_my_pick is not None:
                    reveal = True
                else:
                    self.rps_last = f"{self.peer_label} đã chốt lượt — đến lượt bạn chọn!"
            if reveal:
                self._resolve_rps()
            else:
                self.ui.emit("open_game", tab="rps")
                self._push_state()
            return True

        if gtype == "guess":
            if gact == "req_start" and self.role == "server":
                self._start_guess_as_server()
            elif gact == "try" and self.role == "server" and len(parts) >= 4:
                self._eval_guess_as_server(self.peer_label, int(parts[3]))
            elif gact == "state" and len(parts) >= 5:
                with self.lock:
                    self.guess_active = parts[3] == "1"
                    self.guess_status = parts[4]
                self.ui.emit("open_game", tab="guess")
                self._push_state()
            return True

        if gtype == "math":
            if gact == "req_start" and self.role == "server":
                self._start_math_as_server()
            elif gact == "ans" and self.role == "server" and len(parts) >= 5:
                self._eval_math_as_server(self.peer_label, int(parts[3]), int(parts[4]))
            elif gact == "state" and len(parts) >= 7:
                with self.lock:
                    self.math_qid = int(parts[3])
                    self.math_expr = parts[4]
                    self.math_scores["me"] = int(parts[5])
                    self.math_scores["peer"] = int(parts[6])
                    self.math_status = parts[7] if len(parts) > 7 else ""
                self.ui.emit("open_game", tab="math")
                self._push_state()
            return True

        return True

    def _resolve_rps(self) -> None:
        with self.lock:
            me = self.rps_my_pick
            peer = self.rps_peer_pick
            self.rps_my_pick = None
            self.rps_peer_pick = None
            if not me or not peer:
                return
            if me == peer:
                outcome = f"Hòa! Cả hai đều ra {RPS_LABELS[me]}."
            elif RPS_BEATS[me] == peer:
                self.rps_scores["me"] += 1
                outcome = f"Bạn thắng! {RPS_LABELS[me]} thắng {RPS_LABELS[peer]}."
            else:
                self.rps_scores["peer"] += 1
                outcome = f"{self.peer_label} thắng! {RPS_LABELS[peer]} thắng {RPS_LABELS[me]}."
            self.rps_last = outcome
        self.ui.emit("sys", text=f"✊✌️🖐️ Oẳn Tù Tì: {outcome}")
        self._push_state()

    def _start_guess_as_server(self) -> None:
        with self.lock:
            self.guess_secret = random.randint(1, 100)
            self.guess_active = True
            self.guess_status = "Đã tạo số bí mật từ 1 đến 100 — ai đoán trúng trước sẽ thắng!"
        self.send_proto(f"GAME|guess|state|1|{self.guess_status}")
        self.ui.emit("open_game", tab="guess")
        self._push_state()

    def _eval_guess_as_server(self, who: str, num: int) -> None:
        with self.lock:
            if not self.guess_active or self.guess_secret is None:
                return
            secret = self.guess_secret
            if num == secret:
                self.guess_active = False
                self.guess_secret = None
                msg = f"🎯 {who} đoán đúng số bí mật {secret}!"
            elif num < secret:
                msg = f"{who} đoán {num} → Số bí mật LỚN HƠN."
            else:
                msg = f"{who} đoán {num} → Số bí mật NHỎ HƠN."
            self.guess_status = msg
            active_flag = "1" if self.guess_active else "0"
        self.send_proto(f"GAME|guess|state|{active_flag}|{msg}")
        if not self.guess_active:
            self.ui.emit("sys", text=msg)
        self._push_state()

    def _start_math_as_server(self) -> None:
        op = random.choice(("+", "-", "×"))
        if op == "×":
            x, y = random.randint(6, 19), random.randint(4, 14)
            ans, expr = x * y, f"{x} × {y} = ?"
        elif op == "+":
            a, b = random.randint(11, 59), random.randint(7, 39)
            ans, expr = a + b, f"{a} + {b} = ?"
        else:
            a, b = random.randint(30, 89), random.randint(7, 29)
            ans, expr = a - b, f"{a} - {b} = ?"
        with self.lock:
            self.math_qid += 1
            qid = self.math_qid
            self.math_expr = expr
            self.math_answer = ans
            self.math_status = "Ai trả lời đúng trước được +10 điểm!"
            s_sc, c_sc = self.math_scores["me"], self.math_scores["peer"]
        self.send_proto(f"GAME|math|state|{qid}|{expr}|{c_sc}|{s_sc}|Ai trả lời đúng trước được +10 điểm!")
        self.ui.emit("open_game", tab="math")
        self._push_state()

    def _eval_math_as_server(self, who: str, qid: int, ans: int) -> None:
        with self.lock:
            if qid != self.math_qid or self.math_answer is None:
                return
            if ans != self.math_answer:
                return
            if who == "Server":
                self.math_scores["me"] += 10
            else:
                self.math_scores["peer"] += 10
            s_sc, c_sc = self.math_scores["me"], self.math_scores["peer"]
            msg = f"⚡ {who} giải đúng nhanh nhất ({self.math_expr.replace('?', str(ans))})! +10đ"
            self.math_answer = None
            self.math_status = msg
        self.send_proto(f"GAME|math|state|{qid}|{self.math_expr}|{c_sc}|{s_sc}|{msg}")
        self.ui.emit("sys", text=msg)
        self._push_state()


def build_chat11_html(role: str, host: str, default_port: int) -> str:
    is_server = role == "server"
    title = "Discord DM 1:1 · Server" if is_server else "Discord DM 1:1 · Client"
    peer_label = "Client" if is_server else "Server"
    me_label = "Server" if is_server else "Bạn"
    me_color = "#23a55a" if is_server else "#5865f2"
    peer_color = "#0ea5e9" if is_server else "#23a55a"

    ip_panel = f"""
      <div class="dc-ip-box">
        <div class="dc-ip-title">
          <span>IPv4 Máy Chủ (:{default_port})</span>
          <button class="ipv4-refresh" style="padding:2px 7px;font-size:10.5px;" onclick="refreshServerIps()">↻ Làm mới</button>
        </div>
        <div id="dcIpList" class="dc-ip-list"><span style="font-size:11px;color:#949ba4;">Đang dò IP...</span></div>
      </div>""" if is_server else ""

    conn_panel = "" if is_server else f"""
      <div class="dc-conn-card">
        <div class="dc-ip-title"><span>Kết Nối Máy Chủ</span><span id="connMiniStatus" style="color:#949ba4;">Offline</span></div>
        <div style="display:grid;grid-template-columns:1fr 68px;gap:6px;">
          <input id="ipInput" class="input mono" style="padding:6px 8px;font-size:12px;" value="127.0.0.1" placeholder="IPv4" />
          <input id="portInput" class="input mono" style="padding:6px 8px;font-size:12px;" value="{default_port}" placeholder="Port" />
        </div>
        <button id="connectBtn" class="btn btn-primary" style="width:100%;padding:7px 10px;background:#5865f2;" onclick="toggleConnect()">Kết nối</button>
        <div id="epStrip" style="display:none;flex-direction:column;gap:3px;font-family:var(--font-mono);font-size:10.5px;color:#949ba4;padding-top:2px;">
          <span id="localEp" style="cursor:pointer;" onclick="copyText(this.dataset.val)"></span>
          <span id="remoteEp" style="cursor:pointer;" onclick="copyText(this.dataset.val)"></span>
        </div>
      </div>"""

    kick_btn = '<button id="kickBtn" class="btn btn-danger" onclick="kickClient()" style="display:none;padding:5px 10px;font-size:12px;">Ngắt phiên</button>' if is_server else ""
    quit_btn = '<button id="quitBtn" class="btn btn-ghost" style="padding:5px 10px;font-size:12px;" onclick="sendQuit()" disabled>/quit</button>' if not is_server else ""

    return f"""<!doctype html>
<html lang="vi">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>{title}</title>
  <style>
    {DESIGN_SYSTEM_CSS}
    body {{ background-image: none; background: #313338; }}
    .game-drawer {{ background: #2b2d31; border-color: rgba(88, 101, 242, 0.45); margin: 8px 14px 4px; }}
  </style>
</head>
<body>
  <div class="dc-app no-members">
    <!-- LEFT DISCORD DM RAIL & USER DOCK -->
    <aside class="dc-rail">
      <div class="dc-guild-head">
        <div style="display:flex;align-items:center;gap:8px;min-width:0;">
          <span class="dc-guild-name">Direct Messages</span>
          <span class="dc-guild-badge">{'HOST :' + str(default_port) if is_server else '1:1 TCP'}</span>
        </div>
      </div>

      {ip_panel}
      {conn_panel}

      <div class="dc-rail-scroll">
        <div class="dc-cat"><span>Tin Nhắn Trực Tiếp</span></div>
        <button class="dc-ch-btn active">
          <span class="dc-ch-left">
            <span class="dc-me-av" style="width:26px;height:26px;font-size:11px;background:{peer_color};">{peer_label[0]}<span id="peerDot" class="dc-me-dot off"></span></span>
            <span class="dc-ch-name">@{peer_label}</span>
          </span>
          <span id="peerLiveRailTag" class="dc-pill-live" style="display:none;">LIVE</span>
        </button>

        <div class="dc-cat" style="margin-top:8px;"><span>Cuộc Gọi & Livestream</span></div>
        <button id="railVoiceBtn" class="dc-ch-btn" onclick="startCall('voice')" disabled>
          <span class="dc-ch-left"><span>🔊</span><span class="dc-ch-name">Gọi Thoại (Voice)</span></span>
        </button>
        <button id="railVideoBtn" class="dc-ch-btn" onclick="startCall('video')" disabled>
          <span class="dc-ch-left"><span>📹</span><span class="dc-ch-name">Gọi Video (Camera)</span></span>
        </button>
        <button id="railLiveBtn" class="dc-ch-btn" onclick="toggleLivestreamFlow()" disabled>
          <span class="dc-ch-left"><span>🖥️</span><span class="dc-ch-name">Go Live (Màn hình)</span></span>
        </button>
        <button id="railGameBtn" class="dc-ch-btn" onclick="toggleGameDrawer()" disabled>
          <span class="dc-ch-left"><span>🎮</span><span class="dc-ch-name">Activities · Minigames</span></span>
        </button>
      </div>

      <!-- BOTTOM DISCORD VOICE & USER DOCK -->
      <div class="dc-dock-wrap">
        <div id="voiceBar" class="dc-voice-bar">
          <div class="dc-vb-top">
            <div>
              <div class="dc-vb-status"><span class="dot pulse"></span><span id="voiceConnTitle">Voice Connected</span></div>
              <div class="dc-vb-sub"><span id="callDuration">00:00</span> · @{peer_label}</div>
            </div>
            <button class="dc-icon-btn danger" onclick="endAllMedia()" title="Kết thúc cuộc gọi / Xem Live">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M10.68 13.31a16 16 0 0 0 3.41 2.6l1.27-1.27a2 2 0 0 1 2.11-.45c.907.339 1.85.573 2.81.7A2 2 0 0 1 22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07"/><line x1="2" y1="2" x2="22" y2="22"/></svg>
            </button>
          </div>
          <div class="mic-meter" style="width:100%;height:4px;"><div id="micMeterFill" class="mic-meter-fill"></div></div>
          <div class="dc-vb-actions">
            <button id="dockCamBtn" class="dc-vb-btn" onclick="toggleCam()">📷 Cam</button>
            <button id="dockLiveBtn" class="dc-vb-btn" onclick="toggleLivestreamFlow()">🖥️ Live</button>
            <button class="dc-vb-btn" onclick="toggleGameDrawer()">🎮 Game</button>
          </div>
        </div>

        <div class="dc-user-dock">
          <div class="dc-me">
            <div class="dc-me-av" style="background:{me_color};">{me_label[0]}<span id="meDot" class="dc-me-dot{' ' if is_server else ' off'}"></span></div>
            <div class="dc-me-meta">
              <div class="dc-me-name">{me_label}</div>
              <div id="meSub" class="dc-me-sub">{'Bind ' + host + ':' + str(default_port) if is_server else 'Chưa kết nối'}</div>
            </div>
          </div>
          <div class="dc-dock-btns">
            <button id="dockMuteBtn" class="dc-icon-btn" onclick="toggleMic()" title="Tắt / Bật Mic">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 1a3 3 0 0 0-3 3v8a3 3 0 0 0 6 0V4a3 3 0 0 0-3-3z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><line x1="12" y1="19" x2="12" y2="23"/><line x1="8" y1="23" x2="16" y2="23"/></svg>
            </button>
            <button id="dockDeafenBtn" class="dc-icon-btn" onclick="toggleDeafen()" title="Tắt / Nghe loa (Deafen)">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 18v-6a9 9 0 0 1 18 0v6"/><path d="M21 19a2 2 0 0 1-2 2h-1a2 2 0 0 1-2-2v-3a2 2 0 0 1 2-2h3zM3 19a2 2 0 0 0 2 2h1a2 2 0 0 0 2-2v-3a2 2 0 0 0-2-2H3z"/></svg>
            </button>
            <button class="dc-icon-btn" onclick="toggleGameDrawer()" title="Mở Minigames">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="2" y="6" width="20" height="12" rx="3"/><line x1="6" y1="12" x2="10" y2="12"/><line x1="8" y1="10" x2="8" y2="14"/><circle cx="15" cy="11" r="1"/><circle cx="17" cy="13" r="1"/></svg>
            </button>
          </div>
        </div>
      </div>
    </aside>

    <!-- CENTER STAGE & DM CHAT -->
    <section class="dc-main">
      <header class="dc-topbar">
        <div class="dc-tb-left">
          <span style="color:#80848e;font-size:18px;font-weight:700;">@</span>
          <span class="dc-tb-title">{peer_label}</span>
          <span id="subText" class="dc-tb-topic">{"Bind: " + host + ":" + str(default_port) + " · Chưa có client" if is_server else "Chat 1:1 · Voice · Video · Livestream màn hình"}</span>
        </div>
        <div class="dc-tb-actions">
          <div id="statusPill" class="pill {'warn' if is_server else ''}" style="padding:3px 9px;font-size:11.5px;"><span class="dot"></span><span id="statusText">{'Đang khởi tạo...' if is_server else 'Chưa kết nối'}</span></div>
          <button id="voiceBtn" class="btn btn-ghost" style="padding:5px 10px;font-size:12px;" onclick="startCall('voice')" disabled>🔊 Thoại</button>
          <button id="videoBtn" class="btn btn-ghost" style="padding:5px 10px;font-size:12px;" onclick="startCall('video')" disabled>📹 Video</button>
          <button id="liveTopBtn" class="btn btn-danger" style="padding:5px 10px;font-size:12px;" onclick="toggleLivestreamFlow()" disabled>🔴 Go Live</button>
          <button id="gameToggleBtn" class="btn btn-amber" style="padding:5px 10px;font-size:12px;" onclick="toggleGameDrawer()" disabled>🎮 Game</button>
          {kick_btn}
        </div>
      </header>

      <div id="errorCard" class="error-card hidden" style="margin:8px 14px 0;">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#f43f5e" stroke-width="2" style="flex-shrink:0;margin-top:2px;"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>
        <div><div id="errorTitle" class="error-title"></div><div id="errorDetail" class="error-detail"></div></div>
      </div>

      <!-- Incoming / Outgoing Call Banner -->
      <div id="callRingBanner" class="call-ring-banner" style="margin:8px 14px 0;">
        <div style="display:flex;align-items:center;gap:10px;">
          <span class="dot pulse" style="color:#34d399;width:10px;height:10px;"></span>
          <span id="callRingText" style="font-weight:600;">Đang gọi...</span>
        </div>
        <div style="display:flex;gap:8px;">
          <button id="acceptCallBtn" class="btn btn-emerald" onclick="acceptCall()">Nghe máy</button>
          <button id="rejectCallBtn" class="btn btn-danger" onclick="rejectOrCancelCall()">Từ chối</button>
        </div>
      </div>

      <!-- Peer Livestream Notification Banner -->
      <div id="liveBanner" class="dc-live-banner">
        <span style="font-size:12.5px;font-weight:600;color:#fecdd3;">🔴 {peer_label} đang phát trực tiếp màn hình!</span>
        <button class="dc-pill-watch" onclick="watchPeerLive()">Xem Live ngay</button>
      </div>

      <!-- DISCORD CALL & LIVESTREAM STAGE -->
      <section id="callStage" class="call-stage">
        <div class="call-stage-head">
          <div style="display:flex;align-items:center;gap:8px;">
            <span style="font-size:12px;font-weight:700;color:#dbdee1;">🔊 Đàm thoại & Livestream 1:1</span>
            <span id="stageFocusPill" style="display:none;font-size:11px;padding:2px 8px;border-radius:999px;background:#5865f2;color:#fff;font-weight:600;">Spotlight · Bấm tile để thu về lưới</span>
          </div>
          <div style="display:flex;align-items:center;gap:6px;">
            <button id="clearFocusBtn" class="btn btn-ghost" style="display:none;padding:4px 9px;font-size:11.5px;" onclick="setSpotlight(null)">Xem dạng Lưới</button>
            <button id="expandCallBtn" class="btn btn-ghost" style="padding:4px 9px;font-size:11.5px;" onclick="toggleExpandCall()">Mở rộng Stage</button>
          </div>
        </div>
        <div id="videoGrid" class="video-grid"></div>
        <div class="call-controls">
          <button id="muteBtn" class="dc-ctrl-pill" onclick="toggleMic()">🎙️ Tắt Mic</button>
          <button id="camBtn" class="dc-ctrl-pill" onclick="toggleCam()">📷 Bật Cam</button>
          <button id="shareBtn" class="dc-ctrl-pill" onclick="toggleLivestreamFlow()">🖥️ Go Live</button>
          <button class="dc-ctrl-pill hangup" onclick="endAllMedia()">📞 Kết thúc</button>
        </div>
      </section>

      <!-- Minigames Drawer -->
      <section id="gameDrawer" class="game-drawer">
        <div class="game-tabs">
          <div class="tab-group">
            <button class="tab-btn active" id="tab_caro" onclick="switchGameTab('caro')">❌⭕ Caro 8×8</button>
            <button class="tab-btn" id="tab_rps" onclick="switchGameTab('rps')">✊✌️🖐️ Oẳn Tù Tì</button>
            <button class="tab-btn" id="tab_guess" onclick="switchGameTab('guess')">🎯 Đoán Số 1-100</button>
            <button class="tab-btn" id="tab_math" onclick="switchGameTab('math')">⚡ Tính Nhanh</button>
          </div>
          <button class="btn btn-ghost" style="padding:4px 10px;font-size:11.5px;" onclick="toggleGameDrawer(false)">Đóng</button>
        </div>

        <div id="pane_caro">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;flex-wrap:wrap;gap:8px;">
            <span id="caroInfo" style="font-size:12.5px;color:#dbdee1;font-weight:600;">Bấm 'Ván mới' để thách đấu Caro 8×8 (4 ô liên tiếp thắng)</span>
            <div style="display:flex;gap:8px;align-items:center;">
              <span id="caroScore" class="pill info" style="font-size:11.5px;">X 0 - 0 O</span>
              <button class="btn btn-primary" style="padding:5px 11px;font-size:12px;" onclick="postAction({{action:'game_caro_start'}})">Ván mới</button>
            </div>
          </div>
          <div id="caroBoard" class="caro-board"></div>
        </div>

        <div id="pane_rps" style="display:none;text-align:center;">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
            <span id="rpsStatus" style="font-size:13px;font-weight:600;color:#dbdee1;">Chọn một nước đi bí mật!</span>
            <span id="rpsScore" class="pill info" style="font-size:11.5px;">Bạn 0 - 0 {peer_label}</span>
          </div>
          <div class="rps-choices">
            <button class="rps-btn" id="rps_rock" onclick="pickRps('rock')">✊ Búa</button>
            <button class="rps-btn" id="rps_scissors" onclick="pickRps('scissors')">✌️ Kéo</button>
            <button class="rps-btn" id="rps_paper" onclick="pickRps('paper')">🖐️ Bao</button>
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
          <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;margin-bottom:8px;flex-wrap:wrap;">
            <span id="mathScore" class="pill info" style="font-size:11.5px;">Bạn 0 - 0 {peer_label}</span>
            <button class="btn btn-primary" style="padding:5px 11px;font-size:12px;" onclick="postAction({{action:'game_math_start'}})">Câu hỏi mới</button>
          </div>
          <div id="mathExpr" style="font-size:22px;font-weight:800;font-family:var(--font-mono);text-align:center;padding:8px 0;color:#c7d2fe;">—</div>
          <div id="mathStatus" style="font-size:12px;color:#949ba4;text-align:center;margin-bottom:8px;"></div>
          <div style="display:flex;gap:8px;">
            <input id="mathInput" class="input mono" type="number" placeholder="Nhập đáp án..." />
            <button class="btn btn-emerald" onclick="submitMath()">Trả lời!</button>
          </div>
        </div>
      </section>

      <main id="chatList" class="dc-chat-scroll"></main>

      <footer class="dc-composer-wrap">
        <div class="dc-composer">
          <button class="dc-composer-plus" onclick="toggleGameDrawer()" title="Mở Minigames / Activities">+</button>
          <input id="msgInput" class="composer-input" placeholder="Nhắn tới @{peer_label}... (Enter để gửi)" disabled />
          {quit_btn}
          <button id="sendBtn" class="btn btn-emerald" style="padding:6px 12px;" onclick="sendChat()" disabled>
            <span>Gửi</span>
          </button>
        </div>
      </footer>
    </section>

    <button id="jumpBtn" class="jump-pill" onclick="scrollBottom(true)">↓ Tin nhắn mới</button>
    <div id="toast" class="toast"></div>
  </div>

  <script>
    {COMMON_CLIENT_JS}
    {AV_ENGINE_JS}
    {MINIGAME_JS}

    const IS_SERVER = {'true' if is_server else 'false'};
    const PEER_LABEL = "{peer_label}";
    const ME_LABEL = "{me_label}";
    const ME_COLOR = "{me_color}";
    const PEER_COLOR = "{peer_color}";
    let lastSeq = 0;
    let lastMediaSeq = 0;
    let currentState = {{}};
    let lastSender = null;
    let lastTime = null;
    let autoScroll = true;
    let focusedTileKey = null;
    let lastStageSig = "";
    let watchingPeerLive = false;
    let cachedPeerVid = "";
    let cachedPeerLive = "";

    const chatList = document.getElementById("chatList");
    const jumpBtn = document.getElementById("jumpBtn");
    const msgInput = document.getElementById("msgInput");

    const av = new AVEngine(
      () => "me",
      () => {{ updateCallButtons(); renderStage(); }},
      (isLive) => {{
        postAction({{ action: isLive ? "live_start" : "live_stop" }});
        focusedTileKey = isLive ? "live_me" : (focusedTileKey === "live_me" ? null : focusedTileKey);
        updateCallButtons();
        renderStage();
      }}
    );

    function watchPeerLive() {{
      watchingPeerLive = true;
      av.canHear = true;
      focusedTileKey = "live_peer";
      updateCallButtons();
      renderStage();
    }}

    function unwatchPeerLive() {{
      watchingPeerLive = false;
      cachedPeerLive = "";
      if (focusedTileKey === "live_peer") focusedTileKey = null;
      updateCallButtons();
      renderStage();
    }}

    function setSpotlight(tileKey) {{
      focusedTileKey = (focusedTileKey === tileKey) ? null : tileKey;
      renderStage();
    }}

    function toggleExpandCall() {{
      const st = document.getElementById("callStage");
      const exp = st.classList.toggle("expanded");
      document.getElementById("expandCallBtn").textContent = exp ? "Thu gọn" : "Mở rộng Stage";
    }}

    function updateCallButtons() {{
      const callActive = (currentState.call?.state === "active") || av.active;
      const liveSt = currentState.live || {{ me: false, peer: false }};
      const showPeerLive = !!liveSt.peer && (watchingPeerLive || callActive);
      const anyStage = callActive || av.livestreaming || showPeerLive;

      document.getElementById("voiceBar").classList.toggle("show", anyStage);
      document.getElementById("callStage").classList.toggle("show", anyStage);

      const vcTitle = document.getElementById("voiceConnTitle");
      if (av.livestreaming) vcTitle.textContent = "Đang Livestream";
      else if (callActive) vcTitle.textContent = "Voice Connected";
      else if (showPeerLive) vcTitle.textContent = "Đang xem Live";

      const isMuted = av.micMuted || av.deafened;
      const muteBtn = document.getElementById("muteBtn");
      muteBtn.textContent = isMuted ? "🎙️ Bật Mic" : "🎙️ Tắt Mic";
      muteBtn.className = "dc-ctrl-pill" + (isMuted ? " muted-red" : " on");
      document.getElementById("dockMuteBtn").className = "dc-icon-btn" + (isMuted ? " danger" : "");
      document.getElementById("dockDeafenBtn").className = "dc-icon-btn" + (av.deafened ? " danger" : "");

      const camBtn = document.getElementById("camBtn");
      camBtn.textContent = av.camOff ? "📷 Bật Cam" : "📷 Tắt Cam";
      camBtn.className = "dc-ctrl-pill" + (av.camOff ? "" : " on");
      document.getElementById("dockCamBtn").className = "dc-vb-btn" + (av.camOff ? "" : " active");

      const shareBtn = document.getElementById("shareBtn");
      shareBtn.textContent = av.livestreaming ? "⏹️ Dừng Live" : "🖥️ Go Live";
      shareBtn.className = "dc-ctrl-pill" + (av.livestreaming ? " live-on" : "");
      const dockLive = document.getElementById("dockLiveBtn");
      dockLive.textContent = av.livestreaming ? "⏹️ Live" : "🖥️ Live";
      dockLive.className = "dc-vb-btn" + (av.livestreaming ? " live-active" : "");
      const topLive = document.getElementById("liveTopBtn");
      topLive.textContent = av.livestreaming ? "⏹️ Dừng Live" : "🔴 Go Live";

      document.getElementById("peerLiveRailTag").style.display = liveSt.peer ? "inline-flex" : "none";
      const showLiveBanner = !!liveSt.peer && !showPeerLive && !!currentState.active_chat;
      document.getElementById("liveBanner").classList.toggle("show", showLiveBanner);
    }}

    function createTile(item, isFocused) {{
      const tile = document.createElement("div");
      tile.className = "video-tile" + (item.kind === "live" ? " live-card" : "") + (isFocused ? " focused" : "");
      if (item.key === "cam_peer") tile.id = "tile_peer";
      else if (item.key === "cam_me") tile.id = "tile_me";
      else tile.id = "tile_" + item.key;

      if (item.key === "live_me") {{
        tile.innerHTML = `
          <span class="live-badge"><span class="live-badge-dot"></span>LIVE</span>
          <span class="tile-zoom-hint">${{isFocused ? 'Thu về lưới' : 'Phóng to'}}</span>
          <video id="localLivePreviewVid" muted autoplay playsinline></video>
          <div class="video-label">🖥️ ${{escHtml(ME_LABEL)}} (Bạn đang Live)</div>`;
      }} else if (item.key === "live_peer") {{
        tile.innerHTML = `
          <span class="live-badge"><span class="live-badge-dot"></span>LIVE</span>
          <span class="tile-zoom-hint">${{isFocused ? 'Thu về lưới' : 'Phóng to'}}</span>
          <button onclick="event.stopPropagation();unwatchPeerLive()" style="position:absolute;bottom:8px;right:8px;z-index:3;padding:3px 8px;border-radius:5px;border:none;background:rgba(218,55,60,0.9);color:#fff;font-size:11px;font-weight:700;cursor:pointer;">Ngừng xem</button>
          <div id="live_wait_peer" class="video-avatar-fallback" style="width:auto;height:auto;border-radius:8px;padding:12px 16px;font-size:13px;background:#2b2d31;${{cachedPeerLive ? 'display:none;' : ''}}">Đang tải stream của ${{escHtml(PEER_LABEL)}}...</div>
          <img id="live_img_peer" src="${{cachedPeerLive ? 'data:image/jpeg;base64,' + cachedPeerLive : ''}}" style="display:${{cachedPeerLive ? 'block' : 'none'}};" />
          <div class="video-label">🖥️ ${{escHtml(PEER_LABEL)}} đang Live</div>`;
      }} else if (item.key === "cam_peer") {{
        tile.innerHTML = `
          <span class="tile-zoom-hint">${{isFocused ? 'Thu về lưới' : 'Phóng to'}}</span>
          <div id="av_peer" class="video-avatar-fallback" style="background:${{PEER_COLOR}};${{cachedPeerVid ? 'display:none;' : ''}}">${{escHtml(PEER_LABEL[0])}}</div>
          <img id="vid_peer" src="${{cachedPeerVid ? 'data:image/jpeg;base64,' + cachedPeerVid : ''}}" style="display:${{cachedPeerVid ? 'block' : 'none'}};" />
          <div class="video-label">${{escHtml(PEER_LABEL)}}</div>`;
      }} else {{
        const showVid = !av.camOff;
        tile.innerHTML = `
          <span class="tile-zoom-hint">${{isFocused ? 'Thu về lưới' : 'Phóng to'}}</span>
          <div id="av_me" class="video-avatar-fallback" style="background:${{ME_COLOR}};${{showVid ? 'display:none;' : ''}}">${{escHtml(ME_LABEL[0])}}</div>
          <video id="localPreviewVid" muted autoplay playsinline style="display:${{showVid ? 'block' : 'none'}};"></video>
          <div class="video-label">${{escHtml(ME_LABEL)}} (Bạn)${{(av.micMuted || av.deafened) ? ' 🔇' : ''}}</div>`;
      }}
      tile.onclick = () => setSpotlight(item.key);
      return tile;
    }}

    function renderStage() {{
      const callActive = (currentState.call?.state === "active") || av.active;
      const liveSt = currentState.live || {{ me: false, peer: false }};
      const showPeerLive = !!liveSt.peer && (watchingPeerLive || callActive);
      const anyStage = callActive || av.livestreaming || showPeerLive;
      document.getElementById("callStage").classList.toggle("show", anyStage);
      if (!anyStage) {{ lastStageSig = ""; return; }}

      const tiles = [];
      if (showPeerLive) tiles.push({{ key: "live_peer", kind: "live" }});
      if (av.livestreaming) tiles.push({{ key: "live_me", kind: "live" }});
      if (callActive) {{
        tiles.push({{ key: "cam_peer", kind: "cam" }});
        tiles.push({{ key: "cam_me", kind: "cam" }});
      }}

      if (focusedTileKey && !tiles.some(t => t.key === focusedTileKey)) focusedTileKey = null;
      const focusItem = focusedTileKey ? tiles.find(t => t.key === focusedTileKey) : null;
      document.getElementById("stageFocusPill").style.display = focusItem ? "inline-flex" : "none";
      document.getElementById("clearFocusBtn").style.display = focusItem ? "inline-flex" : "none";

      const sig = tiles.map(t => t.key).join("|") + "::" + (focusItem ? focusItem.key : "");
      if (sig === lastStageSig) {{
        av.syncLocalPreviews();
        return;
      }}
      lastStageSig = sig;

      const grid = document.getElementById("videoGrid");
      grid.innerHTML = "";
      if (focusItem) {{
        grid.className = "video-grid has-spotlight";
        const mainWrap = document.createElement("div");
        mainWrap.className = "spotlight-main";
        mainWrap.appendChild(createTile(focusItem, true));
        grid.appendChild(mainWrap);
        const others = tiles.filter(t => t.key !== focusItem.key);
        if (others.length > 0) {{
          const strip = document.createElement("div");
          strip.className = "spotlight-thumbs";
          for (const t of others) strip.appendChild(createTile(t, false));
          grid.appendChild(strip);
        }}
      }} else {{
        grid.className = "video-grid";
        for (const t of tiles) grid.appendChild(createTile(t, false));
      }}
      av.syncLocalPreviews();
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

    function appendSystem(text, time) {{
      lastSender = null;
      const el = document.createElement("div");
      el.className = "sys-pill";
      el.textContent = `${{time}} · ${{text}}`;
      chatList.appendChild(el);
      scrollBottom(false);
    }}

    function appendMessage(sender, text, isMe, time) {{
      const key = isMe ? "__ME__" : sender;
      const grouped = (lastSender === key && lastTime === time);
      lastSender = key;
      lastTime = time;
      const row = document.createElement("div");
      row.className = `dc-msg${{grouped ? " grouped" : ""}}`;
      const avHtml = grouped
        ? `<div class="dc-msg-av spacer"></div>`
        : `<div class="dc-msg-av" style="background:${{isMe ? ME_COLOR : PEER_COLOR}}">${{escHtml(sender.slice(0,1).toUpperCase())}}</div>`;
      const metaHtml = grouped ? "" : `<div class="dc-msg-head"><span class="dc-msg-author${{isMe ? " self" : ""}}">${{escHtml(sender)}}</span><span class="dc-msg-time">${{time}}</span></div>`;
      row.innerHTML = `
        ${{avHtml}}
        <div class="dc-msg-body">
          ${{metaHtml}}
          <div style="display:flex;align-items:flex-start;justify-content:space-between;gap:8px;">
            <div class="dc-msg-text">${{escHtml(text)}}</div>
            <button class="copy-btn" title="Sao chép" onclick="copyText(${{JSON.stringify(text)}})"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg></button>
          </div>
        </div>`;
      chatList.appendChild(row);
      scrollBottom(isMe);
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

    function startCall(mode) {{ postAction({{ action: "call_start", mode }}); }}
    function acceptCall() {{ postAction({{ action: "call_accept" }}); }}
    function rejectOrCancelCall() {{ postAction({{ action: currentState.call?.state === "incoming" ? "call_reject" : "call_end" }}); }}
    async function endAllMedia() {{
      watchingPeerLive = false;
      av.canHear = false;
      if (av.livestreaming) av.stopLivestream();
      await postAction({{ action: "call_end" }});
      av.stop();
      renderStage();
    }}
    function toggleMic() {{ if (av.active) av.toggleMic(); }}
    function toggleDeafen() {{
      av.toggleDeafen();
      showToast(av.deafened ? "Đã tắt âm thanh đến (Deafen)" : "Đã bật lại âm thanh");
    }}
    function toggleCam() {{
      if (!av.active) {{ startCall("video"); return; }}
      av.toggleCam();
    }}
    async function toggleLivestreamFlow() {{
      if (!currentState.active_chat) return;
      await av.toggleLivestream();
      renderStage();
    }}

    function pickRps(choice) {{ postAction({{ action: "game_rps_pick", choice }}); }}
    function submitGuess() {{
      const inp = document.getElementById("guessInput");
      postAction({{ action: "game_guess_try", num: inp.value }}).then(r => {{ if (!r.ok && r.error) showToast(r.error); }});
      inp.value = ""; inp.focus();
    }}
    function submitMath() {{
      const inp = document.getElementById("mathInput");
      postAction({{ action: "game_math_ans", ans: inp.value }});
      inp.value = ""; inp.focus();
    }}
    document.getElementById("guessInput").addEventListener("keydown", e => {{ if (e.key === "Enter") submitGuess(); }});
    document.getElementById("mathInput").addEventListener("keydown", e => {{ if (e.key === "Enter") submitMath(); }});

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
      pill.className = "pill " + (st.pill_kind || (IS_SERVER ? "warn" : ""));
      pill.querySelector(".dot").className = "dot" + (st.active_chat || st.connecting || (IS_SERVER && st.pill_kind !== "err") ? " pulse" : "");
      document.getElementById("statusText").textContent = st.status || "";

      const ready = !!st.active_chat;
      msgInput.disabled = !ready;
      document.getElementById("sendBtn").disabled = !ready;
      document.getElementById("voiceBtn").disabled = !ready || (st.call && st.call.state !== "idle");
      document.getElementById("videoBtn").disabled = !ready || (st.call && st.call.state !== "idle");
      document.getElementById("liveTopBtn").disabled = !ready;
      document.getElementById("gameToggleBtn").disabled = !ready;
      document.getElementById("railVoiceBtn").disabled = !ready || (st.call && st.call.state !== "idle");
      document.getElementById("railVideoBtn").disabled = !ready || (st.call && st.call.state !== "idle");
      document.getElementById("railLiveBtn").disabled = !ready;
      document.getElementById("railGameBtn").disabled = !ready;
      document.getElementById("peerDot").className = "dc-me-dot" + (ready ? "" : " off");
      if (!ready) {{
        toggleGameDrawer(false);
        watchingPeerLive = false;
        cachedPeerLive = "";
        cachedPeerVid = "";
        if (av.active || av.livestreaming) av.stop();
      }}

      if (IS_SERVER) {{
        document.getElementById("subText").textContent = st.peer ? `Bind: {host}:{default_port} · Client: ${{st.peer}}` : `Bind: {host}:{default_port} · Đang chờ client`;
        document.getElementById("kickBtn").style.display = ready ? "inline-flex" : "none";
      }} else {{
        const mini = document.getElementById("connMiniStatus");
        if (mini) mini.textContent = st.status || "";
        document.getElementById("meDot").className = "dc-me-dot" + (ready ? "" : " off");
        document.getElementById("meSub").textContent = ready ? "Đã kết nối Server" : (st.connecting ? "Đang kết nối..." : "Chưa kết nối");
        const locked = !!(ready || st.connecting);
        document.getElementById("ipInput").disabled = locked;
        document.getElementById("portInput").disabled = locked;
        document.getElementById("quitBtn").disabled = !ready;
        const cbtn = document.getElementById("connectBtn");
        if (st.connecting) {{ cbtn.disabled = true; cbtn.textContent = "Đang kết nối..."; }}
        else if (ready) {{ cbtn.disabled = false; cbtn.textContent = "Ngắt kết nối"; cbtn.className = "btn btn-danger"; }}
        else {{ cbtn.disabled = false; cbtn.textContent = "Kết nối"; cbtn.className = "btn btn-primary"; }}

        const epStrip = document.getElementById("epStrip");
        if (st.local_ep && st.remote_ep) {{
          epStrip.style.display = "flex";
          const le = document.getElementById("localEp");
          const re = document.getElementById("remoteEp");
          le.dataset.val = st.local_ep; re.dataset.val = st.remote_ep;
          le.textContent = `Local: ${{st.local_ep}}`; re.textContent = `Remote: ${{st.remote_ep}}`;
        }} else {{
          epStrip.style.display = "none";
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

      const callSt = st.call || {{ state: "idle", mode: "voice" }};
      const ringBanner = document.getElementById("callRingBanner");
      if (callSt.state === "incoming" || callSt.state === "outgoing") {{
        ringBanner.classList.add("show");
        document.getElementById("callRingText").textContent = callSt.state === "incoming"
          ? `${{PEER_LABEL}} đang gọi ${{callSt.mode === "video" ? "Video" : "Thoại"}}...`
          : `Đang đổ chuông ${{PEER_LABEL}} (${{callSt.mode === "video" ? "Video" : "Thoại"}})...`;
        document.getElementById("acceptCallBtn").style.display = callSt.state === "incoming" ? "inline-flex" : "none";
        document.getElementById("rejectCallBtn").textContent = callSt.state === "incoming" ? "Từ chối" : "Hủy cuộc gọi";
      }} else {{
        ringBanner.classList.remove("show");
      }}

      if (!(st.live && st.live.peer)) {{
        watchingPeerLive = false;
        cachedPeerLive = "";
      }}
      updateCallButtons();
      renderStage();

      if (st.caro) {{
        const c = st.caro;
        document.getElementById("caroScore").textContent = `X ${{c.scores.X}} - ${{c.scores.O}} O`;
        let info = "Bấm 'Ván mới' để thách đấu Caro 8×8";
        if (c.active) {{
          if (c.winner === "DRAW") info = "🤝 Hòa nhau! Bấm 'Ván mới' để chơi lại.";
          else if (c.winner) info = c.winner === c.my_mark ? `🏆 Bạn (${{c.winner}}) thắng!` : `🎮 ${{PEER_LABEL}} (${{c.winner}}) thắng!`;
          else info = c.can_move ? `Đến lượt bạn (${{c.my_mark}})` : `Đang chờ ${{PEER_LABEL}} (${{c.turn}}) đánh...`;
        }}
        document.getElementById("caroInfo").textContent = info;
        renderCaroBoard("caroBoard", c, (r, col) => postAction({{ action: "game_caro_move", r, c: col }}));
      }}
      if (st.rps) {{
        const r = st.rps;
        document.getElementById("rpsScore").textContent = `Bạn ${{r.scores.me}} - ${{r.scores.peer}} ${{PEER_LABEL}}`;
        document.getElementById("rpsStatus").textContent = r.my_pick
          ? "Đã khóa lựa chọn! Đang chờ đối phương..."
          : (r.last || "Chọn ✊ Búa, ✌️ Kéo hoặc 🖐️ Bao!");
        for (const k of ["rock", "scissors", "paper"]) {{
          document.getElementById("rps_" + k).className = "rps-btn" + (r.my_pick === k ? " picked" : "");
        }}
      }}
      if (st.guess) document.getElementById("guessStatus").textContent = st.guess.status || "";
      if (st.math_g) {{
        document.getElementById("mathScore").textContent = `Bạn ${{st.math_g.scores.me}} - ${{st.math_g.scores.peer}} ${{PEER_LABEL}}`;
        document.getElementById("mathExpr").textContent = st.math_g.expr || "—";
        document.getElementById("mathStatus").textContent = st.math_g.status || "";
      }}
    }}

    async function toggleConnect() {{
      if (currentState.active_chat) {{ await sendQuit(); return; }}
      const host = document.getElementById("ipInput").value.trim() || "127.0.0.1";
      const port = document.getElementById("portInput").value.trim();
      const res = await postAction({{ action: "connect", host, port }});
      if (res.ok) setTimeout(() => msgInput.focus(), 100);
    }}
    async function sendChat() {{
      const text = msgInput.value.trim();
      if (!text || !currentState.active_chat) return;
      msgInput.value = "";
      if (!IS_SERVER && text.toLowerCase() === "/quit") {{ await sendQuit(); return; }}
      await postAction({{ action: "send", text }});
      msgInput.focus();
    }}
    async function sendQuit() {{ await postAction({{ action: "quit" }}); }}
    async function kickClient() {{ await postAction({{ action: "kick" }}); }}

    msgInput.addEventListener("keydown", e => {{
      if (e.key === "Enter" && !e.shiftKey) {{ e.preventDefault(); sendChat(); }}
    }});

    async function pollLoop() {{
      while (true) {{
        try {{
          const res = await fetch(`/api/events?since=${{lastSeq}}&msince=${{lastMediaSeq}}`);
          const data = await res.json();
          lastSeq = data.seq;
          lastMediaSeq = data.media_seq || lastMediaSeq;
          applyState(data.state);
          for (const ev of data.events) {{
            if (ev.kind === "msg") appendMessage(ev.sender, ev.text, ev.is_me, ev.time);
            else if (ev.kind === "sys") appendSystem(ev.text, ev.time);
            else if (ev.kind === "open_game") {{ toggleGameDrawer(true); switchGameTab(ev.tab); }}
            else if (ev.kind === "call_evt") {{
              if (ev.event === "ring") av.playRingtone();
              else if (ev.event === "start") {{ av.stopRingtone(); av.start(ev.mode === "video"); }}
              else if (ev.event === "stop") av.stop();
            }}
          }}
          for (const m of (data.media || [])) {{
            if (m.kind === "aud") av.playIncomingAudio(m.sender, m.data);
            else if (m.kind === "vid") {{
              cachedPeerVid = m.data || "";
              av.updateIncomingVideo(m.sender, m.data);
            }} else if (m.kind === "live") {{
              cachedPeerLive = m.data || "";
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
