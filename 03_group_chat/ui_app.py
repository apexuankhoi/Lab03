"""Giao diện Desktop Web UI cục bộ (không cần pip) cho Socket Lab."""

from __future__ import annotations

import base64
import collections
import hashlib
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

DESIGN_SYSTEM_CSS = """
:root {
  --bg: #09090b;
  --surface-1: #121215;
  --surface-2: #1c1c21;
  --surface-3: #27272a;
  --glass: rgba(18, 18, 21, 0.86);
  --border: rgba(255, 255, 255, 0.08);
  --border-strong: rgba(255, 255, 255, 0.14);
  --fg: #fafafa;
  --fg-soft: #e4e4e7;
  --muted: #a1a1aa;
  --dim: #71717a;
  --primary: #6366f1;
  --primary-soft: #818cf8;
  --primary-bg: rgba(99, 102, 241, 0.14);
  --emerald: #10b981;
  --emerald-bg: rgba(16, 185, 129, 0.14);
  --amber: #f59e0b;
  --amber-bg: rgba(245, 158, 11, 0.14);
  --violet: #8b5cf6;
  --violet-bg: rgba(139, 92, 246, 0.16);
  --danger: #f43f5e;
  --danger-bg: rgba(244, 63, 94, 0.12);
  --radius-lg: 16px;
  --radius-md: 12px;
  --radius-sm: 8px;
  --font-sans: "Segoe UI Variable", "Segoe UI", -apple-system, BlinkMacSystemFont, sans-serif;
  --font-mono: "Cascadia Mono", "Consolas", "SFMono-Regular", monospace;
}

* { box-sizing: border-box; margin: 0; padding: 0; }

html, body {
  height: 100%;
  background: var(--bg);
  color: var(--fg);
  font-family: var(--font-sans);
  font-size: 14px;
  line-height: 1.5;
  -webkit-font-smoothing: antialiased;
  overflow: hidden;
}

body {
  background-image:
    radial-gradient(ellipse 75% 45% at 50% -15%, rgba(99, 102, 241, 0.13), transparent 70%),
    radial-gradient(ellipse 50% 35% at 95% 105%, rgba(16, 185, 129, 0.06), transparent 65%);
}

::-webkit-scrollbar { width: 6px; height: 6px; }
::-webkit-scrollbar-track { background: transparent; }
::-webkit-scrollbar-thumb { background: rgba(255, 255, 255, 0.12); border-radius: 999px; }
::-webkit-scrollbar-thumb:hover { background: rgba(255, 255, 255, 0.24); }

.app-shell {
  display: flex;
  flex-direction: column;
  height: 100vh;
  width: 100%;
}

.topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  padding: 11px 18px;
  background: var(--glass);
  backdrop-filter: blur(14px);
  border-bottom: 1px solid var(--border);
  flex-shrink: 0;
  z-index: 20;
}

.brand { display: flex; align-items: center; gap: 11px; min-width: 0; }

.brand-icon {
  width: 36px; height: 36px; border-radius: 10px;
  display: grid; place-items: center; flex-shrink: 0;
  background: linear-gradient(135deg, #6366f1, #4f46e5);
  box-shadow: 0 4px 16px rgba(99, 102, 241, 0.32), inset 0 1px 0 rgba(255,255,255,0.2);
  color: #fff;
}
.brand-icon.emerald {
  background: linear-gradient(135deg, #10b981, #059669);
  box-shadow: 0 4px 16px rgba(16, 185, 129, 0.28), inset 0 1px 0 rgba(255,255,255,0.2);
}

.brand-text { min-width: 0; }
.brand-title { font-size: 14.5px; font-weight: 650; letter-spacing: -0.01em; color: var(--fg); }
.brand-sub {
  font-size: 11.5px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  font-family: var(--font-mono);
}

.topbar-right { display: flex; align-items: center; gap: 8px; flex-shrink: 0; flex-wrap: wrap; }

.pill {
  display: inline-flex; align-items: center; gap: 7px;
  padding: 5px 11px; border-radius: 999px;
  font-size: 12px; font-weight: 600;
  background: var(--surface-2); color: var(--muted);
  border: 1px solid var(--border);
  transition: all 150ms ease;
}
.pill.ok { background: var(--emerald-bg); color: #34d399; border-color: rgba(16, 185, 129, 0.3); }
.pill.warn { background: var(--amber-bg); color: #fbbf24; border-color: rgba(245, 158, 11, 0.3); }
.pill.err { background: var(--danger-bg); color: #fda4af; border-color: rgba(244, 63, 94, 0.35); }
.pill.info { background: var(--primary-bg); color: #a5b4fc; border-color: rgba(99, 102, 241, 0.35); }

.dot { width: 7px; height: 7px; border-radius: 50%; background: currentColor; flex-shrink: 0; }
.dot.pulse { animation: pulseDot 1.6s infinite; }
@keyframes pulseDot {
  0%, 100% { box-shadow: 0 0 0 0 currentColor; opacity: 1; }
  50% { box-shadow: 0 0 0 4px transparent; opacity: 0.7; }
}

.card {
  background: var(--surface-1);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
}

.field-group { display: flex; flex-direction: column; gap: 4px; }
.field-label {
  font-size: 11px; font-weight: 600; text-transform: uppercase;
  letter-spacing: 0.06em; color: var(--muted);
}

.input {
  width: 100%;
  background: var(--bg);
  color: var(--fg);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 8px 12px;
  font-size: 13px;
  font-family: var(--font-sans);
  outline: none;
  transition: border-color 150ms ease, box-shadow 150ms ease;
}
.input.mono { font-family: var(--font-mono); }
.input:focus {
  border-color: var(--primary-soft);
  box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.22);
}
.input:disabled { opacity: 0.55; cursor: not-allowed; }

.btn {
  display: inline-flex; align-items: center; justify-content: center; gap: 6px;
  border: 1px solid transparent;
  border-radius: var(--radius-sm);
  padding: 7px 14px;
  font-size: 12.5px; font-weight: 600;
  font-family: var(--font-sans);
  cursor: pointer;
  transition: all 150ms cubic-bezier(0.4, 0, 0.2, 1);
  white-space: nowrap;
}
.btn:disabled { opacity: 0.45; cursor: not-allowed; transform: none !important; }
.btn-primary {
  background: linear-gradient(180deg, #6366f1, #4f46e5);
  color: #fff;
  box-shadow: 0 2px 10px rgba(99, 102, 241, 0.28), inset 0 1px 0 rgba(255,255,255,0.18);
}
.btn-primary:hover:not(:disabled) { filter: brightness(1.08); transform: translateY(-1px); }
.btn-emerald {
  background: linear-gradient(180deg, #10b981, #059669);
  color: #fff;
  box-shadow: 0 2px 10px rgba(16, 185, 129, 0.25), inset 0 1px 0 rgba(255,255,255,0.18);
}
.btn-emerald:hover:not(:disabled) { filter: brightness(1.08); transform: translateY(-1px); }
.btn-violet {
  background: linear-gradient(180deg, #8b5cf6, #7c3aed);
  color: #fff;
  box-shadow: 0 2px 10px rgba(139, 92, 246, 0.28);
}
.btn-violet:hover:not(:disabled) { filter: brightness(1.08); }
.btn-amber {
  background: rgba(245, 158, 11, 0.16);
  color: #fbbf24;
  border-color: rgba(245, 158, 11, 0.35);
}
.btn-amber:hover:not(:disabled) { background: rgba(245, 158, 11, 0.26); }
.btn-danger {
  background: rgba(244, 63, 94, 0.14);
  color: #fda4af;
  border-color: rgba(244, 63, 94, 0.35);
}
.btn-danger:hover:not(:disabled) { background: rgba(244, 63, 94, 0.24); color: #fff; }
.btn-ghost {
  background: var(--surface-2);
  color: var(--fg-soft);
  border-color: var(--border);
}
.btn-ghost:hover:not(:disabled) { background: var(--surface-3); border-color: var(--border-strong); }

.error-card {
  display: flex; align-items: flex-start; gap: 12px;
  margin: 0 18px 8px; padding: 11px 14px;
  background: var(--danger-bg);
  border: 1px solid rgba(244, 63, 94, 0.35);
  border-left: 4px solid var(--danger);
  border-radius: var(--radius-md);
  animation: msgIn 180ms ease;
}
.error-card.hidden { display: none; }
.error-title { font-size: 13px; font-weight: 600; color: #fecdd3; }
.error-detail { font-size: 12px; color: #fda4af; font-family: var(--font-mono); margin-top: 3px; white-space: pre-wrap; }

.chat-scroll {
  flex: 1;
  overflow-y: auto;
  padding: 16px 20px;
  display: flex;
  flex-direction: column;
  gap: 2px;
  position: relative;
}

.msg-row {
  display: flex;
  gap: 10px;
  max-width: 78%;
  animation: msgIn 160ms ease;
  margin-top: 12px;
}
.msg-row.grouped { margin-top: 3px; }
.msg-row.me { align-self: flex-end; flex-direction: row-reverse; }
.msg-row.peer { align-self: flex-start; }

@keyframes msgIn {
  from { opacity: 0; transform: translateY(6px); }
  to { opacity: 1; transform: none; }
}

.avatar {
  width: 32px; height: 32px; border-radius: 50%;
  display: grid; place-items: center;
  font-size: 12px; font-weight: 700; color: #fff;
  flex-shrink: 0; margin-top: 18px;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.3);
}
.avatar.spacer { visibility: hidden; margin-top: 0; }

.msg-col { display: flex; flex-direction: column; min-width: 0; }
.msg-row.me .msg-col { align-items: flex-end; }

.msg-meta {
  display: flex; align-items: center; gap: 6px;
  font-size: 11px; color: var(--muted);
  margin-bottom: 4px; padding: 0 4px;
}
.msg-sender { font-weight: 600; color: var(--fg-soft); }
.dm-badge {
  font-size: 10px; font-weight: 600; padding: 1px 6px; border-radius: 999px;
  background: var(--violet-bg); color: #ddd6fe; border: 1px solid rgba(139, 92, 246, 0.35);
}

.bubble-wrap { position: relative; display: flex; align-items: center; gap: 6px; }
.msg-row.me .bubble-wrap { flex-direction: row-reverse; }

.bubble {
  padding: 10px 14px;
  border-radius: 18px;
  font-size: 13.5px;
  line-height: 1.5;
  word-break: break-word;
  white-space: pre-wrap;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.22);
}
.msg-row.peer .bubble {
  background: var(--surface-2);
  color: var(--fg-soft);
  border: 1px solid var(--border);
  border-top-left-radius: 6px;
}
.msg-row.me .bubble {
  background: linear-gradient(135deg, #6366f1, #4f46e5);
  color: #ffffff;
  border-top-right-radius: 6px;
}
.msg-row.me.emerald .bubble {
  background: linear-gradient(135deg, #10b981, #059669);
}
.msg-row.dm.me .bubble {
  background: linear-gradient(135deg, #8b5cf6, #6d28d9);
}
.msg-row.dm.peer .bubble {
  background: #23163b;
  border-color: rgba(139, 92, 246, 0.42);
}

.copy-btn {
  opacity: 0;
  border: 1px solid var(--border);
  background: var(--surface-2);
  color: var(--muted);
  border-radius: 6px;
  padding: 4px 6px;
  cursor: pointer;
  display: inline-flex;
  transition: opacity 140ms ease, color 140ms ease, background 140ms ease;
}
.bubble-wrap:hover .copy-btn { opacity: 1; }
.copy-btn:hover { color: var(--fg); background: var(--surface-3); }

.sys-pill {
  align-self: center;
  margin: 8px 0 3px;
  padding: 4px 12px;
  border-radius: 999px;
  font-size: 11.5px;
  color: var(--muted);
  background: var(--surface-1);
  border: 1px solid var(--border);
  animation: msgIn 160ms ease;
}

.composer-bar {
  padding: 10px 18px 14px;
  background: var(--glass);
  backdrop-filter: blur(14px);
  border-top: 1px solid var(--border);
  flex-shrink: 0;
}
.composer-box {
  display: flex;
  align-items: center;
  gap: 8px;
  background: var(--surface-1);
  border: 1px solid var(--border);
  border-radius: 14px;
  padding: 5px 5px 5px 14px;
  transition: border-color 150ms ease, box-shadow 150ms ease;
}
.composer-box:focus-within {
  border-color: var(--primary-soft);
  box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.18);
}
.composer-input {
  flex: 1;
  background: transparent;
  border: none;
  outline: none;
  color: var(--fg);
  font-size: 14px;
  font-family: var(--font-sans);
  padding: 6px 0;
}
.composer-input::placeholder { color: var(--dim); }
.composer-input:disabled { cursor: not-allowed; opacity: 0.5; }

.jump-pill {
  position: fixed;
  right: 28px;
  bottom: 84px;
  z-index: 30;
  display: none;
  align-items: center;
  gap: 6px;
  padding: 7px 14px;
  border-radius: 999px;
  background: var(--surface-3);
  color: var(--fg);
  border: 1px solid var(--border-strong);
  box-shadow: 0 8px 24px rgba(0,0,0,0.45);
  font-size: 12px; font-weight: 600;
  cursor: pointer;
}
.jump-pill.show { display: inline-flex; }

.toast {
  position: fixed;
  top: 72px;
  right: 20px;
  z-index: 60;
  padding: 8px 14px;
  border-radius: 10px;
  background: var(--surface-3);
  color: var(--fg);
  border: 1px solid var(--border-strong);
  box-shadow: 0 10px 30px rgba(0, 0, 0, 0.45);
  font-size: 12.5px;
  font-weight: 500;
  opacity: 0;
  transform: translateY(-6px);
  pointer-events: none;
  transition: all 180ms ease;
}
.toast.show { opacity: 1; transform: translateY(0); }

.ipv4-strip {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 8px 18px;
  background: rgba(18, 18, 21, 0.65);
  border-bottom: 1px solid var(--border);
  flex-shrink: 0;
}
.ipv4-label {
  font-size: 11px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.06em;
  color: var(--muted);
  margin-right: 4px;
}
.ipv4-chips { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; flex: 1; }
.ipv4-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 10px;
  border-radius: 999px;
  font-family: var(--font-mono);
  font-size: 12px;
  font-weight: 600;
  background: var(--surface-2);
  color: var(--fg-soft);
  border: 1px solid var(--border);
  cursor: pointer;
  transition: all 140ms ease;
}
.ipv4-chip:hover { background: var(--surface-3); border-color: var(--border-strong); color: #fff; }
.ipv4-chip.primary {
  background: var(--emerald-bg);
  color: #34d399;
  border-color: rgba(16, 185, 129, 0.35);
}
.ipv4-chip.primary:hover { background: rgba(16, 185, 129, 0.22); }
.ipv4-tag { font-family: var(--font-sans); font-size: 10.5px; font-weight: 600; opacity: 0.85; }
.ipv4-refresh {
  padding: 4px 9px;
  border-radius: 8px;
  font-size: 11.5px;
  font-weight: 600;
  background: var(--surface-2);
  color: var(--muted);
  border: 1px solid var(--border);
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  transition: all 140ms ease;
}
.ipv4-refresh:hover { background: var(--surface-3); color: var(--fg); }

/* Call Stage & Incoming Call Banner */
.call-ring-banner {
  display: none;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin: 8px 18px 4px;
  padding: 11px 16px;
  border-radius: var(--radius-md);
  background: linear-gradient(90deg, rgba(16, 185, 129, 0.16), rgba(99, 102, 241, 0.16));
  border: 1px solid rgba(16, 185, 129, 0.4);
  animation: msgIn 180ms ease;
  flex-shrink: 0;
}
.call-ring-banner.show { display: flex; }

.call-stage {
  display: none;
  flex-direction: column;
  gap: 10px;
  padding: 12px 16px;
  background: #000000;
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
  flex-shrink: 0;
}
.call-stage.show { display: flex; }
.call-stage-head {
  display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
}
.video-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 320px));
  justify-content: center;
  align-content: center;
  gap: 12px;
  max-height: 290px;
  overflow-y: auto;
  padding: 4px;
}
.call-stage.expanded .video-grid {
  grid-template-columns: repeat(auto-fit, minmax(260px, 420px));
  max-height: 460px;
}
.video-grid.has-spotlight {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  max-height: 480px;
}
.spotlight-main {
  width: 100%;
  display: flex;
  justify-content: center;
}
.spotlight-thumbs {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  overflow-x: auto;
  padding-bottom: 2px;
}
.video-tile {
  position: relative;
  width: 100%;
  aspect-ratio: 16 / 9;
  border-radius: 10px;
  background: #18191c;
  border: 1.5px solid rgba(255, 255, 255, 0.08);
  overflow: hidden;
  display: grid;
  place-items: center;
  cursor: pointer;
  transition: border-color 140ms ease, transform 140ms ease, box-shadow 140ms ease;
}
.video-tile:hover { border-color: rgba(255, 255, 255, 0.28); }
.video-tile.focused {
  width: min(100%, 760px);
  max-height: min(330px, 42vh);
  aspect-ratio: 16 / 9;
  background: #07080a;
  border-color: rgba(88, 101, 242, 0.55);
}
.call-stage.expanded .video-tile.focused {
  max-height: min(440px, 56vh);
  width: min(100%, 900px);
}
.spotlight-thumbs .video-tile {
  width: 176px;
  min-width: 176px;
  aspect-ratio: 16 / 9;
}
.video-tile.speaking {
  border-color: #23a55a;
  box-shadow: 0 0 0 2px rgba(35, 165, 90, 0.35);
}
.video-tile.live-card {
  border-color: rgba(242, 63, 66, 0.55);
  background: #07080a;
}
.video-tile img, .video-tile video, .video-tile canvas {
  width: 100%; height: 100%; object-fit: contain; display: block; background: #07080a;
}
.loss-badge {
  position: absolute; top: 8px; right: 8px; z-index: 4;
  display: none; align-items: center; gap: 5px;
  padding: 3px 8px; border-radius: 6px;
  background: rgba(220, 38, 38, 0.88); color: #fff;
  font-size: 10.5px; font-weight: 800; font-family: var(--font-mono);
  box-shadow: 0 2px 10px rgba(0, 0, 0, 0.5); pointer-events: none;
}
.loss-badge.show { display: inline-flex; }
.loss-badge.warn { background: rgba(217, 119, 6, 0.9); }
.drop-sim-bar {
  display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
  padding: 7px 14px; background: #232428; border-bottom: 1px solid rgba(255, 255, 255, 0.07);
  font-size: 12px; flex-shrink: 0;
}
.drop-slider-wrap { display: flex; align-items: center; gap: 8px; flex: 1; min-width: 260px; flex-wrap: wrap; }
.drop-range {
  flex: 1; min-width: 130px; max-width: 240px; accent-color: #f43f5e; cursor: pointer; height: 6px;
}
.drop-pct-pill {
  min-width: 52px; text-align: center; padding: 2px 8px; border-radius: 999px;
  font-family: var(--font-mono); font-weight: 800; font-size: 12px;
  background: rgba(35, 165, 90, 0.18); color: #4ade80; border: 1px solid rgba(35, 165, 90, 0.4);
}
.drop-preset-btn {
  padding: 2px 7px; border-radius: 5px; border: 1px solid rgba(255,255,255,0.1);
  background: #2b2d31; color: #dbdee1; font-size: 11px; font-weight: 600; cursor: pointer;
}
.drop-preset-btn:hover { background: #3f4147; color: #fff; }
.video-avatar-fallback {
  width: 58px; height: 58px; border-radius: 50%;
  display: grid; place-items: center;
  font-size: 20px; font-weight: 700; color: #fff;
  box-shadow: 0 4px 14px rgba(0,0,0,0.45);
}
.spotlight-thumbs .video-avatar-fallback { width: 42px; height: 42px; font-size: 15px; }
.video-label {
  position: absolute; left: 8px; bottom: 8px;
  display: inline-flex; align-items: center; gap: 6px;
  padding: 3px 9px; border-radius: 6px;
  background: rgba(0, 0, 0, 0.72); backdrop-filter: blur(8px);
  font-size: 11.5px; font-weight: 600; color: #f2f3f5;
}
.live-badge {
  position: absolute; top: 8px; left: 8px;
  display: inline-flex; align-items: center; gap: 5px;
  padding: 2px 7px; border-radius: 4px;
  background: #da373c; color: #fff;
  font-size: 10px; font-weight: 800; letter-spacing: 0.05em; text-transform: uppercase;
  box-shadow: 0 2px 8px rgba(218, 55, 60, 0.45);
}
.live-badge-dot { width: 6px; height: 6px; border-radius: 50%; background: #fff; animation: pulseDot 1.4s infinite; }
.tile-zoom-hint {
  position: absolute; top: 8px; right: 8px;
  padding: 2px 7px; border-radius: 5px;
  background: rgba(0,0,0,0.68); color: #dbdee1;
  font-size: 10.5px; font-weight: 600; opacity: 0; transition: opacity 120ms ease;
}
.video-tile:hover .tile-zoom-hint { opacity: 1; }
.call-controls {
  display: flex; align-items: center; justify-content: center; flex-wrap: wrap; gap: 10px;
}
.dc-ctrl-pill {
  display: inline-flex; align-items: center; gap: 7px;
  padding: 8px 14px; border-radius: 999px; border: none;
  background: #2b2d31; color: #f2f3f5;
  font-size: 12.5px; font-weight: 600; cursor: pointer;
  transition: background 140ms ease, transform 120ms ease;
}
.dc-ctrl-pill:hover:not(:disabled) { background: #3f4147; }
.dc-ctrl-pill.on { background: #f2f3f5; color: #1e1f22; }
.dc-ctrl-pill.live-on { background: #da373c; color: #fff; }
.dc-ctrl-pill.muted-red { background: rgba(218, 55, 60, 0.22); color: #fda4af; border: 1px solid rgba(218, 55, 60, 0.45); }
.dc-ctrl-pill.hangup { background: #da373c; color: #fff; }
.dc-ctrl-pill.hangup:hover { background: #b82b30; }
.mic-meter {
  width: 72px; height: 6px; border-radius: 999px; background: #1e1f22; overflow: hidden;
}
.mic-meter-fill {
  height: 100%; width: 0%; background: #23a55a; transition: width 90ms linear;
}

/* Discord Authentic 3-Column / DM App Shell */
.dc-app {
  display: grid;
  grid-template-columns: 260px 1fr;
  height: 100vh;
  width: 100%;
  background: #313338;
  overflow: hidden;
}
.dc-app.with-members { grid-template-columns: 260px 1fr 236px; }
.dc-app.no-members { grid-template-columns: 260px 1fr; }

.dc-rail {
  background: #2b2d31;
  border-right: 1px solid rgba(255, 255, 255, 0.06);
  display: flex; flex-direction: column; min-height: 0;
}
.dc-guild-head {
  height: 48px; padding: 0 14px;
  display: flex; align-items: center; justify-content: space-between; gap: 8px;
  border-bottom: 1px solid rgba(0, 0, 0, 0.28);
  box-shadow: 0 1px 0 rgba(4, 4, 5, 0.2);
  flex-shrink: 0;
}
.dc-guild-name { font-size: 14.5px; font-weight: 700; color: #f2f3f5; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.dc-guild-badge {
  font-size: 10px; font-weight: 700; padding: 2px 6px; border-radius: 4px;
  background: #5865f2; color: #fff; flex-shrink: 0;
}
.dc-ip-box {
  padding: 8px 10px;
  background: #232428;
  border-bottom: 1px solid rgba(255, 255, 255, 0.05);
  display: flex; flex-direction: column; gap: 5px;
  flex-shrink: 0;
}
.dc-ip-title {
  display: flex; align-items: center; justify-content: space-between;
  font-size: 10.5px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.05em; color: #949ba4;
}
.dc-ip-list { display: flex; flex-wrap: wrap; gap: 5px; }
.dc-ip-chip {
  font-family: var(--font-mono); font-size: 11px; font-weight: 600;
  padding: 3px 8px; border-radius: 5px;
  background: #1e1f22; color: #dbdee1; border: 1px solid rgba(255,255,255,0.08);
  cursor: pointer; transition: all 120ms ease;
}
.dc-ip-chip:hover { background: #35373c; color: #fff; }
.dc-ip-chip.primary { background: rgba(35, 165, 90, 0.16); color: #4ade80; border-color: rgba(35, 165, 90, 0.35); }

.dc-rail-scroll {
  flex: 1; overflow-y: auto; padding: 10px 8px; display: flex; flex-direction: column; gap: 2px;
}
.dc-cat {
  font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.04em;
  color: #949ba4; padding: 10px 8px 4px;
  display: flex; align-items: center; justify-content: space-between;
}
.dc-ch-btn {
  width: 100%; display: flex; align-items: center; justify-content: space-between; gap: 8px;
  padding: 7px 9px; border-radius: 6px; border: none;
  background: transparent; color: #949ba4;
  font-size: 13.5px; font-weight: 500; font-family: var(--font-sans);
  cursor: pointer; text-align: left; transition: background 110ms ease, color 110ms ease;
}
.dc-ch-btn:hover { background: #35373c; color: #dbdee1; }
.dc-ch-btn.active { background: #404249; color: #ffffff; font-weight: 600; }
.dc-ch-left { display: flex; align-items: center; gap: 8px; min-width: 0; }
.dc-ch-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.dc-hash { color: #80848e; font-size: 16px; font-weight: 700; line-height: 1; }

.dc-voice-tree { padding: 2px 0 6px 16px; display: flex; flex-direction: column; gap: 2px; }
.dc-voice-member {
  display: flex; align-items: center; justify-content: space-between; gap: 6px;
  padding: 4px 8px; border-radius: 5px;
  font-size: 12.5px; color: #dbdee1;
  transition: background 110ms ease;
}
.dc-voice-member:hover { background: #35373c; }
.dc-vm-left { display: flex; align-items: center; gap: 7px; min-width: 0; }
.dc-vm-av {
  width: 22px; height: 22px; border-radius: 50%;
  display: grid; place-items: center; font-size: 10px; font-weight: 700; color: #fff; flex-shrink: 0;
}
.dc-vm-icons { display: flex; align-items: center; gap: 4px; flex-shrink: 0; }
.dc-pill-live {
  padding: 1px 6px; border-radius: 999px; border: none;
  background: #da373c; color: #fff;
  font-size: 9.5px; font-weight: 800; letter-spacing: 0.04em;
  cursor: pointer;
}
.dc-pill-live:hover { background: #f23f42; }
.dc-pill-watch {
  padding: 1px 6px; border-radius: 4px; border: 1px solid rgba(255,255,255,0.2);
  background: #5865f2; color: #fff; font-size: 9.5px; font-weight: 700; cursor: pointer;
}
.dc-pill-watch:hover { background: #4752c4; }

.dc-conn-card {
  margin: 8px; padding: 10px; border-radius: 8px;
  background: #232428; border: 1px solid rgba(255,255,255,0.06);
  display: flex; flex-direction: column; gap: 7px;
}

.dc-dock-wrap {
  background: #232428;
  border-top: 1px solid rgba(0, 0, 0, 0.25);
  flex-shrink: 0;
}
.dc-voice-bar {
  display: none; flex-direction: column; gap: 6px;
  padding: 8px 10px; border-bottom: 1px solid rgba(255,255,255,0.06);
}
.dc-voice-bar.show { display: flex; }
.dc-vb-top { display: flex; align-items: center; justify-content: space-between; gap: 6px; }
.dc-vb-status { font-size: 12px; font-weight: 700; color: #23a55a; display: flex; align-items: center; gap: 5px; }
.dc-vb-sub { font-size: 11px; color: #949ba4; font-family: var(--font-mono); }
.dc-vb-actions { display: grid; grid-template-columns: repeat(3, 1fr); gap: 5px; }
.dc-vb-btn {
  padding: 5px 6px; border-radius: 5px; border: none;
  background: #35373c; color: #dbdee1; font-size: 11.5px; font-weight: 600;
  cursor: pointer; display: inline-flex; align-items: center; justify-content: center; gap: 4px;
}
.dc-vb-btn:hover { background: #43464d; color: #fff; }
.dc-vb-btn.active { background: #f2f3f5; color: #1e1f22; }
.dc-vb-btn.live-active { background: #da373c; color: #fff; }

.dc-user-dock {
  display: flex; align-items: center; justify-content: space-between; gap: 6px;
  padding: 8px 10px; height: 54px;
}
.dc-me { display: flex; align-items: center; gap: 8px; min-width: 0; flex: 1; }
.dc-me-av {
  width: 32px; height: 32px; border-radius: 50%; position: relative;
  display: grid; place-items: center; font-size: 12px; font-weight: 700; color: #fff; flex-shrink: 0;
}
.dc-me-dot {
  position: absolute; right: -1px; bottom: -1px;
  width: 11px; height: 11px; border-radius: 50%;
  background: #23a55a; border: 2px solid #232428;
}
.dc-me-dot.off { background: #80848e; }
.dc-me-meta { min-width: 0; }
.dc-me-name { font-size: 13px; font-weight: 600; color: #f2f3f5; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.dc-me-sub { font-size: 11px; color: #949ba4; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.dc-dock-btns { display: flex; align-items: center; gap: 2px; flex-shrink: 0; }
.dc-icon-btn {
  width: 32px; height: 32px; border-radius: 6px; border: none;
  background: transparent; color: #b5bac1;
  display: grid; place-items: center; cursor: pointer; transition: background 110ms ease, color 110ms ease;
}
.dc-icon-btn:hover { background: #35373c; color: #f2f3f5; }
.dc-icon-btn.danger { color: #f23f42; background: rgba(242, 63, 66, 0.14); }
.dc-icon-btn.active { color: #fff; background: #5865f2; }

.dc-main {
  background: #313338;
  display: flex; flex-direction: column; min-width: 0; min-height: 0; position: relative;
}
.dc-topbar {
  height: 48px; padding: 0 16px;
  display: flex; align-items: center; justify-content: space-between; gap: 12px;
  border-bottom: 1px solid rgba(0, 0, 0, 0.24);
  box-shadow: 0 1px 0 rgba(4, 4, 5, 0.16);
  background: #313338; flex-shrink: 0;
}
.dc-tb-left { display: flex; align-items: center; gap: 8px; min-width: 0; }
.dc-tb-title { font-size: 15px; font-weight: 700; color: #f2f3f5; white-space: nowrap; }
.dc-tb-topic { font-size: 12.5px; color: #949ba4; border-left: 1px solid rgba(255,255,255,0.12); padding-left: 10px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.dc-tb-actions { display: flex; align-items: center; gap: 6px; flex-shrink: 0; }

.dc-members-rail {
  background: #2b2d31;
  border-left: 1px solid rgba(255, 255, 255, 0.05);
  display: flex; flex-direction: column; min-height: 0;
}
.dc-members-rail.collapsed { display: none; }
.dc-members-list { flex: 1; overflow-y: auto; padding: 12px 8px; display: flex; flex-direction: column; gap: 2px; }
.dc-member-card {
  display: flex; align-items: center; justify-content: space-between; gap: 8px;
  padding: 6px 8px; border-radius: 6px; cursor: pointer; transition: background 110ms ease;
}
.dc-member-card:hover { background: #35373c; }
.dc-member-card.active { background: #404249; }

.dc-chat-scroll {
  flex: 1; overflow-y: auto; padding: 14px 18px; display: flex; flex-direction: column; gap: 2px;
}
.dc-msg {
  display: flex; gap: 14px; padding: 5px 10px; border-radius: 6px; margin-top: 10px;
}
.dc-msg:hover { background: rgba(4, 4, 5, 0.18); }
.dc-msg.grouped { margin-top: 0; padding-top: 2px; padding-bottom: 2px; }
.dc-msg.dm-row {
  background: rgba(88, 101, 242, 0.08);
  border-left: 2px solid #5865f2;
}
.dc-msg-av {
  width: 38px; height: 38px; border-radius: 50%;
  display: grid; place-items: center; font-size: 14px; font-weight: 700; color: #fff; flex-shrink: 0;
}
.dc-msg-av.spacer { width: 38px; height: 1px; visibility: hidden; }
.dc-msg-body { flex: 1; min-width: 0; }
.dc-msg-head { display: flex; align-items: baseline; gap: 8px; margin-bottom: 2px; }
.dc-msg-author { font-size: 14.5px; font-weight: 600; color: #f2f3f5; }
.dc-msg-author.self { color: #4ade80; }
.dc-msg-author.dm { color: #c4b5fd; }
.dc-msg-time { font-size: 11px; color: #949ba4; }
.dc-msg-text { font-size: 14px; line-height: 1.45; color: #dbdee1; word-break: break-word; white-space: pre-wrap; }

.dc-composer-wrap { padding: 0 16px 16px; flex-shrink: 0; }
.dc-composer {
  display: flex; align-items: center; gap: 8px;
  background: #383a40; border-radius: 8px; padding: 4px 10px;
}
.dc-composer:focus-within { box-shadow: 0 0 0 1.5px rgba(88, 101, 242, 0.55); }
.dc-composer-plus {
  width: 30px; height: 30px; border-radius: 50%; border: none;
  background: transparent; color: #b5bac1; font-size: 18px; font-weight: 700;
  display: grid; place-items: center; cursor: pointer; flex-shrink: 0;
}
.dc-composer-plus:hover { color: #f2f3f5; background: #4e5058; }

.dc-live-banner {
  display: none; align-items: center; justify-content: space-between; gap: 10px;
  margin: 8px 16px 0; padding: 8px 12px; border-radius: 8px;
  background: rgba(218, 55, 60, 0.14); border: 1px solid rgba(218, 55, 60, 0.35);
  flex-shrink: 0;
}
.dc-live-banner.show { display: flex; }

/* Minigame Drawer */
.game-drawer {
  display: none;
  flex-direction: column;
  gap: 12px;
  margin: 8px 18px 4px;
  padding: 14px 16px;
  background: var(--surface-1);
  border: 1px solid rgba(139, 92, 246, 0.38);
  border-radius: var(--radius-lg);
  max-height: 410px;
  overflow-y: auto;
  flex-shrink: 0;
  animation: msgIn 180ms ease;
}
.game-drawer.show { display: flex; }
.game-tabs { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.tab-group { display: flex; gap: 6px; flex-wrap: wrap; }
.tab-btn {
  padding: 5px 11px; border-radius: 999px; font-size: 12px; font-weight: 600;
  background: var(--surface-2); color: var(--muted); border: 1px solid var(--border); cursor: pointer;
}
.tab-btn.active { background: var(--violet-bg); color: #ddd6fe; border-color: rgba(139, 92, 246, 0.45); }

.caro-board {
  display: grid;
  grid-template-columns: repeat(8, 34px);
  gap: 3px;
  justify-content: center;
  margin: 4px auto;
}
.caro-cell {
  width: 34px; height: 34px; border-radius: 7px;
  background: var(--surface-2); border: 1px solid var(--border);
  display: grid; place-items: center;
  font-size: 16px; font-weight: 800; cursor: pointer;
  transition: background 120ms ease, transform 100ms ease;
}
.caro-cell:hover:not(.taken) { background: var(--surface-3); transform: scale(1.05); }
.caro-cell.x { color: #818cf8; }
.caro-cell.o { color: #34d399; }
.caro-cell.win { background: rgba(16, 185, 129, 0.25); border-color: var(--emerald); }

.rps-choices { display: flex; justify-content: center; gap: 12px; margin: 6px 0; }
.rps-btn {
  padding: 12px 18px; border-radius: 12px; font-size: 15px; font-weight: 700;
  background: var(--surface-2); color: var(--fg); border: 1px solid var(--border-strong); cursor: pointer;
  transition: all 140ms ease;
}
.rps-btn:hover:not(:disabled) { border-color: var(--primary-soft); transform: translateY(-2px); background: var(--surface-3); }
.rps-btn.picked { background: var(--primary-bg); border-color: var(--primary-soft); color: #c7d2fe; }
"""

COMMON_CLIENT_JS = """
function escHtml(str) {
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function showToast(msg) {
  const t = document.getElementById("toast");
  if (!t) return;
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(window._toastTimer);
  window._toastTimer = setTimeout(() => t.classList.remove("show"), 1800);
}

function copyText(text, toastMsg = "Đã sao chép!") {
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(() => showToast(toastMsg)).catch(() => {});
  }
}

function avatarColor(name) {
  const palette = ["#6366f1", "#0ea5e9", "#10b981", "#f59e0b", "#ec4899", "#8b5cf6", "#14b8a6"];
  let h = 0;
  for (let i = 0; i < name.length; i++) h += name.charCodeAt(i);
  return palette[h % palette.length];
}

async function postAction(payload) {
  const res = await fetch("/api/action", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return res.json();
}

function postMedia(payload) {
  return fetch("/api/media", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    keepalive: false,
  }).catch(() => {});
}

function renderIpv4Strip(containerId, ips, port) {
  const hostEl = document.getElementById(containerId);
  if (!hostEl) return;
  const list = Array.isArray(ips) ? ips : [];
  const chipsHtml = list.map((ip, idx) => {
    const isLoopback = ip === "127.0.0.1";
    const isPrimary = idx === 0 && !isLoopback;
    const tag = isPrimary ? "LAN/Wi-Fi" : (isLoopback ? "Localhost" : "Mạng khác");
    return `<button class="ipv4-chip${isPrimary ? " primary" : ""}" onclick="copyText('${escHtml(ip)}', 'Đã copy IPv4: ${escHtml(ip)}')" title="Bấm để sao chép ${escHtml(ip)} (Port ${port})">
      <span>${escHtml(ip)}</span>
      <span class="ipv4-tag">· ${tag}</span>
    </button>`;
  }).join("");
  hostEl.innerHTML = `
    <span class="ipv4-label">IPv4 máy chủ:</span>
    <div class="ipv4-chips">${chipsHtml || '<span style="font-size:12px;color:var(--dim);">Đang dò...</span>'}</div>
    <button class="ipv4-refresh" onclick="refreshServerIps()" title="Quét lại địa chỉ IPv4">
      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg>
      <span>Làm mới IP</span>
    </button>
  `;
}

async function refreshServerIps() {
  const res = await postAction({ action: "refresh_ips" });
  if (res && res.ok) showToast("Đã cập nhật danh sách IPv4");
}

window.addEventListener("beforeunload", () => {
  if (navigator.sendBeacon) {
    navigator.sendBeacon("/api/window-closed", "1");
  }
});
"""

AV_ENGINE_JS = """
class AVEngine {
  constructor(localNameGetter, onActiveChange, onLiveStateChange) {
    this.localNameGetter = localNameGetter;
    this.onActiveChange = onActiveChange;
    this.onLiveStateChange = onLiveStateChange;
    this.active = false;
    this.canHear = false;
    this.wantVideo = false;
    this.micMuted = false;
    this.deafened = false;
    this.camOff = true;
    this.livestreaming = false;
    this.localStream = null;
    this.screenStream = null;
    this.captureCtx = null;
    this.processor = null;
    this.playCtx = null;
    this.nextPlayTime = {};
    this.videoTimer = null;
    this.liveTimer = null;
    this.callTimer = null;
    this.startedAt = 0;
    this.hiddenVid = null;
    this.capCanvas = null;
    this.liveVid = null;
    this.liveCanvas = null;
    this.sliceCanvas = null;
    this.sliceCanvases = [];
    this.ringTimer = null;
    this.numSlices = 8;
    this.vidFid = 0;
    this.liveFid = 0;
    this.vidBusy = false;
    this.liveBusy = false;
    this._vidGen = 0;
    this._vidInFlight = Promise.resolve();
    this._liveGen = 0;
    this._liveInFlight = Promise.resolve();
    this._audPending = 0;
    this._audChain = Promise.resolve();
    this._pendingBlits = {};
    this._frameDecoders = {};
    this.dropRate = 0;
    this.serverDropRate = 0;
    this.showGlitch = true;
    this.peerBuffers = {};
    this.sliceTrackers = {};
    this._ws = null;
    this._wsReconnTimer = null;
    this._trackReaders = {};
    this._vp8Encoders = {};
    this._vp8Decoders = {};
    this._vp8Active = {};
    this._needKey = { 0: true, 1: true };
    this._lastSliceSent = { 0: 0, 1: 0 };
    this._lastKeyReqSent = {};
    this._jpgSending = { 0: false, 1: false };
    this._jpgCanvas = { 0: null, 1: null };
    this._fpsStat = {};
    this._txtEnc = new TextEncoder();
    this._txtDec = new TextDecoder();
    this._connectMediaWS();
    this.watchdogTimer = setInterval(() => this._checkStreamFreeze(), 500);
  }

  _connectMediaWS() {
    if (this._ws && (this._ws.readyState === 0 || this._ws.readyState === 1)) return;
    try {
      const proto = location.protocol === "https:" ? "wss:" : "ws:";
      const ws = new WebSocket(`${proto}//${location.host}/ws/media`);
      ws.binaryType = "arraybuffer";
      ws.onopen = () => {
        this._needKey[0] = true;
        this._needKey[1] = true;
      };
      ws.onmessage = (ev) => {
        if (ev.data instanceof ArrayBuffer) {
          this._handleWsBinary(ev.data);
        }
      };
      ws.onclose = () => {
        if (this._ws === ws) this._ws = null;
        clearTimeout(this._wsReconnTimer);
        this._wsReconnTimer = setTimeout(() => this._connectMediaWS(), 600);
      };
      ws.onerror = () => {
        try { ws.close(); } catch (e) {}
      };
      this._ws = ws;
    } catch (e) {}
  }

  _wsReady() {
    return !!(this._ws && this._ws.readyState === 1);
  }

  _shouldUseSliceMode() {
    return (this.dropRate > 0) || (this.serverDropRate > 0);
  }

  setServerDropRate(rate) {
    const prev = this.serverDropRate;
    this.serverDropRate = Math.max(0, Math.min(100, Number(rate) || 0));
    if (prev > 0 && this.serverDropRate === 0) {
      this._needKey[0] = true;
      this._needKey[1] = true;
    } else if (prev === 0 && this.serverDropRate > 0) {
      this._closeVp8Encoder(0);
      this._closeVp8Encoder(1);
    }
  }

  requestKeyframe(streamId = -1) {
    if (streamId === 0 || streamId === -1) this._needKey[0] = true;
    if (streamId === 1 || streamId === -1) {
      this._needKey[1] = true;
      // Nếu màn hình chia sẻ đang đứng yên (không có pixel đổi), ép đẩy 1 keyframe từ liveVid
      setTimeout(() => {
        if (this._needKey[1] && this.livestreaming && !this._shouldUseSliceMode() && this.liveVid && this.liveVid.readyState >= 2 && typeof VideoFrame !== "undefined") {
          let f = null;
          try {
            f = new VideoFrame(this.liveVid, { timestamp: Math.round(performance.now() * 1000) });
            this._onCapturedVideoFrame(1, f, this._liveGen, () => this._liveGen, () => this.livestreaming);
          } catch (e) {}
          finally { if (f) f.close(); }
        }
      }, 120);
    }
  }

  _sendWsControl(cmd, target = "") {
    if (!this._wsReady()) return false;
    const tBytes = target ? this._txtEnc.encode(target) : new Uint8Array(0);
    const pkt = new Uint8Array(2 + tBytes.length);
    pkt[0] = 0x04;
    pkt[1] = cmd;
    if (tBytes.length) pkt.set(tBytes, 2);
    try {
      this._ws.send(pkt);
      return true;
    } catch (e) {
      return false;
    }
  }

  _sendKeyReqThrottled(sender, streamId) {
    const key = `${streamId}:${sender}`;
    const now = Date.now();
    if (now - (this._lastKeyReqSent[key] || 0) < 550) return;
    this._lastKeyReqSent[key] = now;
    this._sendWsControl(streamId === 1 ? 3 : 2, sender);
  }

  _handleWsBinary(buf) {
    const u8 = new Uint8Array(buf);
    if (u8.length < 2) return;
    const view = new DataView(buf);
    const type = u8[0];

    if (type === 0x11) {
      // [0x11][1B sid][1B isKey][2B w][2B h][4B tsMs][1B senderLen][sender][vp8Bytes]
      if (u8.length < 13) return;
      const streamId = u8[1];
      const isKey = u8[2] === 1;
      const w = view.getUint16(3, false);
      const h = view.getUint16(5, false);
      const tsMs = view.getUint32(7, false);
      const slen = u8[11];
      if (12 + slen > u8.length) return;
      const sender = this._txtDec.decode(u8.subarray(12, 12 + slen));
      const payload = u8.subarray(12 + slen);
      this._decodeIncomingVp8(streamId, sender, isKey, w, h, tsMs, payload);
      return;
    }

    if (type === 0x12) {
      // [0x12][1B sid][2B w][2B h][1B senderLen][sender][jpegBytes]
      if (u8.length < 8) return;
      const streamId = u8[1];
      const slen = u8[6];
      if (7 + slen > u8.length) return;
      const sender = this._txtDec.decode(u8.subarray(7, 7 + slen));
      const payload = u8.subarray(7 + slen);
      this._decodeIncomingBinaryJpeg(streamId, sender, payload);
      return;
    }

    if (type === 0x13) {
      // [0x13][1B senderLen][sender][pcmInt16Bytes]
      if (u8.length < 3) return;
      const slen = u8[1];
      if (2 + slen >= u8.length) return;
      const sender = this._txtDec.decode(u8.subarray(2, 2 + slen));
      const pcmBuf = buf.slice(2 + slen);
      this._playIncomingPcmBuffer(sender, pcmBuf);
      return;
    }

    if (type === 0x14) {
      // [0x14][1B cmd: 0=vid_off, 1=live_stop, 2=key_req_cam, 3=key_req_live][1B slen][sender]
      if (u8.length < 3) return;
      const cmd = u8[1];
      const slen = u8[2];
      const sender = slen > 0 && 3 + slen <= u8.length ? this._txtDec.decode(u8.subarray(3, 3 + slen)) : "";
      if (cmd === 0) this.updateIncomingVideo(sender, "");
      else if (cmd === 1) this.updateIncomingLive(sender, "");
      else if (cmd === 2) this.requestKeyframe(0);
      else if (cmd === 3) this.requestKeyframe(1);
    }
  }

  _closeVp8Encoder(streamId) {
    const st = this._vp8Encoders[streamId];
    delete this._vp8Encoders[streamId];
    if (st && st.encoder) {
      try {
        if (st.encoder.state !== "closed") st.encoder.close();
      } catch (e) {}
    }
  }

  _closeVp8Decoder(bufKey) {
    const st = this._vp8Decoders[bufKey];
    delete this._vp8Decoders[bufKey];
    delete this._vp8Active[bufKey];
    if (st && st.decoder) {
      try {
        if (st.decoder.state !== "closed") st.decoder.close();
      } catch (e) {}
    }
  }

  _stopTrackPump(streamId) {
    const reader = this._trackReaders[streamId];
    delete this._trackReaders[streamId];
    if (reader) {
      try { reader.cancel().catch(() => {}); } catch (e) {}
    }
    this._closeVp8Encoder(streamId);
  }

  _ensureVp8Encoder(streamId, outW, outH) {
    const cur = this._vp8Encoders[streamId];
    if (cur && cur.w === outW && cur.h === outH && cur.encoder && cur.encoder.state === "configured") {
      return cur;
    }
    this._closeVp8Encoder(streamId);
    const encState = { encoder: null, w: outW, h: outH, count: 0, lastKeyAt: 0 };
    try {
      const encoder = new VideoEncoder({
        output: (chunk) => {
          if (!this._wsReady()) return;
          if (streamId === 0 && (!this.active || this.camOff)) return;
          if (streamId === 1 && !this.livestreaming) return;
          const pkt = new Uint8Array(11 + chunk.byteLength);
          const dv = new DataView(pkt.buffer);
          pkt[0] = 0x01;
          pkt[1] = streamId;
          pkt[2] = chunk.type === "key" ? 1 : 0;
          dv.setUint16(3, encState.w, false);
          dv.setUint16(5, encState.h, false);
          dv.setUint32(7, (Math.floor((chunk.timestamp || 0) / 1000)) >>> 0, false);
          chunk.copyTo(pkt.subarray(11));
          try { this._ws.send(pkt); } catch (e) {}
        },
        error: () => {
          this._closeVp8Encoder(streamId);
          this._needKey[streamId] = true;
        },
      });
      encoder.configure({
        codec: "vp8",
        width: outW,
        height: outH,
        bitrate: streamId === 1 ? 3_000_000 : 1_500_000,
        framerate: 60,
        latencyMode: "realtime",
        bitrateMode: "variable",
        hardwareAcceleration: "prefer-software",
      });
      encState.encoder = encoder;
      this._vp8Encoders[streamId] = encState;
      this._needKey[streamId] = true;
      return encState;
    } catch (e) {
      return null;
    }
  }

  _startTrackPump(streamId, track, genGetter, isActiveFn) {
    this._stopTrackPump(streamId);
    const gen = genGetter();
    if (typeof MediaStreamTrackProcessor !== "undefined" && track && track.readyState === "live") {
      try {
        const proc = new MediaStreamTrackProcessor({ track });
        const reader = proc.readable.getReader();
        this._trackReaders[streamId] = reader;
        (async () => {
          try {
            while (gen === genGetter() && isActiveFn()) {
              const { value: frame, done } = await reader.read();
              if (done || !frame) break;
              try {
                if (gen === genGetter() && isActiveFn()) {
                  this._onCapturedVideoFrame(streamId, frame, gen, genGetter, isActiveFn);
                }
              } finally {
                frame.close();
              }
            }
          } catch (e) {}
          finally {
            try { reader.cancel().catch(() => {}); } catch (e) {}
            if (this._trackReaders[streamId] === reader) delete this._trackReaders[streamId];
          }
        })();
        return;
      } catch (e) {}
    }

    const vid = streamId === 0 ? this.hiddenVid : this.liveVid;
    const tick = () => {
      if (gen !== genGetter() || !isActiveFn()) return;
      if (vid && vid.srcObject && vid.readyState >= 2) {
        if (typeof VideoFrame !== "undefined") {
          let frame = null;
          try {
            frame = new VideoFrame(vid, { timestamp: Math.round(performance.now() * 1000) });
            this._onCapturedVideoFrame(streamId, frame, gen, genGetter, isActiveFn);
          } catch (e) {}
          finally { if (frame) frame.close(); }
        }
      }
      if (vid && vid.requestVideoFrameCallback) {
        vid.requestVideoFrameCallback(tick);
      } else {
        setTimeout(tick, 16);
      }
    };
    if (vid && vid.requestVideoFrameCallback) vid.requestVideoFrameCallback(tick);
    else setTimeout(tick, 16);
  }

  _onCapturedVideoFrame(streamId, frame, gen, genGetter, isActiveFn) {
    const rawW = frame.displayWidth || frame.codedWidth || (streamId === 1 ? 1280 : 640);
    const rawH = frame.displayHeight || frame.codedHeight || (streamId === 1 ? 720 : 480);
    if (!rawW || !rawH) return;

    if (this._shouldUseSliceMode()) {
      this._closeVp8Encoder(streamId);
      const now = performance.now();
      const minGap = streamId === 1 ? 90 : 80;
      const busy = streamId === 1 ? this.liveBusy : this.vidBusy;
      if (busy || (now - (this._lastSliceSent[streamId] || 0)) < minGap) return;
      this._lastSliceSent[streamId] = now;

      const maxW = streamId === 1 ? 768 : 400;
      const outW = Math.min(maxW, rawW);
      const outH = Math.max(120, Math.round((outW * rawH) / rawW));
      const cvs = streamId === 1 ? this.liveCanvas : this.capCanvas;
      if (!cvs) return;
      if (cvs.width !== outW || cvs.height !== outH) {
        cvs.width = outW;
        cvs.height = outH;
      }
      cvs.getContext("2d", { alpha: false }).drawImage(frame, 0, 0, outW, outH);
      if (streamId === 0) {
        this.vidBusy = true;
        this.vidFid = (this.vidFid + 1) & 0x7fffffff;
        this._vidInFlight = this._sliceAndSend(cvs, "vid_batch", this.vidFid, () => gen === genGetter() && isActiveFn())
          .finally(() => { this.vidBusy = false; });
      } else {
        this.liveBusy = true;
        this.liveFid = (this.liveFid + 1) & 0x7fffffff;
        this._liveInFlight = this._sliceAndSend(cvs, "live_batch", this.liveFid, () => gen === genGetter() && isActiveFn())
          .finally(() => { this.liveBusy = false; });
      }
      return;
    }

    // Chế độ 60 FPS siêu mượt qua WebCodecs VP8 + Binary WebSocket
    if (typeof VideoEncoder !== "undefined" && this._wsReady()) {
      const maxW = streamId === 1 ? 1280 : 640;
      const outW = Math.max(16, (Math.min(maxW, rawW) & ~1));
      const outH = Math.max(16, (Math.round((outW * rawH) / rawW) & ~1));
      const encState = this._ensureVp8Encoder(streamId, outW, outH);
      if (encState && encState.encoder && encState.encoder.state === "configured") {
        if (encState.encoder.encodeQueueSize > 2 || this._ws.bufferedAmount > 262144) return;
        const now = performance.now();
        const isKey = !!this._needKey[streamId] || (encState.count % 120 === 0) || (now - encState.lastKeyAt > 2000);
        try {
          encState.encoder.encode(frame, { keyFrame: isKey });
          encState.count++;
          if (isKey) {
            this._needKey[streamId] = false;
            encState.lastKeyAt = now;
          }
          return;
        } catch (e) {
          this._closeVp8Encoder(streamId);
        }
      }
    }

    // Fallback: Single-frame Binary JPEG qua WebSocket (không cắt 8 dải)
    if (this._jpgSending[streamId] || !this._wsReady() || this._ws.bufferedAmount > 262144) return;
    let jcvs = this._jpgCanvas[streamId];
    if (!jcvs) {
      jcvs = document.createElement("canvas");
      this._jpgCanvas[streamId] = jcvs;
    }
    const maxW = streamId === 1 ? 960 : 480;
    const outW = Math.min(maxW, rawW);
    const outH = Math.max(120, Math.round((outW * rawH) / rawW));
    if (jcvs.width !== outW || jcvs.height !== outH) {
      jcvs.width = outW;
      jcvs.height = outH;
    }
    jcvs.getContext("2d", { alpha: false }).drawImage(frame, 0, 0, outW, outH);
    this._jpgSending[streamId] = true;
    jcvs.toBlob((blob) => {
      if (!blob || gen !== genGetter() || !isActiveFn() || !this._wsReady()) {
        this._jpgSending[streamId] = false;
        return;
      }
      blob.arrayBuffer().then((ab) => {
        if (gen === genGetter() && isActiveFn() && this._wsReady()) {
          const pkt = new Uint8Array(6 + ab.byteLength);
          const dv = new DataView(pkt.buffer);
          pkt[0] = 0x02;
          pkt[1] = streamId;
          dv.setUint16(2, outW, false);
          dv.setUint16(4, outH, false);
          pkt.set(new Uint8Array(ab), 6);
          try { this._ws.send(pkt); } catch (e) {}
        }
      }).finally(() => { this._jpgSending[streamId] = false; });
    }, "image/jpeg", 0.68);
  }

  _decodeIncomingVp8(streamId, sender, isKey, w, h, tsMs, payload) {
    if (typeof VideoDecoder === "undefined") return;
    const sliceKind = streamId === 1 ? "lives" : "vids";
    const bufKey = `${sliceKind}:${sender}`;
    const domCvsId = streamId === 1 ? ("live_cvs_" + sender) : ("vid_cvs_" + sender);
    const hideElId = streamId === 1 ? ("live_wait_" + sender) : ("av_" + sender);
    const imgId = streamId === 1 ? ("live_img_" + sender) : ("vid_" + sender);
    const badgeId = streamId === 1 ? ("loss_live_" + sender) : ("loss_vid_" + sender);

    if (this.sliceTrackers[bufKey]) this.sliceTrackers[bufKey].active = false;
    const badge = document.getElementById(badgeId);
    if (badge) badge.classList.remove("show");

    let st = this._vp8Decoders[bufKey];
    if (!st || !st.decoder || st.decoder.state === "closed") {
      const decState = { decoder: null, gotKey: false };
      try {
        const decoder = new VideoDecoder({
          output: (vframe) => {
            try {
              const vis = document.getElementById(domCvsId);
              if (vis) {
                const fw = vframe.displayWidth || vframe.codedWidth || w || 640;
                const fh = vframe.displayHeight || vframe.codedHeight || h || 480;
                if (vis.width !== fw || vis.height !== fh) {
                  vis.width = fw;
                  vis.height = fh;
                }
                vis.style.display = "block";
                vis.getContext("2d", { alpha: false }).drawImage(vframe, 0, 0, fw, fh);
              }
              const hEl = document.getElementById(hideElId);
              if (hEl) hEl.style.display = "none";
              const imgEl = document.getElementById(imgId);
              if (imgEl) imgEl.style.display = "none";
              this._vp8Active[bufKey] = true;
            } finally {
              vframe.close();
            }
          },
          error: () => {
            this._closeVp8Decoder(bufKey);
            this._sendKeyReqThrottled(sender, streamId);
          },
        });
        decoder.configure({ codec: "vp8", optimizeForLatency: true, hardwareAcceleration: "prefer-software" });
        decState.decoder = decoder;
        this._vp8Decoders[bufKey] = decState;
        st = decState;
      } catch (e) {
        return;
      }
    }

    if (!st.gotKey) {
      if (!isKey) {
        this._sendKeyReqThrottled(sender, streamId);
        return;
      }
      st.gotKey = true;
    }

    if (st.decoder.decodeQueueSize > 4) {
      if (!isKey) {
        st.gotKey = false;
        this._sendKeyReqThrottled(sender, streamId);
        return;
      }
    }

    try {
      st.decoder.decode(new EncodedVideoChunk({
        type: isKey ? "key" : "delta",
        timestamp: tsMs * 1000,
        data: payload,
      }));
    } catch (e) {
      this._closeVp8Decoder(bufKey);
      this._sendKeyReqThrottled(sender, streamId);
    }
  }

  _decodeIncomingBinaryJpeg(streamId, sender, payload) {
    const sliceKind = streamId === 1 ? "lives" : "vids";
    const bufKey = `${sliceKind}:${sender}`;
    const domCvsId = streamId === 1 ? ("live_cvs_" + sender) : ("vid_cvs_" + sender);
    const hideElId = streamId === 1 ? ("live_wait_" + sender) : ("av_" + sender);
    const imgId = streamId === 1 ? ("live_img_" + sender) : ("vid_" + sender);
    if (this.sliceTrackers[bufKey]) this.sliceTrackers[bufKey].active = false;
    const blob = new Blob([payload], { type: "image/jpeg" });
    if (typeof createImageBitmap !== "undefined") {
      createImageBitmap(blob).then((bmp) => {
        try {
          const vis = document.getElementById(domCvsId);
          if (vis) {
            if (vis.width !== bmp.width || vis.height !== bmp.height) {
              vis.width = bmp.width;
              vis.height = bmp.height;
            }
            vis.style.display = "block";
            vis.getContext("2d", { alpha: false }).drawImage(bmp, 0, 0);
          }
          const hEl = document.getElementById(hideElId);
          if (hEl) hEl.style.display = "none";
          const imgEl = document.getElementById(imgId);
          if (imgEl) imgEl.style.display = "none";
          this._vp8Active[bufKey] = true;
        } finally {
          bmp.close();
        }
      }).catch(() => {});
    }
  }

  hasActivePeerVideo(sliceKind, sender) {
    const k = `${sliceKind}:${sender}`;
    return !!(this.peerBuffers[k] || this._vp8Active[k]);
  }

  _attachOffscreenVideo(el) {
    el.muted = true;
    el.playsInline = true;
    el.autoplay = true;
    el.style.cssText = "position:fixed;left:-16px;top:-16px;width:2px;height:2px;opacity:0.01;pointer-events:none;z-index:-1;";
    if (document.body && !el.parentNode) {
      document.body.appendChild(el);
    }
  }

  _canvasToJpegB64(canvas, quality) {
    return new Promise((resolve) => {
      if (!canvas.toBlob) {
        try {
          resolve(canvas.toDataURL("image/jpeg", quality).split(",")[1] || "");
        } catch (e) {
          resolve("");
        }
        return;
      }
      canvas.toBlob((blob) => {
        if (!blob) { resolve(""); return; }
        const reader = new FileReader();
        reader.onloadend = () => {
          const res = typeof reader.result === "string" ? reader.result : "";
          const comma = res.indexOf(",");
          resolve(comma >= 0 ? res.slice(comma + 1) : "");
        };
        reader.onerror = () => resolve("");
        reader.readAsDataURL(blob);
      }, "image/jpeg", quality);
    });
  }

  playRingtone() {
    this.stopRingtone();
    const beep = () => {
      try {
        const ctx = new (window.AudioContext || window.webkitAudioContext)();
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = "sine";
        osc.frequency.value = 523.25;
        gain.gain.setValueAtTime(0.05, ctx.currentTime);
        gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.35);
        osc.connect(gain); gain.connect(ctx.destination);
        osc.start(); osc.stop(ctx.currentTime + 0.36);
        setTimeout(() => ctx.close().catch(() => {}), 500);
      } catch (e) {}
    };
    beep();
    this.ringTimer = setInterval(beep, 1800);
  }

  stopRingtone() {
    if (this.ringTimer) { clearInterval(this.ringTimer); this.ringTimer = null; }
  }

  async start(wantVideo) {
    const keepLive = this.livestreaming;
    const savedScreen = this.screenStream;
    this.screenStream = null;
    this.stop(true);
    this.screenStream = savedScreen;
    this.livestreaming = keepLive && !!savedScreen;

    this.active = true;
    this.canHear = true;
    this.wantVideo = !!wantVideo;
    this.micMuted = false;
    this.camOff = !wantVideo;
    this.startedAt = Date.now();

    if (navigator.mediaDevices && navigator.mediaDevices.getUserMedia) {
      try {
        this.localStream = await navigator.mediaDevices.getUserMedia({
          audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
          video: wantVideo ? { width: { ideal: 640 }, height: { ideal: 480 }, frameRate: { ideal: 60, min: 24 } } : false,
        });
      } catch (err) {
        if (wantVideo) {
          try {
            this.localStream = await navigator.mediaDevices.getUserMedia({ audio: true, video: false });
            this.camOff = true;
            showToast("Không có webcam — chuyển sang Voice");
          } catch (err2) {
            this.micMuted = true;
            this.camOff = true;
            showToast("Không truy cập được Mic/Cam — đang ở chế độ Nghe/Xem");
          }
        } else {
          this.micMuted = true;
          showToast("Không truy cập được Mic — đang ở chế độ Nghe");
        }
      }
    }

    if (this.localStream && this.localStream.getAudioTracks().length > 0) {
      this._setupAudioCapture(this.localStream);
    }
    this._setupVideoLoop();
    if (this.livestreaming) this._ensureLiveLoop();
    this.callTimer = setInterval(() => this._updateTimer(), 1000);
    this._updateTimer();
    if (this.onActiveChange) this.onActiveChange();
  }

  _setupAudioCapture(stream) {
    try {
      const AC = window.AudioContext || window.webkitAudioContext;
      this.captureCtx = new AC({ sampleRate: 16000 });
      const src = this.captureCtx.createMediaStreamSource(stream);
      this.processor = this.captureCtx.createScriptProcessor(2048, 1, 1);
      const silentGain = this.captureCtx.createGain();
      silentGain.gain.value = 0;
      this._audPending = 0;
      this._audChain = Promise.resolve();

      this.processor.onaudioprocess = (ev) => {
        if (!this.active) return;
        const input = ev.inputBuffer.getChannelData(0);
        let sum = 0;
        for (let i = 0; i < input.length; i++) sum += input[i] * input[i];
        const rms = Math.min(100, Math.round(Math.sqrt(sum / input.length) * 380));
        const mutedNow = this.micMuted || this.deafened;
        const meter = document.getElementById("micMeterFill");
        if (meter) meter.style.width = (mutedNow ? 0 : rms) + "%";
        if (mutedNow || this._audPending >= 3) return;

        const pcm = new Int16Array(input.length);
        for (let i = 0; i < input.length; i++) {
          const s = Math.max(-1, Math.min(1, input[i]));
          pcm[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
        }
        const bytes = new Uint8Array(pcm.buffer);
        if (this._wsReady() && !this._shouldUseSliceMode() && this._ws.bufferedAmount < 131072) {
          const pkt = new Uint8Array(1 + bytes.length);
          pkt[0] = 0x03;
          pkt.set(bytes, 1);
          try { this._ws.send(pkt); return; } catch (e) {}
        }
        if (this._audPending >= 3) return;
        let bin = "";
        for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
        const payload = { kind: "aud", data: btoa(bin) };
        this._audPending++;
        this._audChain = this._audChain
          .then(() => (this.active && !this.micMuted && !this.deafened) ? postMedia(payload) : null)
          .finally(() => { this._audPending = Math.max(0, this._audPending - 1); });
      };

      src.connect(this.processor);
      this.processor.connect(silentGain);
      silentGain.connect(this.captureCtx.destination);
    } catch (e) {}
  }

  async _sliceAndSend(srcCanvas, kindBatch, fid, isValidFn) {
    const w = srcCanvas.width;
    const h = srcCanvas.height;
    const n = this.numSlices;
    while (this.sliceCanvases.length < n) {
      this.sliceCanvases.push(document.createElement("canvas"));
    }
    const encodeJobs = [];
    for (let s = 0; s < n; s++) {
      const y0 = Math.round((s * h) / n);
      const y1 = Math.round(((s + 1) * h) / n);
      const sh = Math.max(1, y1 - y0);
      const sc = this.sliceCanvases[s];
      if (sc.width !== w || sc.height !== sh) {
        sc.width = w;
        sc.height = sh;
      }
      const sctx = sc.getContext("2d", { alpha: false });
      sctx.drawImage(srcCanvas, 0, y0, w, sh, 0, 0, w, sh);
      encodeJobs.push(this._canvasToJpegB64(sc, 0.58));
    }
    const slices = await Promise.all(encodeJobs);
    if (isValidFn && !isValidFn()) return;
    return postMedia({ kind: kindBatch, fid, w, h, slices });
  }

  _setupVideoLoop() {
    if (!this.hiddenVid) {
      this.hiddenVid = document.createElement("video");
    }
    this._attachOffscreenVideo(this.hiddenVid);
    if (!this.capCanvas) {
      this.capCanvas = document.createElement("canvas");
      this.capCanvas.width = 400;
      this.capCanvas.height = 296;
    }
    this.syncLocalPreviews();
    if (this.videoTimer) { clearInterval(this.videoTimer); this.videoTimer = null; }
    if (!this.camOff && this.localStream && this.localStream.getVideoTracks().length > 0) {
      const vt = this.localStream.getVideoTracks()[0];
      this._startTrackPump(0, vt, () => this._vidGen, () => this.active && !this.camOff);
    }
  }

  _ensureLiveLoop() {
    if (!this.liveVid) {
      this.liveVid = document.createElement("video");
    }
    this._attachOffscreenVideo(this.liveVid);
    if (!this.liveCanvas) {
      this.liveCanvas = document.createElement("canvas");
      this.liveCanvas.width = 768;
      this.liveCanvas.height = 432;
    }
    this.syncLocalPreviews();
    if (this.liveTimer) { clearInterval(this.liveTimer); this.liveTimer = null; }
    if (this.livestreaming && this.screenStream && this.screenStream.getVideoTracks().length > 0) {
      const st = this.screenStream.getVideoTracks()[0];
      this._startTrackPump(1, st, () => this._liveGen, () => this.livestreaming);
    }
  }

  setDropPreviewRate(rate) {
    const prev = this.dropRate;
    this.dropRate = rate;
    if (prev <= 0 && rate > 0) {
      this._closeVp8Encoder(0);
      this._closeVp8Encoder(1);
      if (this.capCanvas && !this.camOff) {
        if (this.hiddenVid && this.hiddenVid.readyState >= 2) {
          this.capCanvas.getContext("2d", { alpha: false }).drawImage(this.hiddenVid, 0, 0, this.capCanvas.width, this.capCanvas.height);
        }
        const b = this._ensureBuffer("self_vids:__SELF__", this.capCanvas.width, this.capCanvas.height);
        b.getContext("2d").drawImage(this.capCanvas, 0, 0);
      }
      if (this.liveCanvas && this.livestreaming) {
        if (this.liveVid && this.liveVid.readyState >= 2) {
          this.liveCanvas.getContext("2d", { alpha: false }).drawImage(this.liveVid, 0, 0, this.liveCanvas.width, this.liveCanvas.height);
        }
        const b = this._ensureBuffer("self_lives:__SELF__", this.liveCanvas.width, this.liveCanvas.height);
        b.getContext("2d").drawImage(this.liveCanvas, 0, 0);
      }
    } else if (prev > 0 && rate === 0) {
      this._needKey[0] = true;
      this._needKey[1] = true;
    }
    this.syncLocalPreviews();
  }

  syncLocalPreviews() {
    if (this.hiddenVid) {
      this._attachOffscreenVideo(this.hiddenVid);
      if (this.localStream && !this.camOff) {
        if (this.hiddenVid.srcObject !== this.localStream) {
          this.hiddenVid.srcObject = this.localStream;
        }
        if (this.hiddenVid.paused) this.hiddenVid.play().catch(() => {});
      } else {
        this.hiddenVid.srcObject = null;
      }
    }
    const selfVid = document.getElementById("localPreviewVid");
    const selfCvs = document.getElementById("selfDropPreviewCvs");
    const selfAv = document.getElementById("av_self") || document.getElementById("av_me");
    const showPostDrop = this.dropRate > 0;

    if (selfVid) {
      if (this.localStream && !this.camOff) {
        if (selfVid.srcObject !== this.localStream) {
          selfVid.srcObject = this.localStream;
        }
        selfVid.style.display = showPostDrop ? "none" : "block";
        selfVid.style.transform = "scaleX(-1)";
        if (selfCvs) {
          selfCvs.style.display = showPostDrop ? "block" : "none";
          selfCvs.style.transform = "scaleX(-1)";
          if (showPostDrop) this._blitToVisible("self_vids:__SELF__", "selfDropPreviewCvs");
        }
        if (selfAv) selfAv.style.display = "none";
        selfVid.play().catch(() => {});
      } else {
        selfVid.srcObject = null;
        selfVid.style.display = "none";
        if (selfCvs) selfCvs.style.display = "none";
        if (selfAv) selfAv.style.display = "grid";
      }
    }
    if (!showPostDrop) {
      const sb = document.getElementById("loss_self_cam");
      if (sb) sb.classList.remove("show");
    }

    if (this.liveVid) {
      this._attachOffscreenVideo(this.liveVid);
      if (this.screenStream && this.livestreaming) {
        if (this.liveVid.srcObject !== this.screenStream) {
          this.liveVid.srcObject = this.screenStream;
        }
        if (this.liveVid.paused) this.liveVid.play().catch(() => {});
      } else {
        this.liveVid.srcObject = null;
      }
    }
    const liveSelf = document.getElementById("localLivePreviewVid");
    const liveSelfCvs = document.getElementById("selfLiveDropCvs");
    if (liveSelf) {
      if (this.screenStream && this.livestreaming) {
        if (liveSelf.srcObject !== this.screenStream) {
          liveSelf.srcObject = this.screenStream;
        }
        liveSelf.style.display = showPostDrop ? "none" : "block";
        liveSelf.style.transform = "none";
        if (liveSelfCvs) {
          liveSelfCvs.style.display = showPostDrop ? "block" : "none";
          if (showPostDrop) this._blitToVisible("self_lives:__SELF__", "selfLiveDropCvs");
        }
        liveSelf.play().catch(() => {});
      } else {
        liveSelf.srcObject = null;
        liveSelf.style.display = "none";
        if (liveSelfCvs) liveSelfCvs.style.display = "none";
      }
    }
    if (!showPostDrop) {
      const lb = document.getElementById("loss_self_live");
      if (lb) lb.classList.remove("show");
    }
  }

  toggleMic() {
    this.micMuted = !this.micMuted;
    if (!this.micMuted && this.deafened) this.deafened = false;
    if (this.localStream) {
      this.localStream.getAudioTracks().forEach(t => { t.enabled = !this.micMuted; });
    }
    if (this.onActiveChange) this.onActiveChange();
  }

  toggleDeafen() {
    this.deafened = !this.deafened;
    if (this.onActiveChange) this.onActiveChange();
  }

  async toggleCam() {
    if (this.camOff) {
      if (!this.localStream || this.localStream.getVideoTracks().length === 0) {
        try {
          const vs = await navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 640 }, height: { ideal: 480 }, frameRate: { ideal: 60, min: 24 } } });
          if (!this.localStream) this.localStream = vs;
          else vs.getVideoTracks().forEach(t => this.localStream.addTrack(t));
        } catch (e) {
          showToast("Không bật được webcam (bạn vẫn có thể Go Live màn hình).");
          return;
        }
      }
      this.camOff = false;
      this._vidGen++;
      this._needKey[0] = true;
      this.localStream.getVideoTracks().forEach(t => { t.enabled = true; });
      this.syncLocalPreviews();
      this._setupVideoLoop();
    } else {
      this.camOff = true;
      this._vidGen++;
      this._stopTrackPump(0);
      if (this.localStream) this.localStream.getVideoTracks().forEach(t => { t.enabled = false; });
      this.syncLocalPreviews();
      const prev = this._vidInFlight;
      Promise.resolve(prev).finally(() => {
        if (this.camOff) {
          if (!this._sendWsControl(0)) postMedia({ kind: "vid_off" });
        }
      });
    }
    if (this.onActiveChange) this.onActiveChange();
  }

  async toggleLivestream() {
    if (!this.livestreaming) {
      if (!navigator.mediaDevices || !navigator.mediaDevices.getDisplayMedia) {
        showToast("Trình duyệt không hỗ trợ Go Live màn hình.");
        return false;
      }
      try {
        try {
          this.screenStream = await navigator.mediaDevices.getDisplayMedia({
            video: { width: { ideal: 1280 }, height: { ideal: 720 }, frameRate: { ideal: 60, min: 30 } },
            audio: true,
          });
        } catch (errAudio) {
          this.screenStream = await navigator.mediaDevices.getDisplayMedia({
            video: { width: { ideal: 1280 }, height: { ideal: 720 }, frameRate: { ideal: 60, min: 30 } },
            audio: false,
          });
        }
        this.livestreaming = true;
        this._liveGen++;
        this._needKey[1] = true;
        this.screenStream.getVideoTracks()[0].onended = () => {
          if (this.livestreaming) this.stopLivestream();
        };
        this._ensureLiveLoop();
        if (this.onLiveStateChange) this.onLiveStateChange(true);
        if (this.onActiveChange) this.onActiveChange();
        return true;
      } catch (e) {
        return false;
      }
    } else {
      this.stopLivestream();
      return false;
    }
  }

  stopLivestream() {
    const was = this.livestreaming;
    this.livestreaming = false;
    this._liveGen++;
    this._stopTrackPump(1);
    if (this.liveTimer) { clearInterval(this.liveTimer); this.liveTimer = null; }
    if (this.screenStream) {
      this.screenStream.getTracks().forEach(t => t.stop());
      this.screenStream = null;
    }
    this.syncLocalPreviews();
    if (was) {
      const prev = this._liveInFlight;
      Promise.resolve(prev).finally(() => {
        if (!this.livestreaming) {
          if (!this._sendWsControl(1)) postMedia({ kind: "live_stop" });
        }
      });
      if (this.onLiveStateChange) this.onLiveStateChange(false);
    }
    if (this.onActiveChange) this.onActiveChange();
  }

  toggleScreenShare() {
    return this.toggleLivestream();
  }

  _playIncomingPcmBuffer(sender, pcmArrayBuffer) {
    if ((!this.active && !this.canHear) || this.deafened) return;
    try {
      if (!this.playCtx) {
        const AC = window.AudioContext || window.webkitAudioContext;
        this.playCtx = new AC({ sampleRate: 16000 });
      }
      if (this.playCtx.state === "suspended") this.playCtx.resume().catch(() => {});
      const pcm = new Int16Array(pcmArrayBuffer);
      if (pcm.length === 0) return;
      const floats = new Float32Array(pcm.length);
      for (let i = 0; i < pcm.length; i++) floats[i] = pcm[i] / 32768.0;

      const buf = this.playCtx.createBuffer(1, floats.length, 16000);
      buf.copyToChannel(floats, 0);
      const src = this.playCtx.createBufferSource();
      src.buffer = buf;
      src.connect(this.playCtx.destination);

      const now = this.playCtx.currentTime;
      let t = this.nextPlayTime[sender] || (now + 0.04);
      if (t < now || t > now + 0.35) t = now + 0.04;
      src.start(t);
      this.nextPlayTime[sender] = t + buf.duration;

      const tile = document.getElementById("tile_" + sender);
      if (tile) {
        tile.classList.add("speaking");
        clearTimeout(tile._spkTimer);
        tile._spkTimer = setTimeout(() => tile.classList.remove("speaking"), 260);
      }
    } catch (e) {}
  }

  playIncomingAudio(sender, b64) {
    if ((!this.active && !this.canHear) || this.deafened) return;
    try {
      const bin = atob(b64);
      const bytes = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
      this._playIncomingPcmBuffer(sender, bytes.buffer);
    } catch (e) {}
  }

  _ensureBuffer(bufKey, w, h) {
    let c = this.peerBuffers[bufKey];
    if (!c) {
      c = document.createElement("canvas");
      c.width = w || 400;
      c.height = h || 296;
      this.peerBuffers[bufKey] = c;
    } else if (w && h && (c.width !== w || c.height !== h)) {
      const tmp = document.createElement("canvas");
      tmp.width = c.width; tmp.height = c.height;
      tmp.getContext("2d").drawImage(c, 0, 0);
      c.width = w; c.height = h;
      c.getContext("2d").drawImage(tmp, 0, 0, w, h);
    }
    return c;
  }

  _blitToVisible(bufKey, domCvsId, hideElId) {
    const buf = this.peerBuffers[bufKey];
    const vis = document.getElementById(domCvsId);
    if (!buf || !vis) return;
    if (vis.width !== buf.width || vis.height !== buf.height) {
      vis.width = buf.width;
      vis.height = buf.height;
    }
    vis.style.display = "block";
    vis.getContext("2d").drawImage(buf, 0, 0);
    if (hideElId) {
      const hEl = document.getElementById(hideElId);
      if (hEl) hEl.style.display = "none";
    }
  }

  snapshotVisibleCanvases() {
    for (const key of Object.keys(this._vp8Active || {})) {
      const isLive = key.startsWith("lives:");
      const sender = key.slice(isLive ? 6 : 5);
      const vis = document.getElementById(isLive ? ("live_cvs_" + sender) : ("vid_cvs_" + sender));
      if (vis && vis.width > 0 && vis.height > 0 && vis.style.display !== "none") {
        const buf = this._ensureBuffer(key, vis.width, vis.height);
        buf.getContext("2d", { alpha: false }).drawImage(vis, 0, 0);
      }
    }
  }

  restorePeerCanvases() {
    for (const key of Object.keys(this.peerBuffers)) {
      if (key.startsWith("vids:")) {
        const s = key.slice(5);
        this._blitToVisible(key, "vid_cvs_" + s, "av_" + s);
      } else if (key.startsWith("lives:")) {
        const s = key.slice(6);
        this._blitToVisible(key, "live_cvs_" + s, "live_wait_" + s);
      }
    }
  }

  _applyLossGlitchStrip(buf, sliceIdx, totalSlices) {
    if (!this.showGlitch || !buf) return;
    const w = buf.width;
    const h = buf.height;
    const y0 = Math.round((sliceIdx * h) / totalSlices);
    const sh = Math.max(1, Math.round(((sliceIdx + 1) * h) / totalSlices) - y0);
    const ctx = buf.getContext("2d");
    // Hiệu ứng lệch khối macroblock & nhiễu dải khi mất gói dữ liệu trên đường truyền
    const shift = ((sliceIdx % 2 === 0) ? 1 : -1) * (8 + Math.floor(Math.random() * 12));
    ctx.drawImage(buf, 0, y0, w, sh, shift, y0, w, sh);
    ctx.fillStyle = "rgba(244, 63, 94, 0.17)";
    ctx.fillRect(0, y0, w, sh);
    ctx.fillStyle = "rgba(0, 0, 0, 0.35)";
    ctx.fillRect(0, y0 + sh - 2, w, 2);
  }

  _setLossBadge(badgeId, missingCount, totalSlices, fullCut = false) {
    const b = document.getElementById(badgeId);
    if (!b) return;
    if (fullCut) {
      b.textContent = "⛔ GIÁN ĐOẠN 100% GÓI";
      b.className = "loss-badge show";
    } else if (missingCount > 0) {
      const pct = Math.round((missingCount / totalSlices) * 100);
      b.textContent = `⚡ Mất ${missingCount}/${totalSlices} gói (-${pct}%)`;
      b.className = "loss-badge show" + (pct < 40 ? " warn" : "");
    } else {
      b.classList.remove("show");
    }
  }

  _scheduleBlit(bufKey, domCvsId, hideElId) {
    if (document.hidden || !window.requestAnimationFrame) {
      this._blitToVisible(bufKey, domCvsId, hideElId);
      return;
    }
    if (this._pendingBlits[bufKey]) return;
    this._pendingBlits[bufKey] = true;
    window.requestAnimationFrame(() => {
      this._pendingBlits[bufKey] = false;
      this._blitToVisible(bufKey, domCvsId, hideElId);
    });
  }

  clearPeerStream(sliceKind, sender) {
    const bufKey = `${sliceKind}:${sender}`;
    delete this.peerBuffers[bufKey];
    delete this._pendingBlits[bufKey];
    this._closeVp8Decoder(bufKey);
    if (this.sliceTrackers[bufKey]) {
      this.sliceTrackers[bufKey].active = false;
      delete this.sliceTrackers[bufKey];
    }
    const badgeId = sliceKind === "vids" ? ("loss_vid_" + sender) : ("loss_live_" + sender);
    const badge = document.getElementById(badgeId);
    if (badge) badge.classList.remove("show");
  }

  clearAllPeerStreams() {
    for (const k of Object.keys(this._vp8Decoders)) {
      this._closeVp8Decoder(k);
    }
    this.peerBuffers = {};
    this.sliceTrackers = {};
    this._pendingBlits = {};
    this._frameDecoders = {};
    this._vp8Active = {};
  }

  _checkStreamFreeze() {
    const now = Date.now();
    for (const [key, tr] of Object.entries(this.sliceTrackers)) {
      if (!tr.active) continue;
      if (key.startsWith("self_") && this.dropRate <= 0) continue;
      if (now - tr.lastOkAt > 1250) {
        this._setLossBadge(tr.badgeId, tr.total, tr.total, true);
      }
    }
  }

  updateIncomingSlice(m) {
    const kind = m.kind; // "vids" | "lives" | "self_vids" | "self_lives"
    const isSelf = kind.startsWith("self_");
    if (isSelf && this.dropRate <= 0) return;

    const senderKey = isSelf ? "__SELF__" : m.sender;
    const bufKey = `${kind}:${senderKey}`;
    const domCvsId = kind === "vids" ? ("vid_cvs_" + m.sender)
      : (kind === "lives" ? ("live_cvs_" + m.sender)
      : (kind === "self_vids" ? "selfDropPreviewCvs" : "selfLiveDropCvs"));
    const hideElId = kind === "vids" ? ("av_" + m.sender)
      : (kind === "lives" ? ("live_wait_" + m.sender) : null);
    const badgeId = kind === "vids" ? ("loss_vid_" + m.sender)
      : (kind === "lives" ? ("loss_live_" + m.sender)
      : (kind === "self_vids" ? "loss_self_cam" : "loss_self_live"));

    const total = m.total_slices || 8;
    const idx = m.slice_idx || 0;
    const fid = m.fid || 0;
    const w = m.w || 400;
    const h = m.h || 296;
    const buf = this._ensureBuffer(bufKey, w, h);

    let tr = this.sliceTrackers[bufKey];
    if (!tr || (fid < tr.fid && (tr.fid - fid) > 4)) {
      tr = { fid, received: new Set(), dropped: new Set(), total, badgeId, lastOkAt: Date.now(), active: true };
      this.sliceTrackers[bufKey] = tr;
    }
    if (fid < tr.fid) {
      return;
    }
    tr.active = true;
    tr.badgeId = badgeId;
    tr.total = total;

    if (fid > tr.fid) {
      // Tổng kết các gói bị thiếu của frame trước (phát hiện từ lỗ hổng gói Client -> Server)
      let missedPrev = 0;
      for (let s = 0; s < tr.total; s++) {
        if (!tr.received.has(s)) {
          missedPrev++;
          if (!tr.dropped.has(s)) this._applyLossGlitchStrip(buf, s, tr.total);
        }
      }
      this._setLossBadge(badgeId, missedPrev, tr.total, false);
      if (missedPrev > 0) this._scheduleBlit(bufKey, domCvsId, hideElId);
      tr.fid = fid;
      tr.received.clear();
      tr.dropped.clear();
    }

    if (m.dropped) {
      tr.dropped.add(idx);
      this._applyLossGlitchStrip(buf, idx, total);
      this._setLossBadge(badgeId, tr.dropped.size, total, tr.dropped.size >= total);
      this._scheduleBlit(bufKey, domCvsId, hideElId);
      return;
    }

    if (!m.data) return;
    tr.received.add(idx);
    tr.lastOkAt = Date.now();
    if (tr.received.size === total) {
      this._setLossBadge(badgeId, 0, total, false);
    }

    const sliceFid = fid;
    const img = new Image();
    const paintSlice = () => {
      const curTr = this.sliceTrackers[bufKey];
      const curBuf = this.peerBuffers[bufKey];
      if (!curTr || !curTr.active || !curBuf || sliceFid < curTr.fid) return;
      const y0 = Math.round((idx * curBuf.height) / total);
      const sh = Math.max(1, Math.round(((idx + 1) * curBuf.height) / total) - y0);
      curBuf.getContext("2d").drawImage(img, 0, 0, img.width, img.height, 0, y0, curBuf.width, sh);
      this._scheduleBlit(bufKey, domCvsId, hideElId);
    };
    img.src = "data:image/jpeg;base64," + m.data;
    if (img.decode) {
      img.decode().then(paintSlice).catch(() => {});
    } else {
      img.onload = paintSlice;
    }
  }

  _decodeLegacyFrame(key, b64, imgId, cvsId, fallbackId) {
    let st = this._frameDecoders[key];
    if (!st) {
      st = { busy: false, next: null, token: 0 };
      this._frameDecoders[key] = st;
    }
    if (st.busy) {
      st.next = b64;
      return;
    }
    const pump = (frameB64) => {
      const myToken = ++st.token;
      st.busy = true;
      const url = "data:image/jpeg;base64," + frameB64;
      const pre = new Image();
      const finish = () => {
        if (this._frameDecoders[key] !== st || st.token !== myToken) return;
        const img = document.getElementById(imgId);
        const cvs = document.getElementById(cvsId);
        const fb = document.getElementById(fallbackId);
        if (img) {
          img.src = url;
          img.style.display = "block";
        }
        if (cvs) cvs.style.display = "none";
        if (fb) fb.style.display = "none";
        if (st.next) {
          const nxt = st.next;
          st.next = null;
          pump(nxt);
        } else {
          st.busy = false;
        }
      };
      pre.src = url;
      if (pre.decode) pre.decode().then(finish).catch(finish);
      else { pre.onload = finish; pre.onerror = finish; }
    };
    pump(b64);
  }

  updateIncomingVideo(sender, b64) {
    const img = document.getElementById("vid_" + sender);
    const cvs = document.getElementById("vid_cvs_" + sender);
    const av = document.getElementById("av_" + sender);
    if (b64) {
      this._decodeLegacyFrame("vid:" + sender, b64, "vid_" + sender, "vid_cvs_" + sender, "av_" + sender);
    } else {
      delete this._frameDecoders["vid:" + sender];
      this.clearPeerStream("vids", sender);
      if (img) { img.style.display = "none"; img.removeAttribute("src"); }
      if (cvs) cvs.style.display = "none";
      if (av) av.style.display = "grid";
    }
  }

  updateIncomingLive(sender, b64) {
    const img = document.getElementById("live_img_" + sender);
    const cvs = document.getElementById("live_cvs_" + sender);
    const wait = document.getElementById("live_wait_" + sender);
    if (b64) {
      this._decodeLegacyFrame("live:" + sender, b64, "live_img_" + sender, "live_cvs_" + sender, "live_wait_" + sender);
    } else {
      delete this._frameDecoders["live:" + sender];
      this.clearPeerStream("lives", sender);
      if (img) { img.style.display = "none"; img.removeAttribute("src"); }
      if (cvs) cvs.style.display = "none";
      if (wait) wait.style.display = "grid";
    }
  }

  _updateTimer() {
    const el = document.getElementById("callDuration");
    if (!el || !this.active) return;
    const sec = Math.floor((Date.now() - this.startedAt) / 1000);
    const m = String(Math.floor(sec / 60)).padStart(2, "0");
    const s = String(sec % 60).padStart(2, "0");
    el.textContent = `${m}:${s}`;
  }

  stop(keepLivestream = false) {
    this.stopRingtone();
    this.active = false;
    this.camOff = true;
    this._vidGen++;
    this._stopTrackPump(0);
    this.vidBusy = false;
    this._audPending = 0;
    if (!keepLivestream) {
      this.clearAllPeerStreams();
    }
    if (this.videoTimer) { clearInterval(this.videoTimer); this.videoTimer = null; }
    if (this.callTimer) { clearInterval(this.callTimer); this.callTimer = null; }
    if (this.processor) { try { this.processor.disconnect(); } catch (e) {} this.processor = null; }
    if (this.captureCtx) { this.captureCtx.close().catch(() => {}); this.captureCtx = null; }
    if (!keepLivestream && !this.canHear && this.playCtx) {
      this.playCtx.close().catch(() => {}); this.playCtx = null;
      this.nextPlayTime = {};
    }
    if (this.localStream) { this.localStream.getTracks().forEach(t => t.stop()); this.localStream = null; }
    if (!keepLivestream) this.stopLivestream();
    if (this.hiddenVid) { this.hiddenVid.srcObject = null; }
    if (this.onActiveChange) this.onActiveChange();
  }
}
"""

MINIGAME_JS = """
const WIN_DIRS = [[0,1], [1,0], [1,1], [1,-1]];

function checkCaroWin(board, r, c, mark) {
  const n = board.length;
  for (const [dr, dc] of WIN_DIRS) {
    const cells = [[r, c]];
    for (const step of [-1, 1]) {
      let nr = r + dr * step, nc = c + dc * step;
      while (nr >= 0 && nr < n && nc >= 0 && nc < n && board[nr][nc] === mark) {
        cells.push([nr, nc]);
        nr += dr * step;
        nc += dc * step;
      }
    }
    if (cells.length >= 4) return cells;
  }
  return null;
}

function renderCaroBoard(containerId, state, onMoveClick) {
  const el = document.getElementById(containerId);
  if (!el) return;
  const board = state.board || [];
  const winSet = new Set((state.win_cells || []).map(([r, c]) => `${r},${c}`));
  el.innerHTML = "";
  for (let r = 0; r < board.length; r++) {
    for (let c = 0; c < board[r].length; c++) {
      const val = board[r][c];
      const cell = document.createElement("button");
      cell.className = "caro-cell" + (val ? ` taken ${val.toLowerCase()}` : "") + (winSet.has(`${r},${c}`) ? " win" : "");
      cell.textContent = val || "";
      cell.disabled = !!val || !!state.winner || !state.can_move;
      cell.onclick = () => onMoveClick(r, c);
      el.appendChild(cell);
    }
  }
}
"""


def get_local_ipv4_list() -> list[str]:
    """Thu thập các địa chỉ IPv4 cục bộ (ưu tiên IP mạng LAN/Wi-Fi đang dùng, kèm 127.0.0.1)."""
    ips: list[str] = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("8.8.8.8", 80))
            primary = probe.getsockname()[0]
            if primary and not primary.startswith("127.") and primary != "0.0.0.0":
                ips.append(primary)
    except OSError:
        pass

    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and ip != "0.0.0.0" and ip not in ips:
                ips.append(ip)
    except OSError:
        pass

    if "127.0.0.1" not in ips:
        ips.append("127.0.0.1")
    return ips


class BufferedLineReader:
    """Đọc dòng phân tách bởi \\n bằng buffer 64KB, phù hợp cả chat lẫn frame âm thanh/video."""

    def __init__(self, sock: socket.socket, max_bytes: int = 1024 * 1024) -> None:
        self.sock = sock
        self.max_bytes = max_bytes
        self._buf = bytearray()
        self._scan_pos = 0

    def has_buffered_line(self) -> bool:
        return self._buf.find(b"\n", self._scan_pos) != -1

    def readline(self, encoding: str = "utf-8") -> str | None:
        while True:
            nl_idx = self._buf.find(b"\n", self._scan_pos)
            if nl_idx != -1:
                raw = bytes(self._buf[:nl_idx])
                del self._buf[: nl_idx + 1]
                self._scan_pos = 0
                try:
                    return raw.decode(encoding).rstrip("\r")
                except UnicodeDecodeError as exc:
                    raise ValueError("Dữ liệu nhận được không phải UTF-8 hợp lệ.") from exc

            self._scan_pos = len(self._buf)
            if len(self._buf) >= self.max_bytes:
                raise ValueError(f"Thông điệp vượt quá giới hạn {self.max_bytes} byte.")

            chunk = self.sock.recv(65536)
            if not chunk:
                if not self._buf:
                    return None
                raw = bytes(self._buf)
                self._buf.clear()
                self._scan_pos = 0
                try:
                    return raw.decode(encoding).rstrip("\r")
                except UnicodeDecodeError as exc:
                    raise ValueError("Dữ liệu nhận được không phải UTF-8 hợp lệ.") from exc
            self._buf.extend(chunk)


def _ws_recv_exact(sock: socket.socket, n: int) -> bytes | None:
    if n <= 0:
        return b""
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            return None
        buf.extend(chunk)
    return bytes(buf)


def ws_pack_frame(opcode: int, payload: bytes) -> bytes:
    n = len(payload)
    first = 0x80 | (opcode & 0x0F)
    if n < 126:
        header = struct.pack("!BB", first, n)
    elif n <= 0xFFFF:
        header = struct.pack("!BBH", first, 126, n)
    else:
        header = struct.pack("!BBQ", first, 127, n)
    return header + payload


def ws_recv_frame(
    sock: socket.socket,
    max_bytes: int = 4 * 1024 * 1024,
    on_ping: Callable[[bytes], None] | None = None,
) -> tuple[int, bytes] | None:
    chunks: list[bytes] = []
    first_opcode = -1
    total = 0
    while True:
        hdr = _ws_recv_exact(sock, 2)
        if hdr is None:
            return None
        b0, b1 = hdr[0], hdr[1]
        fin = (b0 & 0x80) != 0
        opcode = b0 & 0x0F
        masked = (b1 & 0x80) != 0
        length = b1 & 0x7F
        if length == 126:
            ext = _ws_recv_exact(sock, 2)
            if ext is None:
                return None
            length = struct.unpack("!H", ext)[0]
        elif length == 127:
            ext = _ws_recv_exact(sock, 8)
            if ext is None:
                return None
            length = struct.unpack("!Q", ext)[0]
        if length > max_bytes or total + length > max_bytes:
            return None
        if masked:
            mask = _ws_recv_exact(sock, 4)
            if mask is None:
                return None
        else:
            mask = b""
        data = _ws_recv_exact(sock, length)
        if data is None:
            return None
        if masked and length > 0:
            full_mask = (mask * ((length + 3) // 4))[:length]
            data = (int.from_bytes(data, "little") ^ int.from_bytes(full_mask, "little")).to_bytes(length, "little")

        if opcode == 0x8:
            return None
        if opcode == 0x9:
            if on_ping is not None:
                on_ping(data)
            else:
                try:
                    sock.sendall(ws_pack_frame(0xA, data))
                except OSError:
                    return None
            continue
        if opcode == 0xA:
            continue

        if first_opcode == -1:
            first_opcode = opcode
        chunks.append(data)
        total += length
        if fin:
            return first_opcode, (chunks[0] if len(chunks) == 1 else b"".join(chunks))


class _WSClient:
    """Kênh WebSocket nhị phân đẩy media 60 FPS từ Python tới trình duyệt cục bộ không khóa luồng TCP."""

    def __init__(self, sock: socket.socket) -> None:
        self.sock = sock
        self._cond = threading.Condition()
        self._closed = False
        self._ctrl: collections.deque[bytes] = collections.deque()
        self._aud: collections.deque[bytes] = collections.deque(maxlen=24)
        self._vp8: dict[tuple[str, int], collections.deque[tuple[bool, bytes]]] = {}
        self._vp8_wait_key: set[tuple[str, int]] = set()
        self._jpg: dict[tuple[str, int], bytes] = {}
        threading.Thread(target=self._writer, daemon=True).start()

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._ctrl.clear()
            self._aud.clear()
            self._vp8.clear()
            self._jpg.clear()
            self._cond.notify_all()
        try:
            self.sock.close()
        except OSError:
            pass

    def send_pong(self, data: bytes) -> None:
        frame = ws_pack_frame(0xA, data)
        with self._cond:
            if not self._closed:
                self._ctrl.append(frame)
                self._cond.notify()

    def push(self, kind: str, payload: bytes, stream_key: tuple[str, int] | None = None, is_key: bool = False) -> None:
        frame = ws_pack_frame(0x2, payload)
        with self._cond:
            if self._closed:
                return
            if kind == "ctrl":
                if stream_key is not None:
                    self._vp8.pop(stream_key, None)
                    self._vp8_wait_key.discard(stream_key)
                    self._jpg.pop(stream_key, None)
                self._ctrl.append(frame)
            elif kind == "aud":
                self._aud.append(frame)
            elif kind == "vp8" and stream_key is not None:
                q = self._vp8.setdefault(stream_key, collections.deque())
                if is_key:
                    q.clear()
                    self._vp8_wait_key.discard(stream_key)
                    q.append((True, frame))
                else:
                    if stream_key in self._vp8_wait_key:
                        return
                    if len(q) >= 24:
                        q.clear()
                        self._vp8_wait_key.add(stream_key)
                        return
                    q.append((False, frame))
            elif kind == "jpg" and stream_key is not None:
                self._jpg[stream_key] = frame
            self._cond.notify()

    def _has_work(self) -> bool:
        return bool(self._ctrl or self._aud or self._vp8 or self._jpg)

    def _pop_next(self) -> bytes | None:
        if self._ctrl:
            out = b"".join(self._ctrl)
            self._ctrl.clear()
            return out
        if self._aud:
            chunks: list[bytes] = []
            while self._aud and len(chunks) < 4:
                chunks.append(self._aud.popleft())
            return b"".join(chunks)
        if self._vp8:
            sk = next(iter(self._vp8))
            q = self._vp8.pop(sk)
            _, frame = q.popleft()
            if q:
                self._vp8[sk] = q
            return frame
        if self._jpg:
            sk = next(iter(self._jpg))
            return self._jpg.pop(sk)
        return None

    def _writer(self) -> None:
        while True:
            with self._cond:
                while not self._closed and not self._has_work():
                    self._cond.wait()
                if self._closed:
                    return
                data = self._pop_next()
            if not data:
                continue
            try:
                self.sock.sendall(data)
            except OSError:
                self.close()
                return


class WebUIController:
    """Quản lý trạng thái sự kiện & kênh media tốc độ cao cho Desktop Web UI."""

    def __init__(
        self,
        html_content: str,
        on_action: Callable[[dict[str, Any]], dict[str, Any]],
        on_media: Callable[[dict[str, Any]], None] | None = None,
        on_drop_file: Callable[[str, bytes], dict[str, Any]] | None = None,
        on_shutdown: Callable[[], None] | None = None,
        on_binary_media: Callable[[bytes], None] | None = None,
    ) -> None:
        self.html_content = html_content.encode("utf-8")
        self.on_action = on_action
        self.on_media = on_media
        self.on_binary_media = on_binary_media
        self.on_drop_file = on_drop_file
        self.on_shutdown = on_shutdown

        self._lock = threading.Condition()
        self._ws_lock = threading.Lock()
        self._ws_clients: set[_WSClient] = set()
        self._seq = 1
        self._media_seq = 0
        self._events: list[dict[str, Any]] = []
        self._media: list[dict[str, Any]] = []
        self._slice_frames: dict[tuple[str, str], dict[int, dict[int, dict[str, Any]]]] = {}
        self._polled_fid: dict[tuple[str, str], int] = {}
        self._state: dict[str, Any] = {}
        self._drop_stats: dict[str, Any] = {"drop_rate": 0.0, "tx_sent": 0, "tx_dropped": 0}
        self._closed = False
        self._last_poll_at = time.monotonic()
        self._close_beacon_at: float | None = None
        self._has_seen_browser = False

    def register_ws(self, client_ws: _WSClient) -> None:
        with self._ws_lock:
            self._ws_clients.add(client_ws)

    def unregister_ws(self, client_ws: _WSClient) -> None:
        with self._ws_lock:
            self._ws_clients.discard(client_ws)

    def has_ws_client(self) -> bool:
        with self._ws_lock:
            return bool(self._ws_clients)

    def push_ws_binary(
        self,
        kind: str,
        payload: bytes,
        stream_key: tuple[str, int] | None = None,
        is_key: bool = False,
    ) -> bool:
        with self._ws_lock:
            targets = list(self._ws_clients)
        if not targets:
            return False
        for ws in targets:
            ws.push(kind, payload, stream_key=stream_key, is_key=is_key)
        return True

    def push_vp8_frame(
        self,
        sender: str,
        stream_id: int,
        is_key: bool,
        w: int,
        h: int,
        ts_ms: int,
        raw_vp8: bytes,
    ) -> bool:
        sbytes = sender.encode("utf-8")[:255]
        hdr = struct.pack("!BBBHHIB", 0x11, stream_id & 1, 1 if is_key else 0, w & 0xFFFF, h & 0xFFFF, ts_ms & 0xFFFFFFFF, len(sbytes))
        return self.push_ws_binary("vp8", hdr + sbytes + raw_vp8, stream_key=(sender, stream_id), is_key=is_key)

    def push_jpeg_frame(self, sender: str, stream_id: int, w: int, h: int, raw_jpg: bytes) -> bool:
        sbytes = sender.encode("utf-8")[:255]
        hdr = struct.pack("!BBHHB", 0x12, stream_id & 1, w & 0xFFFF, h & 0xFFFF, len(sbytes))
        return self.push_ws_binary("jpg", hdr + sbytes + raw_jpg, stream_key=(sender, stream_id))

    def push_pcm_audio(self, sender: str, raw_pcm: bytes) -> bool:
        sbytes = sender.encode("utf-8")[:255]
        hdr = struct.pack("!BB", 0x13, len(sbytes))
        return self.push_ws_binary("aud", hdr + sbytes + raw_pcm)

    def push_ws_control(self, cmd: int, sender: str = "") -> bool:
        sbytes = sender.encode("utf-8")[:255]
        hdr = struct.pack("!BBB", 0x14, cmd & 0xFF, len(sbytes))
        skey = (sender, 0 if cmd == 0 else 1) if cmd in (0, 1) else None
        return self.push_ws_binary("ctrl", hdr + sbytes, stream_key=skey)

    def set_state(self, **updates: Any) -> None:
        with self._lock:
            self._state.update(updates)
            self._seq += 1
            self._lock.notify_all()

    def emit(self, kind: str, **payload: Any) -> None:
        with self._lock:
            self._seq += 1
            event = {"seq": self._seq, "kind": kind, "time": time.strftime("%H:%M"), **payload}
            self._events.append(event)
            if len(self._events) > 500:
                self._events = self._events[-500:]
            self._lock.notify_all()

    def set_drop_stats(self, **updates: Any) -> None:
        with self._lock:
            self._drop_stats.update(updates)

    def get_drop_stats(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._drop_stats)

    def flush_media(self) -> None:
        with self._lock:
            self._lock.notify_all()

    def emit_media(self, kind: str, _notify: bool = True, **payload: Any) -> None:
        with self._lock:
            self._media_seq += 1
            item = {"seq": self._media_seq, "kind": kind, **payload}
            if kind in ("vids", "lives", "self_vids", "self_lives"):
                sender = str(payload.get("sender", ""))
                s_idx = int(payload.get("slice_idx", 0))
                fid = int(payload.get("fid", 0))
                stream_key = (kind, sender)
                polled = self._polled_fid.get(stream_key, -1)
                if polled > fid and (polled - fid) > 4:
                    # Sender restarted stream with reset fid counter
                    self._slice_frames.pop(stream_key, None)
                    polled = -1
                    self._polled_fid.pop(stream_key, None)
                frames = self._slice_frames.setdefault(stream_key, {})
                frames.setdefault(fid, {})[s_idx] = item
                # Giữ trọn vẹn frame đang gửi dở tới trình duyệt (polled) + tối đa 1 frame mới nhất chưa poll,
                # tuyệt đối không cắt ngang dải của một frame đang hiển thị gây báo mất gói giả.
                unpolled_fids = sorted(f for f in frames if f > polled)
                keep_unpolled = set(unpolled_fids[-1:])
                for f in list(frames.keys()):
                    if f != polled and f not in keep_unpolled:
                        del frames[f]
            else:
                sender = str(payload.get("sender", ""))
                if kind in ("vid", "live"):
                    if not payload.get("data"):
                        s_kind = "vids" if kind == "vid" else "lives"
                        self._slice_frames.pop((s_kind, sender), None)
                        self._polled_fid.pop((s_kind, sender), None)
                    if sender:
                        self._media = [
                            m for m in self._media
                            if not (m["kind"] == kind and str(m.get("sender", "")) == sender)
                        ]
                self._media.append(item)
                if len(self._media) > 120:
                    kept: list[dict[str, Any]] = []
                    aud_kept = 0
                    for m in reversed(self._media):
                        if m["kind"] == "aud":
                            if aud_kept >= 80:
                                continue
                            aud_kept += 1
                        kept.append(m)
                    kept.reverse()
                    self._media = kept
            if _notify:
                self._lock.notify_all()

    def snapshot_since(self, since: int, media_since: int = 0, wait_sec: float = 15.0) -> dict[str, Any]:
        with self._lock:
            self._has_seen_browser = True
            self._last_poll_at = time.monotonic()
            self._close_beacon_at = None
            if self._seq <= since and self._media_seq <= media_since and not self._closed:
                self._lock.wait(timeout=wait_sec)
            self._last_poll_at = time.monotonic()
            state_changed = self._seq > since
            new_events = [e for e in self._events if e["seq"] > since]
            new_media = [m for m in self._media if m["seq"] > media_since]
            slice_items: list[dict[str, Any]] = []
            for stream_key, frames in list(self._slice_frames.items()):
                max_fid = max(frames.keys()) if frames else -1
                for fid in sorted(frames.keys()):
                    f_slices = frames[fid]
                    delivered_any = False
                    for s_idx in sorted(f_slices.keys()):
                        it = f_slices[s_idx]
                        if it["seq"] > media_since:
                            slice_items.append(it)
                            delivered_any = True
                    if delivered_any and fid > self._polled_fid.get(stream_key, -1):
                        self._polled_fid[stream_key] = fid
                    # Dọn các frame cũ đã giao xong hoàn toàn
                    if fid < max_fid and all(it["seq"] <= self._media_seq for it in f_slices.values()) and not delivered_any:
                        del frames[fid]
            slice_items.sort(key=lambda x: (int(x.get("fid", 0)), int(x.get("slice_idx", 0)), x["seq"]))
            new_media.extend(slice_items)
            return {
                "seq": self._seq,
                "media_seq": self._media_seq,
                "state_changed": state_changed,
                "state": dict(self._state) if state_changed else None,
                "events": new_events,
                "media": new_media,
            }

    def mark_window_closed(self) -> None:
        with self._lock:
            self._close_beacon_at = time.monotonic()
            self._lock.notify_all()

    def should_exit_on_close_beacon(self) -> bool:
        with self._lock:
            if not self._has_seen_browser or self._close_beacon_at is None:
                return False
            return (time.monotonic() - self._close_beacon_at) > 1.8 and (
                time.monotonic() - self._last_poll_at
            ) > 1.8

    def shutdown(self) -> None:
        with self._lock:
            self._closed = True
            self._lock.notify_all()
        with self._ws_lock:
            clients_ws = list(self._ws_clients)
            self._ws_clients.clear()
        for ws in clients_ws:
            ws.close()
        if self.on_shutdown is not None:
            self.on_shutdown()


def find_app_browser() -> tuple[str | None, bool]:
    """Ưu tiên Google Chrome (sạch quảng cáo); nếu dùng Edge sẽ bật chế độ chặn promo."""
    chrome_candidates = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        shutil.which("google-chrome"),
        shutil.which("chromium"),
    ]
    for path in chrome_candidates:
        if path and Path(path).is_file():
            return str(path), False

    edge_candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        shutil.which("msedge"),
    ]
    for path in edge_candidates:
        if path and Path(path).is_file():
            return str(path), True

    return None, False


def prepare_clean_profile(profile_dir: str) -> None:
    """Tạo sẵn sentinel First Run & Preferences tắt toàn bộ quảng cáo MSN/Sidebar/FRE của trình duyệt."""
    root = Path(profile_dir)
    default_dir = root / "Default"
    default_dir.mkdir(parents=True, exist_ok=True)
    (root / "First Run").write_text("", encoding="utf-8")
    prefs = {
        "browser": {"has_seen_welcome_page": True, "check_default_browser": False},
        "distribution": {"suppress_first_run_bubble": True, "skip_first_run_ui": True},
        "edge": {
            "show_first_run_experience": False,
            "sidebar_enabled": False,
            "hub_apps_enabled": False,
            "shopping_assistant_enabled": False,
            "ntp_content_enabled": False,
            "show_recommendations": False,
        },
        "sync_promo": {"show_on_first_run_allowed": False},
    }
    (default_dir / "Preferences").write_text(json.dumps(prefs), encoding="utf-8")


def pick_local_file_dialog(initial_dir: str) -> str:
    script = (
        "import tkinter as tk; from tkinter import filedialog; "
        "r = tk.Tk(); r.withdraw(); r.attributes('-topmost', True); "
        f"p = filedialog.askopenfilename(title='Chọn tệp cần gửi', initialdir={initial_dir!r}); "
        "r.destroy(); print(p or '', end='')"
    )
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    return proc.stdout.strip()


def run_desktop_web_app(
    controller: WebUIController,
    width: int = 1040,
    height: int = 740,
    on_started: Callable[[int], None] | None = None,
) -> None:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def handle(self) -> None:
            try:
                super().handle()
            except (ConnectionError, OSError):
                pass

        def _send_json(self, data: dict[str, Any], status: int = HTTPStatus.OK) -> None:
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/":
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(controller.html_content)))
                self.end_headers()
                self.wfile.write(controller.html_content)
                return

            if parsed.path == "/ws/media" and self.headers.get("Upgrade", "").lower() == "websocket":
                ws_key = self.headers.get("Sec-WebSocket-Key", "").strip()
                if not ws_key:
                    self._send_json({"ok": False}, status=HTTPStatus.BAD_REQUEST)
                    return
                accept = base64.b64encode(
                    hashlib.sha1((ws_key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()
                ).decode("ascii")
                resp = (
                    "HTTP/1.1 101 Switching Protocols\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
                ).encode("ascii")
                self.connection.sendall(resp)
                self.close_connection = True
                ws_client = _WSClient(self.connection)
                controller.register_ws(ws_client)
                try:
                    while not controller._closed:
                        res = ws_recv_frame(self.connection, on_ping=ws_client.send_pong)
                        if res is None:
                            break
                        opcode, payload = res
                        if opcode == 0x2 and controller.on_binary_media is not None:
                            try:
                                controller.on_binary_media(payload)
                            except Exception:
                                pass
                except (ConnectionError, OSError):
                    pass
                finally:
                    controller.unregister_ws(ws_client)
                    ws_client.close()
                return

            if parsed.path == "/api/events":
                qs = urllib.parse.parse_qs(parsed.query)
                since = int(qs.get("since", ["0"])[0])
                msince = int(qs.get("msince", ["0"])[0])
                self._send_json(controller.snapshot_since(since, msince))
                return

            if parsed.path == "/api/drop-stats":
                self._send_json(controller.get_drop_stats())
                return

            if parsed.path == "/api/health":
                self._send_json({"ok": True})
                return

            self._send_json({"ok": False}, status=HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            length = int(self.headers.get("Content-Length", "0") or 0)

            if parsed.path == "/api/window-closed":
                if length > 0:
                    self.rfile.read(length)
                controller.mark_window_closed()
                self._send_json({"ok": True})
                return

            if parsed.path == "/api/media":
                body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
                if controller.on_media is not None:
                    try:
                        controller.on_media(json.loads(body))
                    except Exception:
                        pass
                self._send_json({"ok": True})
                return

            if parsed.path == "/api/upload-drop" and controller.on_drop_file is not None:
                raw_name = urllib.parse.unquote(self.headers.get("X-File-Name", "dropped.bin"))
                data = self.rfile.read(length)
                try:
                    result = controller.on_drop_file(raw_name, data)
                    self._send_json(result)
                except Exception as exc:
                    self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
                return

            if parsed.path == "/api/action":
                body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
                try:
                    payload = json.loads(body)
                    result = controller.on_action(payload)
                    self._send_json(result)
                except Exception as exc:
                    self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if length > 0:
                self.rfile.read(length)
            self._send_json({"ok": False}, status=HTTPStatus.NOT_FOUND)

    class QuietServer(ThreadingHTTPServer):
        daemon_threads = True
        allow_reuse_address = True

        def get_request(self):
            conn, addr = super().get_request()
            try:
                conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
            return conn, addr

    httpd = QuietServer(("127.0.0.1", 0), Handler)
    ui_port = httpd.server_address[1]
    url = f"http://127.0.0.1:{ui_port}/"

    if on_started is not None:
        on_started(ui_port)

    srv_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    srv_thread.start()

    if os.environ.get("SOCKET_LAB_NO_BROWSER") == "1":
        try:
            while not controller._closed:
                time.sleep(0.2)
        except KeyboardInterrupt:
            pass
        finally:
            controller.shutdown()
            httpd.shutdown()
            httpd.server_close()
        return

    browser, is_edge = find_app_browser()
    profile_dir: str | None = None
    proc: subprocess.Popen | None = None

    try:
        if browser:
            profile_dir = tempfile.mkdtemp(prefix="socket_lab_ui_")
            prepare_clean_profile(profile_dir)
            cmd = [
                browser,
                f"--app={url}",
                f"--window-size={width},{height}",
                f"--user-data-dir={profile_dir}",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-sync",
                "--disable-extensions",
                "--disable-default-apps",
                "--disable-background-networking",
                "--disable-component-update",
                "--disable-notifications",
                "--disable-background-timer-throttling",
                "--disable-backgrounding-occluded-windows",
                "--disable-renderer-backgrounding",
            ]
            if is_edge:
                cmd.append(
                    "--disable-features=msEdgeFRE,msEdgeSidebar,msEdgeSidebarV2,msHubApps,"
                    "msUndersideButton,msShowSignInDialog,msImplicitSignin,msEdgeShopping,"
                    "msNtpFeed,msRewards,msSplitScreen"
                )
            proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            while True:
                if proc.poll() is not None:
                    break
                if controller.should_exit_on_close_beacon():
                    break
                time.sleep(0.25)
        else:
            webbrowser.open(url)
            while not controller.should_exit_on_close_beacon():
                time.sleep(0.25)
    except KeyboardInterrupt:
        pass
    finally:
        controller.shutdown()
        httpd.shutdown()
        httpd.server_close()
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
        if profile_dir:
            shutil.rmtree(profile_dir, ignore_errors=True)
