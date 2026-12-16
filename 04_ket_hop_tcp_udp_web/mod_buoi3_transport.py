# -*- coding: utf-8 -*-
"""Phân hệ Lab Buổi 3 — Tầng Giao Vận: Thí nghiệm Text TCP/UDP, Port & Gọi Thoại UDP/TCP.

Tương thích hoàn toàn giao thức dây (wire-compatible) với `lab_transport_web/app.py` gốc của Buổi 3:
- Text TCP (newline-delimited + ACK_APP) & Text UDP (datagram + ACK_APP).
- Voice TCP (raw PCM 16kHz mono int16, 320 frames = 20ms = 640 bytes, TCP_NODELAY).
- Voice UDP (VOICE_LAB_HELLO / VOICE_LAB_OK + AUD0 + uint32 seq + 640B PCM),
  hỗ trợ mô phỏng Loss 0-30%, hiển thị trực tiếp Sequence Number và mô phỏng Jitter/Delay.
"""

from __future__ import annotations

import queue
import random
import socket
import struct
import threading
import time
from typing import Any

from core_ui import (
    ENCODING,
    UnifiedHub,
    enable_tcp_nodelay,
    format_endpoint,
    local_ip_hint,
    safe_close,
)

BUFFER = 4096

# Cấu hình chuẩn Lab Buổi 3 (20 ms @ 16 kHz mono int16)
SAMPLE_RATE = 16000
CHANNELS = 1
DTYPE = "int16"
BLOCK_FRAMES = 320
SAMPLE_WIDTH = 2
CHUNK_BYTES = BLOCK_FRAMES * CHANNELS * SAMPLE_WIDTH
UDP_MAGIC = b"AUD0"
HELLO = b"VOICE_LAB_HELLO"
HELLO_ACK = b"VOICE_LAB_OK"


def parse_device_id(val: Any) -> int | None:
    if val in (None, "", "default"):
        return None
    return int(val)


def load_sounddevice():
    """Nạp sounddevice và chuyển lỗi cài đặt thành thông báo rõ ràng."""
    try:
        import sounddevice as sd
        return sd
    except ModuleNotFoundError as exc:
        if getattr(exc, "name", None) == "sounddevice":
            raise RuntimeError(
                "Thiếu thư viện âm thanh 'sounddevice'. Hãy đóng lab và chạy qua "
                "START_LAB.bat để chương trình tự cài đặt và xác minh thư viện."
            ) from exc
        raise RuntimeError(f"Không khởi tạo được thư viện âm thanh: {exc}") from exc
    except Exception as exc:
        raise RuntimeError(f"Không khởi tạo được thư viện âm thanh sounddevice: {exc}") from exc


def query_audio_devices() -> dict[str, Any]:
    sd = load_sounddevice()
    devices = sd.query_devices()
    default_in, default_out = sd.default.device
    result = []
    for idx, dev in enumerate(devices):
        result.append(
            {
                "id": idx,
                "name": dev.get("name", f"Device {idx}"),
                "inputs": int(dev.get("max_input_channels", 0)),
                "outputs": int(dev.get("max_output_channels", 0)),
            }
        )
    return {
        "ok": True,
        "devices": result,
        "default_input": int(default_in) if default_in is not None else -1,
        "default_output": int(default_out) if default_out is not None else -1,
    }


def validate_audio_settings(
    input_device: int | None = None,
    output_device: int | None = None,
    open_test: bool = False,
):
    """Kiểm tra cấu hình audio thực tế của lab (16 kHz, mono, int16)."""
    sd = load_sounddevice()
    try:
        sd.check_input_settings(
            device=input_device, channels=CHANNELS, dtype=DTYPE, samplerate=SAMPLE_RATE
        )
        sd.check_output_settings(
            device=output_device, channels=CHANNELS, dtype=DTYPE, samplerate=SAMPLE_RATE
        )
        if open_test:
            inp = out = None
            try:
                inp = sd.RawInputStream(
                    samplerate=SAMPLE_RATE,
                    blocksize=BLOCK_FRAMES,
                    channels=CHANNELS,
                    dtype=DTYPE,
                    device=input_device,
                )
                out = sd.RawOutputStream(
                    samplerate=SAMPLE_RATE,
                    blocksize=BLOCK_FRAMES,
                    channels=CHANNELS,
                    dtype=DTYPE,
                    device=output_device,
                )
                inp.start()
                out.start()
                time.sleep(0.05)
            finally:
                for stream in (inp, out):
                    if stream is not None:
                        try:
                            stream.stop()
                        except Exception:
                            pass
                        try:
                            stream.close()
                        except Exception:
                            pass
    except Exception as exc:
        raise RuntimeError(
            f"Không mở được Microphone/Loa ở cấu hình {SAMPLE_RATE} Hz, mono, {DTYPE}: {exc}. "
            "Hãy chọn đúng thiết bị, kiểm tra quyền Microphone của Windows hoặc thử tai nghe/loa khác."
        ) from exc
    return sd


def recv_exact(sock: socket.socket, size: int, stop_event: threading.Event) -> bytes | None:
    data = bytearray()
    while len(data) < size and not stop_event.is_set():
        try:
            chunk = sock.recv(size - len(data))
        except socket.timeout:
            continue
        except OSError:
            return None
        if not chunk:
            return None
        data.extend(chunk)
    return bytes(data) if len(data) == size else None


class TextLabModule:
    """Bài 1 (Buổi 3): Quan sát sự khác biệt giữa TCP và UDP qua gửi/nhận Text & đổi Port."""

    def __init__(self, hub: UnifiedHub) -> None:
        self.hub = hub
        self.lock = threading.Lock()

        self.server_sock: socket.socket | None = None
        self.server_thread: threading.Thread | None = None
        self.server_stop = threading.Event()
        self.server_proto: str | None = None
        self.server_port: int | None = None
        self.server_rx_count = 0

        self.client_sock: socket.socket | None = None
        self.client_proto: str | None = None
        self.client_peer: tuple[str, int] | None = None
        self.client_local: str = "—"
        self.client_tx_count = 0
        self._sync_state()

    def _sync_state(self, last_reply: str = "") -> None:
        self.hub.update_state(
            "b3_text",
            server_running=self.server_sock is not None and not self.server_stop.is_set(),
            server_proto=self.server_proto or "",
            server_port=self.server_port or 5001,
            server_rx_count=self.server_rx_count,
            client_ready=self.client_sock is not None,
            client_proto=self.client_proto or "",
            client_peer=format_endpoint(self.client_peer),
            client_local=self.client_local,
            client_tx_count=self.client_tx_count,
            last_reply=last_reply,
        )

    def stop_server(self) -> None:
        self.server_stop.set()
        sock = self.server_sock
        self.server_sock = None
        self.server_thread = None
        proto = self.server_proto
        self.server_proto = None
        self.server_port = None
        safe_close(sock)
        if proto:
            self.hub.add_log("TEXT", f"Đã dừng máy nhận {proto.upper()}.")
        self._sync_state()

    def start_server(self, proto: str, port: int) -> None:
        proto = proto.lower().strip()
        if proto not in ("tcp", "udp"):
            raise ValueError("Giao thức phải là 'tcp' hoặc 'udp'.")
        if not (1 <= port <= 65535):
            raise ValueError("Port phải nằm trong khoảng 1–65535.")

        self.stop_server()
        self.server_stop = threading.Event()
        self.server_proto = proto
        self.server_port = port
        self.server_rx_count = 0

        # Mở và bind socket ngay để báo lỗi Port bận tức thì cho giao diện
        if proto == "tcp":
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind(("0.0.0.0", port))
            srv.listen(5)
            srv.settimeout(0.7)
            self.server_sock = srv
            self.server_thread = threading.Thread(
                target=self._tcp_server_loop, args=(srv, port), daemon=True
            )
        else:
            srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind(("0.0.0.0", port))
            srv.settimeout(0.7)
            self.server_sock = srv
            self.server_thread = threading.Thread(
                target=self._udp_server_loop, args=(srv, port), daemon=True
            )

        self.server_thread.start()
        self._sync_state()

    def _tcp_server_loop(self, server: socket.socket, port: int) -> None:
        try:
            self.hub.add_log(
                "TEXT", f"TCP SERVER đang LISTEN tại port {port}. IP máy này: {local_ip_hint()}"
            )
            while not self.server_stop.is_set():
                try:
                    conn, addr = server.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break
                enable_tcp_nodelay(conn)
                self.hub.add_log("TEXT", f"TCP ACCEPT connection từ {addr[0]}:{addr[1]}")
                threading.Thread(
                    target=self._handle_tcp_conn, args=(conn, addr), daemon=True
                ).start()
        except OSError as exc:
            if not self.server_stop.is_set():
                self.hub.add_log("TEXT", f"LỖI TCP SERVER: {exc}")
        finally:
            safe_close(server)
            if self.server_sock is server:
                self.server_sock = None
                self._sync_state()

    def _handle_tcp_conn(self, conn: socket.socket, addr: tuple[str, int]) -> None:
        pending = b""
        try:
            with conn:
                while not self.server_stop.is_set():
                    data = conn.recv(BUFFER)
                    if not data:
                        break
                    pending += data
                    while b"\n" in pending:
                        line, pending = pending.split(b"\n", 1)
                        text = line.decode(ENCODING, errors="replace").rstrip("\r")
                        self.server_rx_count += 1
                        self.hub.add_log("TEXT", f"TCP nhận từ {addr[0]}:{addr[1]} → {text}")
                        self.hub.emit_event(
                            "b3_text",
                            "rx",
                            proto="TCP",
                            peer=f"{addr[0]}:{addr[1]}",
                            text=text,
                        )
                        conn.sendall((f"ACK_APP: đã nhận '{text}'\n").encode(ENCODING))
                        self._sync_state()
        except OSError as exc:
            if not self.server_stop.is_set():
                self.hub.add_log("TEXT", f"TCP connection kết thúc/lỗi: {exc}")
        finally:
            self.hub.add_log("TEXT", f"TCP connection với {addr[0]}:{addr[1]} đã đóng.")

    def _udp_server_loop(self, sock: socket.socket, port: int) -> None:
        try:
            self.hub.add_log(
                "TEXT",
                f"UDP SERVER đang chờ datagram tại port {port}. IP máy này: {local_ip_hint()}",
            )
            self.hub.add_log(
                "TEXT", "UDP không có bước accept()/TCP connection trước khi nhận dữ liệu."
            )
            while not self.server_stop.is_set():
                try:
                    data, addr = sock.recvfrom(BUFFER)
                except socket.timeout:
                    continue
                except ConnectionResetError:
                    # Trên Windows UDP, ICMP Port Unreachable từ gói cũ có thể báo WSAECONNRESET
                    continue
                except OSError:
                    break
                text = data.decode(ENCODING, errors="replace")
                self.server_rx_count += 1
                self.hub.add_log("TEXT", f"UDP datagram từ {addr[0]}:{addr[1]} → {text}")
                self.hub.emit_event(
                    "b3_text",
                    "rx",
                    proto="UDP",
                    peer=f"{addr[0]}:{addr[1]}",
                    text=text,
                )
                try:
                    sock.sendto((f"ACK_APP: đã nhận datagram '{text}'").encode(ENCODING), addr)
                except OSError:
                    pass
                self._sync_state()
        except OSError as exc:
            if not self.server_stop.is_set():
                self.hub.add_log("TEXT", f"LỖI UDP SERVER: {exc}")
        finally:
            safe_close(sock)
            if self.server_sock is sock:
                self.server_sock = None
                self._sync_state()

    def disconnect_client(self) -> None:
        sock = self.client_sock
        proto = self.client_proto
        self.client_sock = None
        self.client_proto = None
        self.client_peer = None
        self.client_local = "—"
        safe_close(sock)
        if proto:
            self.hub.add_log("TEXT", f"Đã đóng phía gửi {proto.upper()}.")
        self._sync_state()

    def connect_client(self, proto: str, host: str, port: int) -> None:
        proto = proto.lower().strip()
        host = (host or "").strip() or "127.0.0.1"
        if proto not in ("tcp", "udp"):
            raise ValueError("Giao thức phải là 'tcp' hoặc 'udp'.")
        if not (1 <= port <= 65535):
            raise ValueError("Port phải nằm trong khoảng 1–65535.")

        self.disconnect_client()
        self.client_tx_count = 0
        if proto == "tcp":
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(5.0)
            self.hub.add_log("TEXT", f"TCP CONNECT tới {host}:{port} ...")
            try:
                sock.connect((host, port))
            except OSError:
                safe_close(sock)
                raise
            enable_tcp_nodelay(sock)
            sock.settimeout(3.0)
            self.client_sock = sock
            self.client_proto = proto
            self.client_peer = (host, port)
            try:
                self.client_local = format_endpoint(sock.getsockname())
            except OSError:
                self.client_local = "—"
            self.hub.add_log(
                "TEXT",
                f"TCP CONNECT thành công (Local {self.client_local} → Remote {host}:{port}). "
                "Bây giờ có thể gửi nhiều message trên cùng connection.",
            )
        else:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.bind(("0.0.0.0", 0))
            sock.settimeout(2.0)
            self.client_sock = sock
            self.client_proto = proto
            self.client_peer = (host, port)
            try:
                self.client_local = format_endpoint(sock.getsockname())
            except OSError:
                self.client_local = "—"
            self.hub.add_log(
                "TEXT",
                f"UDP đã sẵn sàng gửi datagram tới {host}:{port} (Socket cục bộ {self.client_local}). "
                "Không tạo TCP connection.",
            )
        self._sync_state()

    def send_message(self, message: str) -> str:
        if not self.client_sock or not self.client_proto or not self.client_peer:
            raise RuntimeError("Chưa bấm 'Kết nối / Chuẩn bị gửi'.")
        if not message:
            raise ValueError("Tin nhắn không được để trống.")

        host, port = self.client_peer
        if self.client_proto == "tcp":
            self.client_sock.sendall((message + "\n").encode(ENCODING))
            self.client_tx_count += 1
            self.hub.add_log("TEXT", f"TCP gửi → {message}")
            data = b""
            while b"\n" not in data:
                chunk = self.client_sock.recv(BUFFER)
                if not chunk:
                    break
                data += chunk
            reply = data.decode(ENCODING, errors="replace").strip()
            self.hub.add_log("TEXT", f"TCP phản hồi ← {reply or '[đối phương đã đóng kết nối]'}")
            self._sync_state(last_reply=reply)
            return reply

        self.client_sock.sendto(message.encode(ENCODING), (host, port))
        self.client_tx_count += 1
        self.hub.add_log("TEXT", f"UDP sendto({host}:{port}) datagram → {message}")
        try:
            data, addr = self.client_sock.recvfrom(BUFFER)
            reply = data.decode(ENCODING, errors="replace")
            self.hub.add_log("TEXT", f"UDP phản hồi từ {addr[0]}:{addr[1]} ← {reply}")
            self._sync_state(last_reply=reply)
            return reply
        except (socket.timeout, ConnectionResetError):
            msg = (
                f"UDP: không nhận ACK ứng dụng từ {host}:{port} trong 2 giây "
                "(sai port, máy nhận chưa bật UDP ở port này, datagram mất hoặc bị firewall chặn)."
            )
            self.hub.add_log("TEXT", msg)
            self._sync_state(last_reply="Không nhận phản hồi trong 2 giây")
            return "Không nhận phản hồi trong 2 giây"


class VoiceLabModule:
    """Bài 2 (Buổi 3): Gọi thoại trực tiếp giữa 2 laptop bằng UDP (Loss/Seq/Jitter) & TCP."""

    def __init__(self, hub: UnifiedHub) -> None:
        self.hub = hub
        self.stop_event = threading.Event()
        self.stop_event.set()
        self.worker: threading.Thread | None = None
        self.sock: socket.socket | None = None
        self.server_sock: socket.socket | None = None
        self.input_stream = None
        self.output_stream = None

        self.status = "idle"
        self.proto: str | None = None
        self.role: str | None = None
        self.peer: tuple[str, int] | None = None
        self.last_error: str | None = None
        self.drop_rate = 0.0
        self.jitter_ms = 0.0

        self.counters: dict[str, int] = {
            "sent": 0,
            "recv": 0,
            "simdrop": 0,
            "missing": 0,
            "late": 0,
            "last_tx_seq": 0,
            "last_rx_seq": 0,
        }
        self.lock = threading.Lock()
        self.state_lock = threading.RLock()
        self._last_state_push = 0.0
        self._push_hub_state(force=True)

    def _reset_counters(self) -> None:
        with self.lock:
            self.counters = {
                "sent": 0,
                "recv": 0,
                "simdrop": 0,
                "missing": 0,
                "late": 0,
                "last_tx_seq": 0,
                "last_rx_seq": 0,
            }

    def get_counters(self) -> dict[str, int]:
        with self.lock:
            return dict(self.counters)

    def get_status_dict(self) -> dict[str, Any]:
        with self.state_lock:
            return {
                "status": self.status,
                "proto": self.proto,
                "role": self.role,
                "peer": list(self.peer) if self.peer else None,
                "peer_str": format_endpoint(self.peer),
                "drop_rate": self.drop_rate,
                "jitter_ms": self.jitter_ms,
                "last_error": self.last_error,
                "counters": self.get_counters(),
            }

    def _push_hub_state(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and (now - self._last_state_push) < 0.25:
            return
        self._last_state_push = now
        self.hub.replace_state("b3_voice", self.get_status_dict())

    def _inc(self, key: str, n: int = 1, set_seq: tuple[str, int] | None = None) -> None:
        with self.lock:
            self.counters[key] = self.counters.get(key, 0) + n
            if set_seq is not None:
                self.counters[set_seq[0]] = set_seq[1]
        self._push_hub_state(force=False)

    def update_live_simulation(self, drop_rate: float | None = None, jitter_ms: float | None = None) -> None:
        with self.state_lock:
            if drop_rate is not None:
                self.drop_rate = max(0.0, min(100.0, float(drop_rate)))
            if jitter_ms is not None:
                self.jitter_ms = max(0.0, min(300.0, float(jitter_ms)))
        self._push_hub_state(force=True)

    @staticmethod
    def _close_stream(stream) -> None:
        if stream is None:
            return
        try:
            stream.stop()
        except Exception:
            pass
        try:
            stream.close()
        except Exception:
            pass

    def _take_resources(self, event: threading.Event | None = None):
        with self.state_lock:
            if event is not None and self.stop_event is not event:
                return None, None, None, None
            sock, server = self.sock, self.server_sock
            inp, out = self.input_stream, self.output_stream
            self.sock = None
            self.server_sock = None
            self.input_stream = None
            self.output_stream = None
            return sock, server, inp, out

    def _close_resources(self, event: threading.Event | None = None) -> None:
        sock, server, inp, out = self._take_resources(event)
        safe_close(sock)
        if server is not sock:
            safe_close(server)
        self._close_stream(inp)
        if out is not inp:
            self._close_stream(out)

    def _register_socket(self, event: threading.Event, sock: socket.socket) -> None:
        with self.state_lock:
            if self.stop_event is not event or event.is_set():
                safe_close(sock)
                raise RuntimeError("Phiên gọi đã được dừng.")
            self.sock = sock

    def _register_server(self, event: threading.Event, sock: socket.socket) -> None:
        with self.state_lock:
            if self.stop_event is not event or event.is_set():
                safe_close(sock)
                raise RuntimeError("Phiên gọi đã được dừng.")
            self.server_sock = sock

    def _clear_server_ref(self, event: threading.Event, sock: socket.socket) -> None:
        with self.state_lock:
            if self.stop_event is event and self.server_sock is sock:
                self.server_sock = None

    def _register_streams(self, event: threading.Event, inp, out) -> None:
        with self.state_lock:
            if self.stop_event is not event or event.is_set():
                self._close_stream(inp)
                self._close_stream(out)
                raise RuntimeError("Phiên gọi đã được dừng.")
            self.input_stream = inp
            self.output_stream = out

    def _set_peer(self, event: threading.Event, peer: tuple[str, int] | None) -> None:
        with self.state_lock:
            if self.stop_event is event:
                self.peer = peer
        self._push_hub_state(force=True)

    def _set_status(self, event: threading.Event, status: str) -> None:
        with self.state_lock:
            if self.stop_event is event:
                self.status = status
        self._push_hub_state(force=True)

    def _record_error(self, event: threading.Event, message: Any) -> None:
        with self.state_lock:
            if self.stop_event is not event:
                return
            self.last_error = str(message)
            self.status = "error"
        self.hub.add_log("VOICE", f"LỖI: {message}")
        event.set()
        self._push_hub_state(force=True)

    def stop(self, wait: bool = True, log_stop: bool = True) -> bool:
        with self.state_lock:
            event = self.stop_event
            worker = self.worker
            was_active = self.status not in ("idle", "error")
            event.set()
            self.status = "idle"
            self.peer = None
            self.last_error = None

        self._close_resources(event)

        if (
            wait
            and worker is not None
            and worker is not threading.current_thread()
            and worker.is_alive()
        ):
            worker.join(timeout=3.0)

        alive = bool(
            worker is not None
            and worker is not threading.current_thread()
            and worker.is_alive()
        )
        with self.state_lock:
            if self.worker is worker and not alive:
                self.worker = None
        if log_stop and was_active:
            self.hub.add_log("VOICE", "Đã dừng cuộc gọi.")
        if alive:
            self.hub.add_log(
                "VOICE",
                "CẢNH BÁO: phiên gọi cũ chưa thoát hoàn toàn; chưa nên bắt đầu phiên mới.",
            )
        self._push_hub_state(force=True)
        return not alive

    def start(
        self,
        role: str,
        proto: str,
        host: str | None,
        port: int,
        drop_rate: float,
        jitter_ms: float,
        input_device: int | None,
        output_device: int | None,
    ) -> None:
        if not self.stop(wait=True, log_stop=False):
            raise RuntimeError(
                "Phiên gọi trước chưa dừng hoàn toàn. Hãy bấm Kết thúc, chờ 2–3 giây rồi thử lại."
            )

        validate_audio_settings(input_device, output_device, open_test=False)

        event = threading.Event()
        self._reset_counters()
        with self.state_lock:
            self.stop_event = event
            self.status = "starting"
            self.proto = proto
            self.role = role
            self.peer = None
            self.last_error = None
            self.drop_rate = max(0.0, min(100.0, float(drop_rate)))
            self.jitter_ms = max(0.0, min(300.0, float(jitter_ms)))
            worker = threading.Thread(
                target=self._run,
                args=(event, role, proto, host, port, input_device, output_device),
                daemon=True,
            )
            self.worker = worker
        self._push_hub_state(force=True)
        worker.start()

    def _open_audio(self, event: threading.Event, input_device: int | None, output_device: int | None):
        sd = load_sounddevice()
        inp = out = None
        try:
            inp = sd.RawInputStream(
                samplerate=SAMPLE_RATE,
                blocksize=BLOCK_FRAMES,
                channels=CHANNELS,
                dtype=DTYPE,
                device=input_device,
            )
            out = sd.RawOutputStream(
                samplerate=SAMPLE_RATE,
                blocksize=BLOCK_FRAMES,
                channels=CHANNELS,
                dtype=DTYPE,
                device=output_device,
            )
            inp.start()
            out.start()
            self._register_streams(event, inp, out)
            return inp, out
        except Exception:
            self._close_stream(inp)
            self._close_stream(out)
            raise

    def _run(
        self,
        event: threading.Event,
        role: str,
        proto: str,
        host: str | None,
        port: int,
        input_device: int | None,
        output_device: int | None,
    ) -> None:
        try:
            if proto == "tcp":
                self._run_tcp(event, role, host, port, input_device, output_device)
            else:
                self._run_udp(event, role, host, port, input_device, output_device)
        except Exception as exc:
            if not event.is_set():
                self._record_error(event, exc)
        finally:
            self._close_resources(event)
            with self.state_lock:
                if self.stop_event is event:
                    if self.status != "error":
                        self.status = "idle"
                    self.peer = None
                    if self.worker is threading.current_thread():
                        self.worker = None
            self._push_hub_state(force=True)

    def _run_tcp(
        self,
        event: threading.Event,
        role: str,
        host: str | None,
        port: int,
        input_device: int | None,
        output_device: int | None,
    ) -> None:
        if role == "host":
            server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            server.bind(("0.0.0.0", port))
            server.listen(1)
            server.settimeout(0.7)
            self._register_server(event, server)
            self.hub.add_log(
                "VOICE", f"TCP HOST đang LISTEN port {port}. IP máy A: {local_ip_hint()}"
            )
            conn = addr = None
            while not event.is_set():
                try:
                    conn, addr = server.accept()
                    break
                except socket.timeout:
                    continue
                except OSError:
                    if event.is_set():
                        return
                    raise
            if event.is_set() or conn is None:
                return
            self._register_socket(event, conn)
            self._set_peer(event, addr)
            self.hub.add_log(
                "VOICE", f"TCP ACCEPT từ {addr[0]}:{addr[1]}. Connection đã được thiết lập."
            )
            self._clear_server_ref(event, server)
            safe_close(server)
            sock = conn
        else:
            if not host:
                raise RuntimeError("Máy B cần nhập IP của Máy A.")
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self._register_socket(event, sock)
            sock.settimeout(8.0)
            self.hub.add_log("VOICE", f"TCP CONNECT tới {host}:{port} ...")
            sock.connect((host, port))
            sock.settimeout(0.7)
            self._set_peer(event, (host, port))
            self.hub.add_log("VOICE", "TCP CONNECT thành công.")

        enable_tcp_nodelay(sock)
        inp, out = self._open_audio(event, input_device, output_device)
        self._set_status(event, "calling")
        self.hub.add_log("VOICE", "Cuộc gọi TCP bắt đầu (20 ms/chunk = 640 byte). Dùng tai nghe để tránh hú/echo.")

        def sender() -> None:
            tx_seq = 0
            try:
                while not event.is_set():
                    data, _ = inp.read(BLOCK_FRAMES)
                    if event.is_set():
                        break
                    sock.sendall(data)
                    tx_seq += 1
                    self._inc("sent", 1, set_seq=("last_tx_seq", tx_seq))
            except Exception as exc:
                if not event.is_set():
                    self._record_error(event, f"Luồng gửi audio TCP: {exc}")

        def receiver() -> None:
            rx_seq = 0
            try:
                while not event.is_set():
                    data = recv_exact(sock, CHUNK_BYTES, event)
                    if data is None:
                        if not event.is_set():
                            self.hub.add_log("VOICE", "Phía bên kia đã đóng cuộc gọi TCP.")
                        break
                    out.write(data)
                    rx_seq += 1
                    self._inc("recv", 1, set_seq=("last_rx_seq", rx_seq))
            except Exception as exc:
                if not event.is_set():
                    self._record_error(event, f"Luồng nhận audio TCP: {exc}")
            finally:
                event.set()

        threading.Thread(target=sender, daemon=True, name="voice-tcp-send").start()
        threading.Thread(target=receiver, daemon=True, name="voice-tcp-recv").start()
        while not event.wait(0.2):
            pass

    def _udp_wait_host(self, event: threading.Event, sock: socket.socket):
        sock.settimeout(0.7)
        self.hub.add_log("VOICE", "UDP HOST chờ Máy B gửi HELLO ở mức ứng dụng...")
        while not event.is_set():
            try:
                data, addr = sock.recvfrom(2048)
            except socket.timeout:
                continue
            except ConnectionResetError:
                continue
            except OSError:
                if event.is_set():
                    return None
                raise
            if data == HELLO:
                sock.sendto(HELLO_ACK, addr)
                sock.settimeout(0.7)
                return addr
        return None

    def _udp_join(self, event: threading.Event, sock: socket.socket, host: str, port: int):
        server = (host, port)
        sock.settimeout(1.0)
        for attempt in range(1, 11):
            if event.is_set():
                return None
            sock.sendto(HELLO, server)
            self.hub.add_log("VOICE", f"UDP gửi HELLO lần {attempt} tới {host}:{port}")
            try:
                data, addr = sock.recvfrom(2048)
                if data == HELLO_ACK:
                    sock.settimeout(0.7)
                    return addr
            except (socket.timeout, ConnectionResetError):
                continue
            except OSError:
                if event.is_set():
                    return None
                raise
        raise TimeoutError(
            "Không nhận HELLO_ACK. Kiểm tra IP, port, firewall và hai máy có cùng mạng/hotspot."
        )

    def _run_udp(
        self,
        event: threading.Event,
        role: str,
        host: str | None,
        port: int,
        input_device: int | None,
        output_device: int | None,
    ) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._register_socket(event, sock)
        if role == "host":
            sock.bind(("0.0.0.0", port))
            self.hub.add_log("VOICE", f"UDP HOST dùng port {port}. IP máy A: {local_ip_hint()}")
            peer = self._udp_wait_host(event, sock)
            if peer is None:
                return
            self.hub.add_log(
                "VOICE",
                f"Đã nhận HELLO UDP từ {peer[0]}:{peer[1]}. Đây là handshake ở ỨNG DỤNG, không phải TCP handshake.",
            )
        else:
            if not host:
                raise RuntimeError("Máy B cần nhập IP của Máy A.")
            sock.bind(("0.0.0.0", 0))
            peer = self._udp_join(event, sock, host, port)
            if peer is None:
                return
            self.hub.add_log(
                "VOICE",
                f"Nhận HELLO_ACK từ {peer[0]}:{peer[1]}. UDP vẫn không tạo TCP connection.",
            )

        self._set_peer(event, peer)
        inp, out = self._open_audio(event, input_device, output_device)
        self._set_status(event, "calling")
        self.hub.add_log(
            "VOICE",
            "Cuộc gọi UDP bắt đầu. Mỗi block âm thanh 20 ms được đóng gói AUD0 + uint32 Sequence Number.",
        )
        if self.drop_rate > 0:
            self.hub.add_log(
                "VOICE",
                f"Đang MÔ PHỎNG bỏ {self.drop_rate:.0f}% UDP datagram ở bên nhận (không phải loss thật của Wi-Fi).",
            )
        if self.jitter_ms > 0:
            self.hub.add_log(
                "VOICE",
                f"Đang MÔ PHỎNG biến thiên độ trễ (Jitter) 0–{self.jitter_ms:.0f} ms ở bên nhận.",
            )
        silence = bytes(CHUNK_BYTES)
        play_q: queue.Queue[tuple[float, bytes] | None] = queue.Queue(maxsize=256)

        def playout_worker() -> None:
            while not event.is_set():
                try:
                    item = play_q.get(timeout=0.25)
                except queue.Empty:
                    continue
                if item is None:
                    break
                due_at, pcm = item
                rem = due_at - time.monotonic()
                if rem > 0.002:
                    time.sleep(min(rem, 0.35))
                if not event.is_set():
                    try:
                        out.write(pcm)
                    except Exception:
                        break

        def sender() -> None:
            seq = 0
            try:
                while not event.is_set():
                    data, _ = inp.read(BLOCK_FRAMES)
                    if event.is_set():
                        break
                    packet = UDP_MAGIC + struct.pack("!I", seq) + bytes(data)
                    sock.sendto(packet, peer)
                    self._inc("sent", 1, set_seq=("last_tx_seq", seq))
                    seq = (seq + 1) & 0xFFFFFFFF
            except Exception as exc:
                if not event.is_set():
                    self._record_error(event, f"Luồng gửi audio UDP: {exc}")

        def receiver() -> None:
            expected: int | None = None
            try:
                while not event.is_set():
                    try:
                        packet, addr = sock.recvfrom(CHUNK_BYTES + 64)
                    except (socket.timeout, ConnectionResetError):
                        continue
                    except OSError:
                        if event.is_set():
                            break
                        raise
                    if addr != peer or len(packet) < 8 or packet[:4] != UDP_MAGIC:
                        continue
                    seq = struct.unpack("!I", packet[4:8])[0]
                    audio = packet[8:]
                    if len(audio) != CHUNK_BYTES:
                        continue

                    drop_now = self.drop_rate
                    jitter_now = self.jitter_ms
                    if drop_now > 0 and random.random() < (drop_now / 100.0):
                        self._inc("simdrop", 1, set_seq=("last_rx_seq", seq))
                        try:
                            play_q.put_nowait((time.monotonic(), silence))
                        except queue.Full:
                            pass
                        if expected is None or seq >= expected:
                            expected = (seq + 1) & 0xFFFFFFFF
                        continue

                    if expected is not None:
                        if seq > expected:
                            self._inc("missing", seq - expected)
                        elif seq < expected:
                            self._inc("late", 1)
                            continue
                    expected = (seq + 1) & 0xFFFFFFFF

                    delay_sec = random.uniform(0.0, jitter_now / 1000.0) if jitter_now > 0 else 0.0
                    try:
                        play_q.put_nowait((time.monotonic() + delay_sec, audio))
                    except queue.Full:
                        pass
                    self._inc("recv", 1, set_seq=("last_rx_seq", seq))
            except Exception as exc:
                if not event.is_set():
                    self._record_error(event, f"Luồng nhận audio UDP: {exc}")
            finally:
                try:
                    play_q.put_nowait(None)
                except queue.Full:
                    pass

        threading.Thread(target=playout_worker, daemon=True, name="voice-udp-play").start()
        threading.Thread(target=sender, daemon=True, name="voice-udp-send").start()
        threading.Thread(target=receiver, daemon=True, name="voice-udp-recv").start()
        while not event.wait(0.2):
            pass
