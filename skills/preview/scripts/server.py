#!/usr/bin/env python3
"""Multi-file markdown preview server with live editing and channel switching."""

import base64
import hashlib
import http.server
import json
import os
import shutil
import signal
import socket
import socketserver
import struct
import subprocess
import sys
import tempfile
import threading
import urllib.parse

PID_FILE = os.path.expanduser("~/.claude/skills/preview/.preview-server.json")

def find_free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("", 0))
        return s.getsockname()[1]

def save_server_info(port, files):
    with open(PID_FILE, "w") as f:
        json.dump({"pid": os.getpid(), "port": port, "files": files}, f)

def load_server_info():
    try:
        with open(PID_FILE, "r") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return None

def cleanup_pid_file():
    try:
        os.remove(PID_FILE)
    except FileNotFoundError:
        pass

def server_is_alive(info):
    if not info:
        return False
    try:
        import urllib.request
        urllib.request.urlopen(f"http://127.0.0.1:{info['port']}/api/files", timeout=2)
        return True
    except Exception:
        return False

# --- CLI: add file to running server ---
if len(sys.argv) > 1 and sys.argv[1] == "--add":
    filepath = os.path.abspath(sys.argv[2]) if len(sys.argv) > 2 else None
    if not filepath or not os.path.isfile(filepath):
        print("Usage: server.py --add <markdown-file>", file=sys.stderr)
        sys.exit(1)
    info = load_server_info()
    if not server_is_alive(info):
        print("NO_SERVER", flush=True)
        sys.exit(1)
    import urllib.request
    req = urllib.request.Request(
        f"http://127.0.0.1:{info['port']}/api/add",
        data=json.dumps({"file": filepath}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    resp = urllib.request.urlopen(req, timeout=5)
    result = json.loads(resp.read())
    print(f"http://127.0.0.1:{info['port']}", flush=True)
    sys.exit(0)

# --- Normal startup ---
FILE_PATH = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else None
if not FILE_PATH or not os.path.isfile(FILE_PATH):
    print(f"Usage: python3 {sys.argv[0]} <markdown-file>", file=sys.stderr)
    sys.exit(1)

FILES = [FILE_PATH]
PORT = find_free_port()

# ==================== WEBSOCKET PROTOCOL (RFC 6455) ====================

WS_MAGIC = "258EAFA5-E914-47DA-95CA-5AB5DC786C44"

def ws_decode_frame(buf):
    if len(buf) < 2:
        return None, None, 0
    b0, b1 = buf[0], buf[1]
    opcode = b0 & 0x0F
    masked = b1 & 0x80
    length = b1 & 0x7F
    offset = 2
    if length == 126:
        if len(buf) < 4:
            return None, None, 0
        length = struct.unpack(">H", buf[2:4])[0]
        offset = 4
    elif length == 127:
        if len(buf) < 10:
            return None, None, 0
        length = struct.unpack(">Q", buf[2:10])[0]
        offset = 10
    if masked:
        if len(buf) < offset + 4:
            return None, None, 0
        mask = buf[offset:offset + 4]
        offset += 4
    if len(buf) < offset + length:
        return None, None, 0
    payload = buf[offset:offset + length]
    if masked:
        payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    return opcode, payload, offset + length

def ws_encode_frame(opcode, payload):
    if isinstance(payload, str):
        payload = payload.encode("utf-8")
    frame = bytes([0x80 | opcode])
    length = len(payload)
    if length < 126:
        frame += bytes([length])
    elif length < 65536:
        frame += bytes([126]) + struct.pack(">H", length)
    else:
        frame += bytes([127]) + struct.pack(">Q", length)
    return frame + payload

def ws_send(sock, lock, data, opcode=0x01):
    frame = ws_encode_frame(opcode, data if isinstance(data, bytes) else json.dumps(data))
    try:
        with lock:
            sock.sendall(frame)
    except Exception:
        pass

# ==================== COLLABORATION STATE ====================

collab_lock = threading.Lock()
collab_rooms = {}
next_user_number = [1]
files_lock = threading.Lock()

USER_COLORS = [
    "#5B39F3", "#EC3636", "#0D9488", "#D97706",
    "#2563EB", "#DB2777", "#059669", "#7C3AED",
]

def get_room(file_path):
    if file_path not in collab_rooms:
        content = ""
        try:
            with open(file_path, "r") as f:
                content = f.read()
        except Exception:
            pass
        collab_rooms[file_path] = {"clients": {}, "content": content, "version": 0}
    return collab_rooms[file_path]

def register_client(file_path, sock):
    with collab_lock:
        room = get_room(file_path)
        cid = f"user-{next_user_number[0]}"
        name = f"User {next_user_number[0]}"
        color = USER_COLORS[(next_user_number[0] - 1) % len(USER_COLORS)]
        next_user_number[0] += 1
        send_lock = threading.Lock()
        room["clients"][cid] = {"socket": sock, "name": name, "color": color, "send_lock": send_lock, "file": file_path}
        return cid, name, color, send_lock

def unregister_client(file_path, cid):
    with collab_lock:
        room = collab_rooms.get(file_path)
        if room and cid in room["clients"]:
            del room["clients"][cid]
        presence = get_presence_locked(file_path)
    broadcast_to_room(file_path, {"type": "presence_update", "users": presence})

def get_presence_locked(file_path):
    room = collab_rooms.get(file_path)
    if not room:
        return []
    return [{"id": cid, "name": c["name"], "color": c["color"]} for cid, c in room["clients"].items()]

def broadcast_to_room(file_path, message, exclude_cid=None):
    with collab_lock:
        room = collab_rooms.get(file_path)
        if not room:
            return
        clients = list(room["clients"].items())
    msg_bytes = ws_encode_frame(0x01, json.dumps(message) if isinstance(message, dict) else message)
    dead = []
    for cid, client in clients:
        if cid == exclude_cid:
            continue
        try:
            with client["send_lock"]:
                client["socket"].sendall(msg_bytes)
        except Exception:
            dead.append(cid)
    if dead:
        with collab_lock:
            room = collab_rooms.get(file_path)
            if room:
                for cid in dead:
                    room["clients"].pop(cid, None)

def compute_ai_chunks(old_content, new_content):
    common = 0
    min_len = min(len(old_content), len(new_content))
    while common < min_len and old_content[common] == new_content[common]:
        common += 1
    changed = new_content[common:]
    if not changed:
        return []
    chunks = []
    while changed:
        if len(changed) <= 50:
            chunks.append(changed)
            break
        cut = 40
        for i in range(min(50, len(changed)) - 1, 20, -1):
            if changed[i] in " \n\t":
                cut = i + 1
                break
        chunks.append(changed[:cut])
        changed = changed[cut:]
    return chunks

HTML_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Blitzy Preview</title>
<style>
  @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=Space+Grotesk:wght@400;500;600;700&family=Fira+Code:wght@400;500&display=swap');
  :root { --blitzy-purple: #5B39F3; --blitzy-purple-dark: #2D1C77; --blitzy-purple-light: #7A6DEC; --blitzy-navy: #1A105F; --blitzy-teal: #94FAD5; --blitzy-teal-muted: #77C8AB; --blitzy-brand-50: #F2F0FE; --blitzy-brand-100: #D4CBFC; --blitzy-gray-50: #F5F5F5; --blitzy-text-primary: #000000; --blitzy-text-secondary: #333333; --blitzy-text-muted: #5F5B76; --blitzy-text-tertiary: #999999; --blitzy-border-light: #D9D9D9; --blitzy-success: #005335; --blitzy-success-bg: #C9FCEA; --blitzy-error: #EC3636; --blitzy-error-bg: #FFDFDF; --blitzy-warning: #92600C; --blitzy-warning-bg: #FFFBEB; }
  * { margin: 0; padding: 0; box-sizing: border-box; }
  body { font-family: 'Inter', system-ui, -apple-system, sans-serif; height: 100vh; display: flex; flex-direction: column; background: var(--blitzy-gray-50); color: var(--blitzy-text-secondary); }
  .toolbar { display: flex; align-items: center; gap: 12px; padding: 10px 20px; background: var(--blitzy-navy); border-bottom: 2px solid var(--blitzy-purple); flex-shrink: 0; flex-wrap: nowrap; }
  .toolbar button { padding: 6px 16px; border: 1px solid rgba(255,255,255,0.15); border-radius: 6px; background: rgba(255,255,255,0.08); color: rgba(255,255,255,0.9); cursor: pointer; font-size: 13px; font-family: 'Inter', sans-serif; transition: all 0.15s; white-space: nowrap; }
  .toolbar button:hover { background: rgba(255,255,255,0.15); }
  .toolbar .save-btn { background: var(--blitzy-purple); border-color: var(--blitzy-purple); color: white; font-weight: 600; }
  .toolbar .save-btn:hover { background: var(--blitzy-purple-light); }
  .toolbar .save-btn.saved { background: var(--blitzy-success); border-color: var(--blitzy-success); }
  .toolbar .sync-btn { background: rgba(148,250,213,0.12); border-color: rgba(148,250,213,0.25); color: var(--blitzy-teal); font-weight: 600; }
  .toolbar .sync-btn:hover { background: rgba(148,250,213,0.22); }
  .toolbar .sync-btn.syncing { opacity: 0.6; pointer-events: none; }
  .toolbar .sync-btn.synced { background: var(--blitzy-success); border-color: var(--blitzy-success); color: white; }
  .toolbar .status { font-size: 12px; color: var(--blitzy-teal-muted); white-space: nowrap; }

  /* Channel selector */
  .channel-wrap { position: relative; flex: 1; min-width: 0; }
  .channel-btn { display: flex; align-items: center; gap: 8px; padding: 7px 14px; border: 1px solid rgba(255,255,255,0.15); border-radius: 6px; background: rgba(255,255,255,0.06); color: rgba(255,255,255,0.9); cursor: pointer; font-family: 'Space Grotesk', system-ui, sans-serif; font-size: 14px; font-weight: 600; letter-spacing: -0.02em; width: 100%; text-align: left; transition: all 0.15s; }
  .channel-btn:hover { background: rgba(255,255,255,0.12); }
  .channel-btn .arrow { font-size: 10px; opacity: 0.5; margin-left: auto; flex-shrink: 0; }
  .channel-btn .fname { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .channel-btn .arrow { transition: transform 0.15s; }
  .channel-btn.open .arrow { transform: rotate(180deg); }
  .channel-menu-header { padding: 8px 16px 4px; font-size: 11px; color: rgba(255,255,255,0.35); text-transform: uppercase; letter-spacing: 0.08em; font-weight: 600; }
  .channel-menu { display: none; position: absolute; top: calc(100% + 6px); left: 0; right: 0; background: var(--blitzy-navy); border: 1px solid rgba(255,255,255,0.12); border-radius: 8px; z-index: 100; box-shadow: 0 8px 24px rgba(0,0,0,0.35); overflow: hidden; max-height: 360px; overflow-y: auto; }
  .channel-menu.open { display: block; }
  .channel-menu button { display: flex; align-items: center; gap: 10px; width: 100%; padding: 10px 16px; border: none; border-radius: 0; background: none; color: rgba(255,255,255,0.75); font-size: 13px; font-family: 'Inter', sans-serif; cursor: pointer; text-align: left; transition: background 0.1s; }
  .channel-menu button:hover { background: rgba(255,255,255,0.08); }
  .channel-menu button.active { background: rgba(91,57,243,0.2); color: white; font-weight: 600; }
  .channel-menu button .ch-name { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .channel-menu button .ch-path { font-size: 11px; color: rgba(255,255,255,0.35); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 260px; }
  .channel-menu button .ch-dot { width: 8px; height: 8px; border-radius: 50%; background: var(--blitzy-teal); flex-shrink: 0; }
  .channel-menu button .ch-dot.unsaved { background: var(--blitzy-warning-bg); }

  .container { display: flex; flex: 1; overflow: hidden; }
  .pane { flex: 1; overflow: auto; }
  .editor-pane { border-right: 2px solid var(--blitzy-border-light); display: flex; flex-direction: column; background: #1E1E2E; }
  .editor-pane textarea { flex: 1; width: 100%; resize: none; border: none; outline: none; padding: 24px; font-family: 'Fira Code', 'JetBrains Mono', monospace; font-size: 14px; line-height: 1.7; background: #1E1E2E; color: #CDD6F4; tab-size: 2; }
  .preview-pane { padding: 32px 48px; background: #ffffff; color: var(--blitzy-text-secondary); }
  .preview-pane h1, .preview-pane h2, .preview-pane h3, .preview-pane h4 { font-family: 'Space Grotesk', system-ui, sans-serif; color: var(--blitzy-text-primary); letter-spacing: -0.03em; line-height: 1.15; font-weight: 500; }
  .preview-pane h1 { font-size: 2.2em; margin: 0.5em 0; padding-bottom: 0.3em; border-bottom: 2px solid var(--blitzy-brand-100); }
  .preview-pane h2 { font-size: 1.6em; margin: 0.7em 0; padding-bottom: 0.25em; border-bottom: 1px solid var(--blitzy-border-light); }
  .preview-pane h3 { font-size: 1.25em; margin: 0.8em 0; }
  .preview-pane p { margin: 1em 0; line-height: 1.7; max-width: 72ch; }
  .preview-pane code { background: var(--blitzy-brand-50); padding: 2px 6px; border-radius: 4px; font-size: 0.88em; font-family: 'Fira Code', monospace; color: var(--blitzy-purple); }
  .preview-pane pre { background: #1E1E2E; color: #CDD6F4; padding: 20px; border-radius: 8px; overflow-x: auto; margin: 1.2em 0; }
  .preview-pane pre code { background: none; padding: 0; color: inherit; }
  .preview-pane table { border-collapse: collapse; width: 100%; margin: 1.2em 0; font-size: 0.92em; }
  .preview-pane th { background: var(--blitzy-purple); color: white; font-weight: 600; padding: 10px 14px; text-align: left; font-size: 0.9em; text-transform: uppercase; letter-spacing: 0.04em; }
  .preview-pane th:first-child { border-radius: 6px 0 0 0; }
  .preview-pane th:last-child { border-radius: 0 6px 0 0; }
  .preview-pane td { padding: 10px 14px; border-bottom: 1px solid var(--blitzy-border-light); }
  .preview-pane tr:nth-child(even) td { background: var(--blitzy-brand-50); }
  .preview-pane blockquote { border-left: 4px solid var(--blitzy-purple); padding: 16px 20px; margin: 1em 0; background: var(--blitzy-brand-50); color: var(--blitzy-text-secondary); border-radius: 0 8px 8px 0; font-style: normal; }
  .preview-pane ul, .preview-pane ol { padding-left: 1.5em; margin: 1em 0; }
  .preview-pane li { margin: 0.35em 0; line-height: 1.6; }
  .preview-pane li::marker { color: var(--blitzy-purple); }
  .preview-pane hr { border: none; border-top: 2px solid var(--blitzy-brand-100); margin: 2em 0; }
  .preview-pane a { color: var(--blitzy-purple); text-decoration: none; font-weight: 500; }
  .preview-pane a:hover { text-decoration: underline; color: var(--blitzy-purple-dark); }
  .preview-pane img { max-width: 100%; border-radius: 8px; }
  .preview-pane .mermaid-diagram { margin: 1.2em 0; overflow-x: auto; }
  .preview-pane .mermaid-diagram svg { max-width: 100%; height: auto; }
  .preview-pane strong { font-weight: 600; color: var(--blitzy-text-primary); }
  .mode-toggle { display: flex; border: 1px solid rgba(255,255,255,0.15); border-radius: 6px; overflow: hidden; }
  .mode-toggle button { border: none; border-radius: 0; }
  .mode-toggle button.active { background: var(--blitzy-purple); color: white; }
  .mdx-import { background: #1E1E2E; color: var(--blitzy-brand-100); padding: 8px 14px; border-radius: 6px; font-family: 'Fira Code', monospace; font-size: 0.85em; margin: 6px 0; display: block; border-left: 3px solid var(--blitzy-purple); }
  .mdx-import .kw { color: var(--blitzy-purple-light); }
  .mdx-import .str { color: var(--blitzy-teal-muted); }
  .mdx-component { border: 1px dashed var(--blitzy-purple-light); border-radius: 8px; padding: 14px 18px; margin: 14px 0; background: var(--blitzy-brand-50); }
  .mdx-component-tag { display: inline-block; background: var(--blitzy-purple); color: white; font-size: 0.75em; font-weight: 600; padding: 2px 10px; border-radius: 4px; font-family: 'Fira Code', monospace; margin-bottom: 8px; }
  .mdx-component-props { font-size: 0.8em; color: var(--blitzy-text-muted); font-family: 'Fira Code', monospace; margin-top: 4px; }
  .mdx-expr { background: var(--blitzy-warning-bg); color: var(--blitzy-warning); padding: 1px 6px; border-radius: 4px; font-family: 'Fira Code', monospace; font-size: 0.9em; }
  .export-wrap { position: relative; }
  .export-menu { display: none; position: absolute; top: calc(100% + 6px); right: 0; background: var(--blitzy-navy); border: 1px solid rgba(255,255,255,0.12); border-radius: 8px; min-width: 200px; z-index: 100; box-shadow: 0 8px 24px rgba(0,0,0,0.35); overflow: hidden; }
  .export-menu.open { display: block; }
  .export-menu button { display: flex; align-items: center; gap: 10px; width: 100%; padding: 10px 16px; border: none; border-radius: 0; background: none; color: rgba(255,255,255,0.85); font-size: 13px; font-family: 'Inter', sans-serif; cursor: pointer; text-align: left; transition: background 0.1s; }
  .export-menu button:hover { background: rgba(255,255,255,0.1); }
  .export-menu button .icon-char { font-size: 15px; width: 20px; text-align: center; opacity: 0.7; }
  .export-menu .sep { height: 1px; background: rgba(255,255,255,0.08); margin: 2px 0; }
  .export-toast { position: fixed; bottom: 24px; right: 24px; background: var(--blitzy-navy); color: white; padding: 10px 20px; border-radius: 8px; font-size: 13px; font-family: 'Inter', sans-serif; box-shadow: 0 4px 16px rgba(0,0,0,0.3); border-left: 3px solid var(--blitzy-teal); opacity: 0; transition: opacity 0.2s; pointer-events: none; z-index: 200; }
  .export-toast.visible { opacity: 1; }
  @media print { html, body { height: auto !important; overflow: visible !important; } .toolbar { display: none !important; } .export-toast { display: none !important; } .container { display: block !important; height: auto !important; overflow: visible !important; } .editor-pane { display: none !important; } .pane { overflow: visible !important; height: auto !important; flex: none !important; } .preview-pane { padding: 40px 60px !important; overflow: visible !important; height: auto !important; } .preview-pane pre { white-space: pre-wrap !important; word-wrap: break-word !important; } .preview-pane table { page-break-inside: auto; } .preview-pane tr { page-break-inside: avoid; } .preview-pane h1, .preview-pane h2, .preview-pane h3 { page-break-after: avoid; } .preview-pane pre, .preview-pane blockquote { page-break-inside: avoid; } #annotationCanvas, #annotationNotes, .annotation-toolbar, .toolbar-annotate, #annotationPromptModal, .collab-presence, .ws-dot, .ai-typing-bar { display: none !important; } }

  /* --- Annotation overlay --- */
  .preview-pane { position: relative; }
  .preview-pane.annotating { cursor: crosshair; }
  .preview-pane.annotating #previewContent { user-select: none; pointer-events: none; }
  #annotationCanvas { display: none; position: absolute; top: 0; left: 0; width: 100%; pointer-events: none; z-index: 50; }
  .preview-pane.annotating #annotationCanvas { display: block; pointer-events: auto; }
  #annotationNotes { position: absolute; top: 0; left: 0; width: 100%; height: 0; overflow: visible; z-index: 55; }
  .annotation-toolbar { display: none; align-items: center; gap: 4px; padding: 3px 8px; background: rgba(91,57,243,0.15); border-radius: 6px; margin-left: 4px; }
  .annotation-toolbar.active { display: flex; }
  .annotation-toolbar button { width: 30px; height: 30px; border: 1px solid transparent; border-radius: 6px; background: none; color: rgba(255,255,255,0.8); cursor: pointer; font-size: 15px; display: flex; align-items: center; justify-content: center; padding: 0; }
  .annotation-toolbar button:hover { background: rgba(255,255,255,0.12); }
  .annotation-toolbar button.active { background: var(--blitzy-purple); border-color: var(--blitzy-purple-light); color: white; }
  .annotation-toolbar .sep { width: 1px; height: 20px; background: rgba(255,255,255,0.2); margin: 0 2px; flex-shrink: 0; }
  .annotation-toolbar .export-prompt-btn { width: auto; padding: 0 10px; font-size: 12px; font-weight: 600; letter-spacing: 0.01em; gap: 5px; }
  .annotation-toolbar .tool-group, .annotation-toolbar .color-group { display: flex; align-items: center; gap: 2px; }
  .annotation-toolbar .color-group { gap: 3px; }
  .annotation-toolbar button svg { flex-shrink: 0; }
  .annotation-toolbar .ann-color-swatch { width: 18px; height: 18px; border-radius: 50%; border: 2px solid rgba(255,255,255,0.15); cursor: pointer; padding: 0; background: none; flex-shrink: 0; transition: transform 0.1s, border-color 0.15s; font-size: 0; }
  .annotation-toolbar .ann-color-swatch:hover { transform: scale(1.2); background: none; }
  .annotation-toolbar .ann-color-swatch.active { border-color: rgba(255,255,255,0.9); transform: scale(1.2); background: none; box-shadow: 0 0 6px rgba(255,255,255,0.3); }
  .annotation-toolbar .ann-color-swatch .swatch-dot { display: block; width: 100%; height: 100%; border-radius: 50%; }
  .toolbar-annotate { background: rgba(148,250,213,0.10); border-color: rgba(148,250,213,0.2); color: var(--blitzy-teal); font-weight: 600; }
  .toolbar-annotate:hover { background: rgba(148,250,213,0.2); }
  .toolbar-annotate.on { background: var(--blitzy-purple); border-color: var(--blitzy-purple); color: white; }
  .annotation-note { position: absolute; min-width: 150px; max-width: 260px; background: #FFFBEB; border: 1px solid #E5D9A0; border-radius: 6px; padding: 8px 10px; font-size: 13px; font-family: 'Inter', sans-serif; box-shadow: 0 2px 8px rgba(0,0,0,0.12); z-index: 60; cursor: move; }
  .annotation-note textarea { width: 100%; border: none; background: transparent; resize: vertical; font-size: 13px; font-family: 'Inter', sans-serif; outline: none; min-height: 36px; line-height: 1.4; }
  .annotation-note .note-close { position: absolute; top: 2px; right: 4px; background: none; border: none; color: #999; cursor: pointer; font-size: 14px; line-height: 1; padding: 2px; }
  .annotation-note .note-close:hover { color: #333; }
  #annotationPromptModal { display: none; position: fixed; inset: 0; background: rgba(0,0,0,0.55); z-index: 300; align-items: center; justify-content: center; }
  #annotationPromptModal.open { display: flex; }
  .ann-modal { background: white; border-radius: 12px; width: 700px; max-width: 90vw; max-height: 80vh; display: flex; flex-direction: column; box-shadow: 0 16px 48px rgba(0,0,0,0.25); }
  .ann-modal-header { padding: 16px 20px; border-bottom: 1px solid var(--blitzy-border-light); font-family: 'Space Grotesk', sans-serif; font-weight: 600; font-size: 16px; display: flex; justify-content: space-between; align-items: center; color: var(--blitzy-text-primary); }
  .ann-modal-header button { background: none; border: none; font-size: 20px; cursor: pointer; color: var(--blitzy-text-muted); padding: 0 4px; }
  .ann-modal textarea { flex: 1; padding: 16px 20px; border: none; outline: none; font-family: 'Fira Code', monospace; font-size: 13px; line-height: 1.6; resize: none; background: var(--blitzy-gray-50); min-height: 300px; }
  .ann-modal-footer { padding: 12px 20px; border-top: 1px solid var(--blitzy-border-light); display: flex; gap: 8px; justify-content: flex-end; }
  .ann-modal-footer button { padding: 8px 20px; border-radius: 6px; border: 1px solid var(--blitzy-border-light); font-family: 'Inter', sans-serif; font-size: 13px; cursor: pointer; background: white; color: var(--blitzy-text-secondary); }
  .ann-modal-footer button:hover { background: var(--blitzy-gray-50); }
  .ann-modal-footer .primary { background: var(--blitzy-purple); color: white; border-color: var(--blitzy-purple); font-weight: 600; }
  .ann-modal-footer .primary:hover { background: var(--blitzy-purple-light); }
  /* --- Collaboration Presence --- */
  .collab-presence { display: flex; align-items: center; gap: 4px; margin-left: auto; margin-right: 8px; }
  .collab-avatar { width: 26px; height: 26px; border-radius: 50%; display: flex; align-items: center; justify-content: center; font-size: 10px; font-weight: 700; color: white; border: 2px solid rgba(255,255,255,0.15); cursor: default; position: relative; flex-shrink: 0; transition: transform 0.15s; }
  .collab-avatar:hover { transform: scale(1.15); z-index: 10; }
  .collab-avatar .avatar-tooltip { display: none; position: absolute; bottom: calc(100% + 6px); left: 50%; transform: translateX(-50%); background: var(--blitzy-navy); color: white; font-size: 11px; font-weight: 500; padding: 4px 10px; border-radius: 4px; white-space: nowrap; box-shadow: 0 2px 8px rgba(0,0,0,0.3); pointer-events: none; }
  .collab-avatar:hover .avatar-tooltip { display: block; }
  .collab-avatar.ai-avatar { border-color: var(--blitzy-teal); animation: ai-pulse 2s ease-in-out infinite; }
  @keyframes ai-pulse { 0%,100% { box-shadow: 0 0 0 0 rgba(148,250,213,0.4); } 50% { box-shadow: 0 0 0 6px rgba(148,250,213,0); } }
  .ai-typing-bar { position: fixed; bottom: 24px; left: 50%; transform: translateX(-50%); background: var(--blitzy-navy); color: var(--blitzy-teal); padding: 8px 20px; border-radius: 20px; font-size: 13px; font-family: 'Inter',sans-serif; box-shadow: 0 4px 16px rgba(0,0,0,0.3); border: 1px solid rgba(148,250,213,0.2); display: none; z-index: 200; gap: 8px; align-items: center; }
  .ai-typing-bar.visible { display: flex; }
  .ai-typing-dots span { display: inline-block; width: 5px; height: 5px; border-radius: 50%; background: var(--blitzy-teal); margin: 0 2px; animation: dot-bounce 1.4s ease-in-out infinite; }
  .ai-typing-dots span:nth-child(2) { animation-delay: 0.2s; }
  .ai-typing-dots span:nth-child(3) { animation-delay: 0.4s; }
  @keyframes dot-bounce { 0%,80%,100% { transform: scale(0.6); opacity: 0.4; } 40% { transform: scale(1); opacity: 1; } }
  .ws-dot { width: 8px; height: 8px; border-radius: 50%; flex-shrink: 0; transition: background 0.3s; }
  .ws-dot.connected { background: var(--blitzy-teal); }
  .ws-dot.disconnected { background: var(--blitzy-error); }
  .ws-dot.connecting { background: #D97706; animation: blink 1s step-end infinite; }
  @keyframes blink { 50% { opacity: 0.3; } }
</style>
<script src="https://cdn.jsdelivr.net/npm/marked/marked.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/mermaid/dist/mermaid.min.js"></script>
</head>
<body>
<div class="toolbar">
  <div class="channel-wrap">
    <button class="channel-btn" id="channelBtn" onclick="toggleChannels(event)">
      <span class="fname" id="channelName">Loading...</span>
      <span class="arrow">&#9662;</span>
    </button>
    <div class="channel-menu" id="channelMenu"></div>
  </div>
  <span class="status" id="status"></span>
  <div class="collab-presence" id="collabPresence"></div>
  <span class="ws-dot disconnected" id="wsDot" title="Disconnected"></span>
  <div class="mode-toggle">
    <button class="active" onclick="setMode('split')">Split</button>
    <button onclick="setMode('edit')">Edit</button>
    <button onclick="setMode('preview')">Preview</button>
  </div>
  <button class="sync-btn" id="syncBtn" onclick="syncFromDisk()" title="Reload file from disk">Sync</button>
  <button class="save-btn" id="saveBtn" onclick="save()">Save</button>
  <button class="toolbar-annotate" id="annotateToggle" onclick="toggleAnnotationMode()">Edit</button>
  <div class="annotation-toolbar" id="annotationToolbar">
    <div class="tool-group">
      <button id="tool-freehand" onclick="setAnnotationTool('freehand')" title="Freehand (F)"><svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12c2-3 4-1 6-4s2-5 6-5"/></svg></button>
      <button id="tool-arrow" onclick="setAnnotationTool('arrow')" title="Arrow (A)"><svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><line x1="3" y1="13" x2="13" y2="3"/><polyline points="7,3 13,3 13,9"/></svg></button>
      <button id="tool-rect" onclick="setAnnotationTool('rect')" title="Rectangle (R)"><svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" stroke-dasharray="3 2"><rect x="2" y="3" width="12" height="10" rx="1"/></svg></button>
      <button id="tool-circle" onclick="setAnnotationTool('circle')" title="Circle (C)"><svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5"><ellipse cx="8" cy="8" rx="6" ry="5"/></svg></button>
      <button id="tool-note" onclick="setAnnotationTool('note')" title="Sticky Note (N)"><svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M13 2H3a1 1 0 00-1 1v10a1 1 0 001 1h7l4-4V3a1 1 0 00-1-1z"/><path d="M10 14v-4h4"/></svg></button>
    </div>
    <div class="sep"></div>
    <div class="color-group">
      <button class="ann-color-swatch active" onclick="setAnnColor('#5B39F3',this)" title="Purple"><span class="swatch-dot" style="background:#5B39F3;"></span></button>
      <button class="ann-color-swatch" onclick="setAnnColor('#EC3636',this)" title="Red"><span class="swatch-dot" style="background:#EC3636;"></span></button>
      <button class="ann-color-swatch" onclick="setAnnColor('#D97706',this)" title="Amber"><span class="swatch-dot" style="background:#D97706;"></span></button>
      <button class="ann-color-swatch" onclick="setAnnColor('#0D9488',this)" title="Teal"><span class="swatch-dot" style="background:#0D9488;"></span></button>
    </div>
    <div class="sep"></div>
    <button onclick="undoAnnotation()" title="Undo (&#8984;Z)"><svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="4,7 1,4 4,1"/><path d="M1 4h9a4 4 0 010 8H7"/></svg></button>
    <button onclick="clearAnnotations()" title="Clear All"><svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M2 4h12"/><path d="M5 4V2.5a.5.5 0 01.5-.5h5a.5.5 0 01.5.5V4"/><path d="M3 4l1 10h8l1-10"/><line x1="6.5" y1="7" x2="6.5" y2="11"/><line x1="9.5" y1="7" x2="9.5" y2="11"/></svg></button>
    <div class="sep"></div>
    <button class="export-prompt-btn" onclick="exportAnnotationPrompt()" title="Generate prompt from annotations"><svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M5 3l1 2 2 1-2 1-1 2-1-2-2-1 2-1z"/><path d="M12 8l.75 1.5L14.25 10.25 12.75 11 12 12.5l-.75-1.5-1.5-.75 1.5-.75z"/></svg> Export Prompt</button>
  </div>
  <div class="export-wrap">
    <button onclick="toggleExport(event)">Export</button>
    <div class="export-menu" id="exportMenu">
      <button onclick="exportCopyHtml()"><span class="icon-char">&#x2398;</span> Copy as HTML</button>
      <button onclick="exportCopyMd()"><span class="icon-char">&#x270E;</span> Copy as Markdown</button>
      <div class="sep"></div>
      <button onclick="exportPdf()"><span class="icon-char">&#x2193;</span> Save as PDF</button>
      <button onclick="exportDocx()"><span class="icon-char">&#x2193;</span> Save as DOCX</button>
    </div>
  </div>
</div>
<div class="export-toast" id="exportToast"></div>
<div class="ai-typing-bar" id="aiTypingBar">
  <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M5 3l1 2 2 1-2 1-1 2-1-2-2-1 2-1z"/><path d="M12 8l.75 1.5L14.25 10.25 12.75 11 12 12.5l-.75-1.5-1.5-.75 1.5-.75z"/></svg>
  <span>Claude is editing</span>
  <div class="ai-typing-dots"><span></span><span></span><span></span></div>
</div>
<div id="annotationPromptModal">
  <div class="ann-modal">
    <div class="ann-modal-header">
      <span>Annotation Prompt</span>
      <button onclick="closeAnnotationModal()">&times;</button>
    </div>
    <textarea id="annotationPromptText"></textarea>
    <div class="ann-modal-footer">
      <button onclick="closeAnnotationModal()">Cancel</button>
      <button class="primary" onclick="copyAnnotationPrompt()">Copy to Clipboard</button>
    </div>
  </div>
</div>
<div class="container" id="container">
  <div class="pane editor-pane" id="editorPane">
    <textarea id="editor" spellcheck="false"></textarea>
  </div>
  <div class="pane preview-pane" id="previewPane">
    <div id="previewContent"></div>
    <canvas id="annotationCanvas"></canvas>
    <div id="annotationNotes"></div>
  </div>
</div>
<script>
  const editor = document.getElementById('editor');
  const previewEl = document.getElementById('previewPane');
  const previewContent = document.getElementById('previewContent');
  const saveBtn = document.getElementById('saveBtn');
  const statusEl = document.getElementById('status');
  const channelBtn = document.getElementById('channelBtn');
  const channelName = document.getElementById('channelName');
  const channelMenu = document.getElementById('channelMenu');

  let activeFile = null;
  let files = [];
  let dirty = false;
  let buffers = {};
  let pollTimer = null;

  marked.setOptions({ breaks: true, gfm: true });

  mermaid.initialize({ startOnLoad: false, theme: 'default', securityLevel: 'strict' });

  let mermaidCounter = 0;

  function basename(p) { return p.split('/').pop(); }
  function shortenPath(p) {
    const home = p.indexOf('/Users/');
    if (home >= 0) { const rest = p.substring(p.indexOf('/', home + 7) + 1); return '~/' + rest; }
    return p;
  }

  // --- MDX preprocessor ---
  function preprocessMdx(src) {
    const lines = src.split('\\n');
    const out = [];
    let inJsxBlock = null;
    let jsxBlockContent = [];
    let jsxBlockProps = '';

    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];
      const trimmed = line.trim();

      if (/^(import|export)\\s/.test(trimmed) && !trimmed.startsWith('export default')) {
        const highlighted = trimmed
          .replace(/^(import|export)/, '<span class="kw">$1</span>')
          .replace(/from\\s+/, '<span class="kw">from</span> ')
          .replace(/'([^']*)'/g, "'<span class=\\"str\\">$1</span>'")
          .replace(/"([^"]*)"/g, '"<span class=\\"str\\">$1</span>"');
        out.push('<div class="mdx-import">' + highlighted + '</div>');
        continue;
      }

      if (inJsxBlock === null) {
        const blockOpen = trimmed.match(/^<([A-Z][A-Za-z0-9.]*)([^>]*?)(?<!\\/)>\\s*$/);
        if (blockOpen) {
          inJsxBlock = blockOpen[1];
          jsxBlockProps = blockOpen[2].trim();
          jsxBlockContent = [];
          continue;
        }
      }

      if (inJsxBlock && trimmed === '</' + inJsxBlock + '>') {
        const inner = jsxBlockContent.join('\\n');
        let propsHtml = jsxBlockProps ? '<div class="mdx-component-props">' + jsxBlockProps.replace(/</g,'&lt;').replace(/>/g,'&gt;') + '</div>' : '';
        out.push('<div class="mdx-component"><span class="mdx-component-tag">&lt;' + inJsxBlock + '&gt;</span>' + propsHtml + marked.parse(inner) + '</div>');
        inJsxBlock = null;
        jsxBlockContent = [];
        jsxBlockProps = '';
        continue;
      }

      if (inJsxBlock !== null) {
        jsxBlockContent.push(line);
        continue;
      }

      const selfClose = trimmed.match(/^<([A-Z][A-Za-z0-9.]*)([^>]*?)\\/>\\s*$/);
      if (selfClose) {
        const tag = selfClose[1];
        const props = selfClose[2].trim();
        let propsHtml = props ? '<div class="mdx-component-props">' + props.replace(/</g,'&lt;').replace(/>/g,'&gt;') + '</div>' : '';
        out.push('<div class="mdx-component"><span class="mdx-component-tag">&lt;' + tag + ' /&gt;</span>' + propsHtml + '</div>');
        continue;
      }

      out.push(line);
    }

    if (inJsxBlock !== null) {
      out.push('<div class="mdx-component"><span class="mdx-component-tag">&lt;' + inJsxBlock + '&gt; (unclosed)</span>' + marked.parse(jsxBlockContent.join('\\n')) + '</div>');
    }
    return out;
  }

  function renderMdx(src) {
    const processed = preprocessMdx(src);
    let mdBuf = [];
    let html = '';
    for (const line of processed) {
      if (line.startsWith('<div class="mdx-')) {
        if (mdBuf.length) { html += marked.parse(mdBuf.join('\\n')); mdBuf = []; }
        html += line;
      } else {
        mdBuf.push(line);
      }
    }
    if (mdBuf.length) html += marked.parse(mdBuf.join('\\n'));
    return html;
  }

  async function render() {
    if (annotationMode) return;
    previewContent.innerHTML = renderMdx(editor.value);
    const codeBlocks = previewContent.querySelectorAll('code.language-mermaid');
    for (const block of codeBlocks) {
        const pre = block.parentElement;
        const container = document.createElement('div');
        container.className = 'mermaid-diagram';
        const id = 'mermaid-' + (mermaidCounter++);
        try {
            const { svg } = await mermaid.render(id, block.textContent);
            container.innerHTML = svg;
        } catch (e) {
            container.innerHTML = '<pre style="color: #EC3636; padding: 12px;">Mermaid error: ' + e.message + '</pre>';
        }
        pre.replaceWith(container);
    }
  }

  // --- Channel management ---
  function refreshFileList() {
    return fetch('/api/files').then(r => r.json()).then(data => {
      files = data.files;
      renderChannelMenu();
      return files;
    });
  }

  function renderChannelMenu() {
    channelMenu.innerHTML = '';
    if (files.length > 1) {
      const hdr = document.createElement('div');
      hdr.className = 'channel-menu-header';
      hdr.textContent = files.length + ' files open';
      channelMenu.appendChild(hdr);
    }
    files.forEach(fp => {
      const btn = document.createElement('button');
      btn.className = fp === activeFile ? 'active' : '';
      const isDirty = buffers[fp] && buffers[fp].dirty;
      btn.innerHTML = '<span class="ch-dot' + (isDirty ? ' unsaved' : '') + '"></span>'
        + '<span class="ch-name">' + basename(fp) + '</span>'
        + '<span class="ch-path">' + shortenPath(fp) + '</span>';
      btn.onclick = () => switchFile(fp);
      channelMenu.appendChild(btn);
    });
  }

  function switchFile(fp) {
    if (activeFile && activeFile !== fp) {
      buffers[activeFile] = { content: editor.value, dirty: dirty };
    }
    const prevFile = activeFile;
    activeFile = fp;
    if (prevFile !== fp) wsSendMsg({ type: 'switch_file', file: fp, prev: prevFile });
    channelName.textContent = basename(fp);
    channelMenu.classList.remove('open');
    document.title = 'Preview: ' + basename(fp);

    if (buffers[fp] && buffers[fp].content !== undefined) {
      editor.value = buffers[fp].content;
      dirty = buffers[fp].dirty || false;
      statusEl.textContent = dirty ? 'Unsaved changes' : '';
      saveBtn.classList.toggle('saved', false);
      saveBtn.textContent = 'Save';
      render();
    } else {
      fetch('/api/content?file=' + encodeURIComponent(fp))
        .then(r => r.text())
        .then(content => {
          buffers[fp] = { content: content, dirty: false };
          editor.value = content;
          dirty = false;
          statusEl.textContent = '';
          saveBtn.classList.remove('saved');
          saveBtn.textContent = 'Save';
          render();
        });
    }
    renderChannelMenu();
  }

  function toggleChannels(e) {
    e.stopPropagation();
    const isOpen = channelMenu.classList.toggle('open');
    channelBtn.classList.toggle('open', isOpen);
    document.getElementById('exportMenu').classList.remove('open');
    if (isOpen) refreshFileList();
  }

  function startPolling() {
    pollTimer = setInterval(() => {
      if (ws && ws.readyState === WebSocket.OPEN) return;
      refreshFileList().then(newFiles => {
        if (!activeFile && newFiles.length > 0) switchFile(newFiles[0]);
      });
    }, 5000);
  }

  // --- Init ---
  refreshFileList().then(fl => {
    if (fl.length > 0) switchFile(fl[fl.length - 1]);
    startPolling();
    connectWs();
    setInterval(() => {
      if (ws && ws.readyState === WebSocket.OPEN) wsSendMsg({ type: 'ping' });
    }, 30000);
  });

  editor.addEventListener('input', () => {
    if (suppressRemoteEdit) return;
    dirty = true;
    if (activeFile) buffers[activeFile] = { content: editor.value, dirty: true };
    statusEl.textContent = 'Unsaved changes';
    saveBtn.classList.remove('saved');
    saveBtn.textContent = 'Save';
    render();
    renderChannelMenu();
    if (editDebounceTimer) clearTimeout(editDebounceTimer);
    editDebounceTimer = setTimeout(() => {
      wsSendMsg({ type: 'edit', content: editor.value });
    }, 150);
  });

  editor.addEventListener('keydown', (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key === 's') {
      e.preventDefault();
      save();
    }
    if (e.key === 'Tab') {
      e.preventDefault();
      const start = editor.selectionStart;
      const end = editor.selectionEnd;
      editor.value = editor.value.substring(0, start) + '  ' + editor.value.substring(end);
      editor.selectionStart = editor.selectionEnd = start + 2;
      editor.dispatchEvent(new Event('input'));
    }
  });

  function save() {
    if (!activeFile) return;
    fetch('/api/save', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ file: activeFile, content: editor.value })
    }).then(r => {
      if (r.ok) {
        dirty = false;
        if (buffers[activeFile]) buffers[activeFile].dirty = false;
        statusEl.textContent = 'Saved';
        saveBtn.classList.add('saved');
        saveBtn.textContent = 'Saved';
        renderChannelMenu();
        setTimeout(() => { statusEl.textContent = ''; saveBtn.classList.remove('saved'); saveBtn.textContent = 'Save'; }, 2000);
      } else {
        statusEl.textContent = 'Save failed';
      }
    }).catch(() => { statusEl.textContent = 'Save failed'; });
  }

  function syncFromDisk() {
    if (!activeFile) return;
    const syncBtn = document.getElementById('syncBtn');
    syncBtn.classList.add('syncing');
    syncBtn.textContent = 'Syncing...';
    fetch('/api/content?file=' + encodeURIComponent(activeFile))
      .then(r => r.text())
      .then(content => {
        const changed = editor.value !== content;
        editor.value = content;
        buffers[activeFile] = { content: content, dirty: false };
        dirty = false;
        render();
        renderChannelMenu();
        syncBtn.classList.remove('syncing');
        syncBtn.classList.add('synced');
        syncBtn.textContent = changed ? 'Synced' : 'Up to date';
        statusEl.textContent = changed ? 'Loaded from disk' : 'Already current';
        saveBtn.classList.remove('saved');
        saveBtn.textContent = 'Save';
        setTimeout(() => {
          syncBtn.classList.remove('synced');
          syncBtn.textContent = 'Sync';
          statusEl.textContent = '';
        }, 2000);
      })
      .catch(() => {
        syncBtn.classList.remove('syncing');
        syncBtn.textContent = 'Sync';
        statusEl.textContent = 'Sync failed';
      });
  }

  function setMode(mode) {
    const ep = document.getElementById('editorPane');
    const pp = document.getElementById('previewPane');
    document.querySelectorAll('.mode-toggle button').forEach(b => b.classList.remove('active'));
    event.target.classList.add('active');
    if (mode === 'split') { ep.style.display = 'flex'; pp.style.display = 'block'; }
    else if (mode === 'edit') { ep.style.display = 'flex'; pp.style.display = 'none'; }
    else { ep.style.display = 'none'; pp.style.display = 'block'; }
  }

  window.addEventListener('beforeunload', (e) => {
    const anyDirty = Object.values(buffers).some(b => b.dirty);
    if (anyDirty) { e.preventDefault(); e.returnValue = ''; }
  });

  // --- Export ---
  function toggleExport(e) {
    e.stopPropagation();
    document.getElementById('exportMenu').classList.toggle('open');
    channelMenu.classList.remove('open');
  }
  document.addEventListener('click', () => {
    document.getElementById('exportMenu').classList.remove('open');
    channelMenu.classList.remove('open');
    channelBtn.classList.remove('open');
  });

  function toast(msg) {
    const t = document.getElementById('exportToast');
    t.textContent = msg;
    t.classList.add('visible');
    setTimeout(() => t.classList.remove('visible'), 2200);
  }

  function exportCopyHtml() {
    navigator.clipboard.writeText(previewContent.innerHTML).then(() => toast('HTML copied to clipboard'));
    document.getElementById('exportMenu').classList.remove('open');
  }

  function exportCopyMd() {
    navigator.clipboard.writeText(editor.value).then(() => toast('Markdown copied to clipboard'));
    document.getElementById('exportMenu').classList.remove('open');
  }

  function exportPdf() {
    document.getElementById('exportMenu').classList.remove('open');
    toast('Generating PDF...');
    fetch('/api/export/pdf', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ file: activeFile, content: editor.value })
    }).then(r => {
      if (!r.ok) return r.json().then(d => { throw new Error(d.error || 'PDF export failed'); });
      return r.blob();
    }).then(blob => {
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      const d = new Date();
      const dateStr = d.getFullYear() + '-' + String(d.getMonth()+1).padStart(2,'0') + '-' + String(d.getDate()).padStart(2,'0');
      a.href = url;
      a.download = 'blitzy-report-' + dateStr + '.pdf';
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);
      toast('PDF downloaded');
    }).catch(err => {
      toast('PDF failed: ' + err.message);
    });
  }

  function exportDocx() {
    document.getElementById('exportMenu').classList.remove('open');
    toast('Generating DOCX...');
    const previewHtml = previewContent.innerHTML;
    const docContent = `
      <html xmlns:o="urn:schemas-microsoft-com:office:office"
            xmlns:w="urn:schemas-microsoft-com:office:word"
            xmlns="http://www.w3.org/TR/REC-html40">
      <head>
        <meta charset="utf-8">
        <style>
          body { font-family: Calibri, Arial, sans-serif; font-size: 11pt; color: #333; line-height: 1.6; padding: 40px; }
          h1 { font-size: 22pt; color: #1A105F; border-bottom: 2px solid #D4CBFC; padding-bottom: 6px; }
          h2 { font-size: 17pt; color: #1A105F; border-bottom: 1px solid #D9D9D9; padding-bottom: 4px; }
          h3 { font-size: 13pt; color: #2D1C77; }
          code { font-family: Consolas, monospace; background: #F2F0FE; padding: 1px 4px; font-size: 10pt; color: #5B39F3; }
          pre { background: #1E1E2E; color: #CDD6F4; padding: 12px; border-radius: 4px; font-size: 9pt; }
          pre code { background: none; color: inherit; }
          table { border-collapse: collapse; width: 100%; margin: 12px 0; }
          th { background: #5B39F3; color: white; padding: 8px 10px; text-align: left; font-size: 10pt; }
          td { padding: 8px 10px; border-bottom: 1px solid #D9D9D9; font-size: 10pt; }
          tr:nth-child(even) td { background: #F2F0FE; }
          blockquote { border-left: 3px solid #5B39F3; padding: 8px 14px; background: #F2F0FE; margin: 12px 0; }
          a { color: #5B39F3; }
        </style>
      </head>
      <body>${previewHtml}</body>
      </html>`;
    const blob = new Blob([docContent], { type: 'application/vnd.ms-word;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    const dd = new Date();
    const ds = dd.getFullYear() + '-' + String(dd.getMonth()+1).padStart(2,'0') + '-' + String(dd.getDate()).padStart(2,'0');
    a.href = url;
    a.download = 'blitzy-report-' + ds + '.docx';
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
    setTimeout(() => toast('DOCX downloaded'), 500);
  }

  // ==================== ANNOTATION SYSTEM ====================

  let annotationMode = false;
  let annotationTool = 'freehand';
  let annotations = [];
  let isDrawing = false;
  let drawStart = null;
  let currentPath = [];
  let notes = [];
  let nextNoteId = 1;

  const annCanvas = document.getElementById('annotationCanvas');
  const annCtx = annCanvas.getContext('2d');
  let annColor = '#5B39F3';

  function toggleAnnotationMode() {
    annotationMode = !annotationMode;
    previewEl.classList.toggle('annotating', annotationMode);
    document.getElementById('annotationToolbar').classList.toggle('active', annotationMode);
    document.getElementById('annotateToggle').classList.toggle('on', annotationMode);
    if (annotationMode) {
      resizeAnnCanvas();
      setAnnotationTool('freehand');
    } else {
      render();
    }
  }

  function setAnnotationTool(tool) {
    annotationTool = tool;
    ['freehand','arrow','rect','circle','note'].forEach(t => {
      const el = document.getElementById('tool-' + t);
      if (el) el.classList.toggle('active', t === tool);
    });
    annCanvas.style.cursor = tool === 'note' ? 'copy' : 'crosshair';
  }

  function setAnnColor(color, el) {
    annColor = color;
    document.querySelectorAll('.ann-color-swatch').forEach(s => s.classList.remove('active'));
    if (el) el.classList.add('active');
  }

  function resizeAnnCanvas() {
    const w = previewEl.scrollWidth;
    const h = previewEl.scrollHeight;
    const dpr = window.devicePixelRatio || 1;
    annCanvas.width = w * dpr;
    annCanvas.height = h * dpr;
    annCanvas.style.width = w + 'px';
    annCanvas.style.height = h + 'px';
    annCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
    redrawAnnotations();
  }

  function getAnnPos(e) {
    const rect = annCanvas.getBoundingClientRect();
    return { x: e.clientX - rect.left, y: e.clientY - rect.top };
  }

  annCanvas.addEventListener('mousedown', (e) => {
    if (!annotationMode) return;
    if (annotationTool === 'note') { const p = getAnnPos(e); addStickyNote(p.x, p.y); return; }
    isDrawing = true;
    const p = getAnnPos(e);
    drawStart = p;
    currentPath = [p];
  });

  annCanvas.addEventListener('mousemove', (e) => {
    if (!isDrawing || !annotationMode) return;
    const p = getAnnPos(e);
    if (annotationTool === 'freehand') {
      currentPath.push(p);
      redrawAnnotations();
      drawFreehand(currentPath, annColor, 2.5, 0.7);
    } else {
      redrawAnnotations();
      annCtx.save(); annCtx.globalAlpha = 0.5;
      if (annotationTool === 'arrow') drawArrow(drawStart, p, annColor);
      else if (annotationTool === 'rect') drawRect(drawStart, p, annColor);
      else if (annotationTool === 'circle') drawEllipseShape(drawStart, p, annColor);
      annCtx.restore();
    }
  });

  annCanvas.addEventListener('mouseup', (e) => {
    if (!isDrawing || !annotationMode) return;
    isDrawing = false;
    const p = getAnnPos(e);
    let ann;
    if (annotationTool === 'freehand') {
      ann = { type: 'freehand', points: [...currentPath], color: annColor, width: 2.5 };
    } else if (annotationTool === 'arrow') {
      ann = { type: 'arrow', from: drawStart, to: p, color: annColor };
    } else if (annotationTool === 'rect') {
      ann = { type: 'rect', from: drawStart, to: p, color: annColor };
    } else if (annotationTool === 'circle') {
      ann = { type: 'circle', from: drawStart, to: p, color: annColor };
    }
    if (ann) annotations.push(ann);
    currentPath = [];
    drawStart = null;
    redrawAnnotations();
  });

  function redrawAnnotations() {
    annCtx.clearRect(0, 0, annCanvas.width / (window.devicePixelRatio||1), annCanvas.height / (window.devicePixelRatio||1));
    for (const a of annotations) {
      if (a.type === 'freehand') drawFreehand(a.points, a.color, a.width, 1.0);
      else if (a.type === 'arrow') drawArrow(a.from, a.to, a.color);
      else if (a.type === 'rect') drawRect(a.from, a.to, a.color);
      else if (a.type === 'circle') drawEllipseShape(a.from, a.to, a.color);
    }
  }

  function drawFreehand(pts, color, width, alpha) {
    if (pts.length < 2) return;
    annCtx.save();
    annCtx.globalAlpha = alpha;
    annCtx.strokeStyle = color;
    annCtx.lineWidth = width;
    annCtx.lineCap = 'round';
    annCtx.lineJoin = 'round';
    annCtx.beginPath();
    annCtx.moveTo(pts[0].x, pts[0].y);
    for (let i = 1; i < pts.length; i++) annCtx.lineTo(pts[i].x, pts[i].y);
    annCtx.stroke();
    annCtx.restore();
  }

  function drawArrow(from, to, color) {
    annCtx.save();
    annCtx.strokeStyle = color;
    annCtx.fillStyle = color;
    annCtx.lineWidth = 2.5;
    annCtx.lineCap = 'round';
    annCtx.beginPath();
    annCtx.moveTo(from.x, from.y);
    annCtx.lineTo(to.x, to.y);
    annCtx.stroke();
    const angle = Math.atan2(to.y - from.y, to.x - from.x);
    const hl = 14;
    annCtx.beginPath();
    annCtx.moveTo(to.x, to.y);
    annCtx.lineTo(to.x - hl * Math.cos(angle - 0.4), to.y - hl * Math.sin(angle - 0.4));
    annCtx.lineTo(to.x - hl * Math.cos(angle + 0.4), to.y - hl * Math.sin(angle + 0.4));
    annCtx.closePath();
    annCtx.fill();
    annCtx.restore();
  }

  function drawRect(from, to, color) {
    annCtx.save();
    annCtx.strokeStyle = color;
    annCtx.lineWidth = 2.5;
    annCtx.setLineDash([6, 3]);
    annCtx.strokeRect(from.x, from.y, to.x - from.x, to.y - from.y);
    annCtx.globalAlpha = 0.06;
    annCtx.fillStyle = color;
    annCtx.fillRect(from.x, from.y, to.x - from.x, to.y - from.y);
    annCtx.restore();
  }

  function drawEllipseShape(from, to, color) {
    const cx = (from.x + to.x) / 2, cy = (from.y + to.y) / 2;
    const rx = Math.abs(to.x - from.x) / 2, ry = Math.abs(to.y - from.y) / 2;
    annCtx.save();
    annCtx.strokeStyle = color;
    annCtx.lineWidth = 2.5;
    annCtx.beginPath();
    annCtx.ellipse(cx, cy, Math.max(rx, 1), Math.max(ry, 1), 0, 0, 2 * Math.PI);
    annCtx.stroke();
    annCtx.restore();
  }

  // --- Sticky Notes ---
  function addStickyNote(x, y) {
    const id = nextNoteId++;
    const note = { id, x, y, text: '' };
    notes.push(note);
    renderNoteEl(note);
  }

  function renderNoteEl(note) {
    const container = document.getElementById('annotationNotes');
    const div = document.createElement('div');
    div.className = 'annotation-note';
    div.style.left = note.x + 'px';
    div.style.top = note.y + 'px';
    div.setAttribute('data-note-id', note.id);
    div.innerHTML = '<button class="note-close" onclick="removeNote(' + note.id + ')">&times;</button>'
      + '<textarea placeholder="Add note..." oninput="updateNoteText(' + note.id + ', this.value)">' + (note.text || '') + '</textarea>';
    let dragOff = null;
    div.addEventListener('mousedown', (e) => {
      if (e.target.tagName === 'TEXTAREA' || e.target.tagName === 'BUTTON') return;
      e.preventDefault();
      dragOff = { x: e.clientX - div.offsetLeft, y: e.clientY - div.offsetTop };
      const onMove = (me) => {
        div.style.left = (me.clientX - dragOff.x) + 'px';
        div.style.top = (me.clientY - dragOff.y) + 'px';
        const n = notes.find(n => n.id === note.id);
        if (n) { n.x = me.clientX - dragOff.x; n.y = me.clientY - dragOff.y; }
      };
      const onUp = () => { document.removeEventListener('mousemove', onMove); document.removeEventListener('mouseup', onUp); };
      document.addEventListener('mousemove', onMove);
      document.addEventListener('mouseup', onUp);
    });
    container.appendChild(div);
    div.querySelector('textarea').focus();
  }

  function updateNoteText(id, text) {
    const n = notes.find(n => n.id === id);
    if (n) n.text = text;
  }

  function removeNote(id) {
    notes = notes.filter(n => n.id !== id);
    const el = document.querySelector('[data-note-id="' + id + '"]');
    if (el) el.remove();
  }

  function undoAnnotation() {
    if (annotations.length > 0) { annotations.pop(); redrawAnnotations(); }
    else if (notes.length > 0) { const last = notes.pop(); const el = document.querySelector('[data-note-id="' + last.id + '"]'); if (el) el.remove(); }
  }

  function clearAnnotations() {
    annotations = [];
    notes = [];
    document.getElementById('annotationNotes').innerHTML = '';
    redrawAnnotations();
  }

  // --- Resize handling ---
  window.addEventListener('resize', () => { if (annotationMode) resizeAnnCanvas(); });

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && annotationMode) toggleAnnotationMode();
    if (e.key === 'z' && (e.metaKey || e.ctrlKey) && annotationMode) { e.preventDefault(); undoAnnotation(); }
    if (annotationMode && !e.metaKey && !e.ctrlKey && !e.altKey && document.activeElement.tagName !== 'TEXTAREA' && document.activeElement.tagName !== 'INPUT') {
      const toolMap = { f: 'freehand', a: 'arrow', r: 'rect', c: 'circle', n: 'note' };
      const t = toolMap[e.key.toLowerCase()];
      if (t) { e.preventDefault(); setAnnotationTool(t); }
    }
  });

  // ==================== ANNOTATION-TO-PROMPT PIPELINE ====================

  function buildSectionMap(src) {
    const lines = src.split('\\n');
    const sections = [];
    let cur = { heading: '(document start)', startLine: 0, lines: [] };
    for (let i = 0; i < lines.length; i++) {
      const m = lines[i].match(/^(#{1,6})\\s+(.+)/);
      if (m) {
        cur.endLine = i - 1;
        sections.push(cur);
        cur = { heading: m[2].trim(), level: m[1].length, startLine: i, lines: [lines[i]] };
      } else {
        cur.lines.push(lines[i]);
      }
    }
    cur.endLine = lines.length - 1;
    sections.push(cur);
    return sections;
  }

  function findSectionAtY(yPos) {
    const headings = previewContent.querySelectorAll('h1, h2, h3, h4, h5, h6');
    const containerRect = previewContent.getBoundingClientRect();
    const scrollOff = previewEl.scrollTop;
    let best = '(document start)';
    for (const h of headings) {
      const hRect = h.getBoundingClientRect();
      const relY = hRect.top - containerRect.top + scrollOff;
      if (relY <= yPos) best = h.textContent.trim();
    }
    return best;
  }

  function getAnnBounds(a) {
    if (a.type === 'freehand') {
      const xs = a.points.map(p => p.x), ys = a.points.map(p => p.y);
      return { minX: Math.min(...xs), minY: Math.min(...ys), maxX: Math.max(...xs), maxY: Math.max(...ys) };
    }
    if (a.type === 'arrow' || a.type === 'rect' || a.type === 'circle') {
      return { minX: Math.min(a.from.x, a.to.x), minY: Math.min(a.from.y, a.to.y), maxX: Math.max(a.from.x, a.to.x), maxY: Math.max(a.from.y, a.to.y) };
    }
    return { minX: 0, minY: 0, maxX: 0, maxY: 0 };
  }

  function exportAnnotationPrompt() {
    if (annotations.length === 0 && notes.length === 0) { toast('No annotations to export'); return; }
    const src = editor.value;
    const sectionMap = buildSectionMap(src);
    const fname = activeFile ? basename(activeFile) : 'document';
    const grouped = {};

    for (const a of annotations) {
      const b = getAnnBounds(a);
      const midY = (b.minY + b.maxY) / 2;
      const sec = findSectionAtY(midY);
      if (!grouped[sec]) grouped[sec] = [];
      let desc = { freehand: 'Highlighted area (freehand mark)', arrow: 'Arrow pointing to content', rect: 'Boxed/highlighted region', circle: 'Circled content' }[a.type] || 'Annotation';
      grouped[sec].push(desc);
    }

    for (const n of notes) {
      if (!n.text.trim()) continue;
      const sec = findSectionAtY(n.y);
      if (!grouped[sec]) grouped[sec] = [];
      grouped[sec].push('Note: ' + n.text.trim());
    }

    let prompt = 'I\\'ve reviewed the document "' + fname + '" and have the following feedback based on my annotations:\\n\\n';

    for (const [heading, items] of Object.entries(grouped)) {
      const section = sectionMap.find(s => s.heading === heading);
      const content = section ? section.lines.join('\\n').trim() : '';
      prompt += '### Section: "' + heading + '"\\n';
      if (content) {
        const excerpt = content.length > 500 ? content.substring(0, 500) + '...' : content;
        prompt += '```markdown\\n' + excerpt + '\\n```\\n';
      }
      prompt += '\\nAnnotations:\\n';
      for (const item of items) prompt += '- ' + item + '\\n';
      prompt += '\\n';
    }

    prompt += '---\\nPlease address the annotations above by revising the relevant sections of the document.';

    document.getElementById('annotationPromptText').value = prompt;
    document.getElementById('annotationPromptModal').classList.add('open');
  }

  function closeAnnotationModal() {
    document.getElementById('annotationPromptModal').classList.remove('open');
  }

  function copyAnnotationPrompt() {
    const text = document.getElementById('annotationPromptText').value;
    navigator.clipboard.writeText(text).then(() => { closeAnnotationModal(); toast('Prompt copied to clipboard'); });
  }

  // ==================== REAL-TIME COLLABORATION ====================

  let ws = null;
  let wsReconnectDelay = 1000;
  let wsReconnectTimer = null;
  let myClientId = null;
  let myName = null;
  let myColor = null;
  let roomUsers = [];
  let editDebounceTimer = null;
  let suppressRemoteEdit = false;
  let aiTypingTimer = null;

  function connectWs() {
    if (ws) { try { ws.close(); } catch(e) {} ws = null; }
    updateWsDot('connecting');
    const url = 'ws://' + location.host + '/ws';
    console.log('[WS] Connecting to', url);
    try {
      ws = new WebSocket(url);
    } catch(e) {
      console.error('[WS] Constructor error:', e);
      updateWsDot('disconnected');
      return;
    }
    ws.onopen = () => {
      console.log('[WS] Connected');
      updateWsDot('connected');
      wsReconnectDelay = 1000;
      if (activeFile) wsSendMsg({ type: 'join', file: activeFile });
    };
    ws.onmessage = onWsMessage;
    ws.onclose = (e) => {
      console.log('[WS] Closed, code=' + e.code + ' reason=' + e.reason + ' clean=' + e.wasClean);
      updateWsDot('disconnected');
      ws = null;
      wsReconnectTimer = setTimeout(() => {
        wsReconnectDelay = Math.min(wsReconnectDelay * 2, 30000);
        connectWs();
      }, wsReconnectDelay);
    };
    ws.onerror = (e) => { console.error('[WS] Error:', e); };
  }

  function wsSendMsg(msg) {
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(msg));
  }

  function onWsMessage(event) {
    const msg = JSON.parse(event.data);
    switch (msg.type) {
      case 'welcome':
        myClientId = msg.client_id;
        myName = msg.name;
        myColor = msg.color;
        if (msg.content !== undefined && msg.content !== editor.value) {
          suppressRemoteEdit = true;
          editor.value = msg.content;
          if (activeFile) buffers[activeFile] = { content: msg.content, dirty: false };
          dirty = false;
          render();
          suppressRemoteEdit = false;
        }
        break;
      case 'edit':
        if (msg.author && msg.author.id === myClientId) break;
        handleRemoteEdit(msg);
        break;
      case 'ai_edit':
        handleAiEdit(msg);
        break;
      case 'presence_update':
        roomUsers = msg.users || [];
        renderPresence();
        break;
      case 'pong':
        break;
    }
  }

  function handleRemoteEdit(msg) {
    const cursorPos = editor.selectionStart;
    const oldLen = editor.value.length;
    suppressRemoteEdit = true;
    editor.value = msg.content;
    if (activeFile) buffers[activeFile] = { content: msg.content, dirty: false };
    const newLen = editor.value.length;
    const restored = Math.min(cursorPos + (newLen - oldLen), newLen);
    editor.selectionStart = editor.selectionEnd = Math.max(0, restored);
    suppressRemoteEdit = false;
    render();
  }

  function handleAiEdit(msg) {
    showAiTyping();
    if (!msg.chunks || msg.chunks.length === 0) {
      suppressRemoteEdit = true;
      editor.value = msg.content;
      if (activeFile) buffers[activeFile] = { content: msg.content, dirty: false };
      render();
      suppressRemoteEdit = false;
      setTimeout(hideAiTyping, 600);
      return;
    }
    const finalContent = msg.content;
    const oldContent = editor.value;
    let common = 0;
    while (common < oldContent.length && common < finalContent.length && oldContent[common] === finalContent[common]) common++;
    let typed = finalContent.substring(0, common);
    let ci = 0;
    suppressRemoteEdit = true;
    function typeChunk() {
      if (ci >= msg.chunks.length) {
        editor.value = finalContent;
        if (activeFile) buffers[activeFile] = { content: finalContent, dirty: false };
        suppressRemoteEdit = false;
        render();
        setTimeout(hideAiTyping, 600);
        return;
      }
      typed += msg.chunks[ci];
      editor.value = typed;
      editor.scrollTop = editor.scrollHeight;
      render();
      ci++;
      const delay = msg.chunks[ci - 1].trim().length < 5 ? 15 : 40;
      aiTypingTimer = setTimeout(typeChunk, delay);
    }
    typeChunk();
  }

  function showAiTyping() { document.getElementById('aiTypingBar').classList.add('visible'); }
  function hideAiTyping() {
    document.getElementById('aiTypingBar').classList.remove('visible');
    if (aiTypingTimer) { clearTimeout(aiTypingTimer); aiTypingTimer = null; }
  }

  function renderPresence() {
    const container = document.getElementById('collabPresence');
    container.innerHTML = '';
    for (const user of roomUsers) {
      if (user.id === myClientId) continue;
      const av = document.createElement('div');
      av.className = 'collab-avatar' + (user.is_ai ? ' ai-avatar' : '');
      av.style.background = user.color;
      const initials = user.name.split(' ').map(w => w[0]).join('').substring(0, 2).toUpperCase();
      av.innerHTML = initials + '<span class="avatar-tooltip">' + user.name + '</span>';
      container.appendChild(av);
    }
  }

  function updateWsDot(state) {
    const dot = document.getElementById('wsDot');
    dot.className = 'ws-dot ' + state;
    dot.title = state.charAt(0).toUpperCase() + state.slice(1);
  }
</script>
</body>
</html>"""

PDF_HTML_TEMPLATE = """<!DOCTYPE html>
<html><head><meta charset="utf-8">
<style>
  body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif; font-size: 11pt; color: #333; line-height: 1.7; padding: 48px 56px; max-width: 100%; }
  h1, h2, h3, h4 { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, sans-serif; color: #000; letter-spacing: -0.03em; line-height: 1.2; font-weight: 600; }
  h1 { font-size: 24pt; margin: 0.5em 0; padding-bottom: 0.3em; border-bottom: 2px solid #D4CBFC; }
  h2 { font-size: 18pt; margin: 0.7em 0; padding-bottom: 0.2em; border-bottom: 1px solid #D9D9D9; }
  h3 { font-size: 14pt; margin: 0.8em 0; }
  p { margin: 0.8em 0; }
  code { font-family: Menlo, Consolas, monospace; background: #F2F0FE; padding: 1px 5px; border-radius: 3px; font-size: 0.88em; color: #5B39F3; }
  pre { background: #1E1E2E; color: #CDD6F4; padding: 16px; border-radius: 6px; font-size: 9pt; overflow-x: auto; margin: 1em 0; }
  pre code { background: none; padding: 0; color: inherit; }
  table { border-collapse: collapse; width: 100%; margin: 1em 0; font-size: 10pt; }
  th:not([style*="background"]) { background: #5B39F3; color: white; font-weight: 600; padding: 8px 12px; text-align: left; text-transform: uppercase; letter-spacing: 0.04em; font-size: 9pt; }
  td:not([style*="background"]) { padding: 8px 12px; border-bottom: 1px solid #D9D9D9; }
  tr:not([style*="background"]):nth-child(even) td:not([style*="background"]) { background: #F2F0FE; }
  blockquote { border-left: 3px solid #5B39F3; padding: 10px 16px; margin: 1em 0; background: #F2F0FE; border-radius: 0 6px 6px 0; }
  ul, ol { padding-left: 1.5em; }
  li { margin: 0.3em 0; }
  a { color: #5B39F3; }
  strong { font-weight: 600; color: #000; }
  hr { break-after: page; visibility: hidden; height: 0; margin: 0; padding: 0; border: none; }
  h2, h3 { break-after: avoid; }
  table { break-inside: avoid; }
  tr { break-inside: avoid; }
  pre { break-inside: avoid; }
  blockquote { break-inside: avoid; }
  img { break-inside: avoid; }
  div[style*="display:flex"] { break-inside: avoid; }
  div[style*="box-shadow"] { break-inside: avoid; }
  div[style*="font-family:Arial"] { break-inside: avoid; }
  div[style*="margin-bottom:32px"] { break-inside: avoid; }
  .mermaid-diagram { margin: 1.2em 0; overflow-x: auto; }
  .mermaid-diagram svg { max-width: 100%; height: auto; }
  @page {
    margin: 60px 56px 80px 56px;
    @bottom-left { content: "Powered by Blitzy"; font-size: 8pt; color: #5B39F3; font-family: -apple-system, Helvetica, sans-serif; font-weight: 600; }
    @bottom-right { content: "Page " counter(page) " of " counter(pages); font-size: 8pt; color: #999; font-family: -apple-system, Helvetica, sans-serif; }
  }
  body { margin: 0; }
</style>
<script src="https://cdn.jsdelivr.net/npm/mermaid/dist/mermaid.min.js"></script>
</head><body>CONTENT_PLACEHOLDER
<script>
(function() {
  mermaid.initialize({ startOnLoad: false, theme: 'default', securityLevel: 'strict' });
  var blocks = document.querySelectorAll('code.language-mermaid');
  var promises = [];
  blocks.forEach(function(block, i) {
    var pre = block.parentElement;
    var container = document.createElement('div');
    container.className = 'mermaid-diagram';
    var id = 'mermaid-pdf-' + i;
    promises.push(
      mermaid.render(id, block.textContent).then(function(result) {
        container.innerHTML = result.svg;
        pre.replaceWith(container);
      }).catch(function(e) {
        container.innerHTML = '<pre style="color:#EC3636;padding:12px;">Mermaid error: ' + e.message + '</pre>';
        pre.replaceWith(container);
      })
    );
  });
  Promise.all(promises).then(function() {
    document.body.setAttribute('data-mermaid-ready', 'true');
  });
})();
</script>
</body></html>"""

def find_chrome():
    candidates = [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        shutil.which("google-chrome"),
        shutil.which("google-chrome-stable"),
        shutil.which("chromium"),
        shutil.which("chromium-browser"),
    ]
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return None

def export_pdf(md_content, source_path=""):
    chrome = find_chrome()
    pandoc = shutil.which("pandoc")

    if chrome:
        return export_pdf_chrome(md_content, chrome)
    elif pandoc:
        return export_pdf_pandoc(md_content, pandoc, source_path)
    return None

def _preprocess_md_for_lists(md_text):
    """Ensure blank lines before list blocks and normalize 2-space nesting to 4-space."""
    import re
    lines = md_text.split('\n')
    result = []
    for i, line in enumerate(lines):
        if i > 0 and re.match(r'^(\s*[-*+]|\s*\d+\.)\s', line):
            prev = lines[i - 1].strip()
            if prev and not re.match(r'^(\s*[-*+]|\s*\d+\.)\s', lines[i - 1]):
                result.append('')
        m = re.match(r'^( +)([-*+]|\d+\.)\s', line)
        if m:
            spaces = len(m.group(1))
            indent_level = spaces // 2
            line = '    ' * indent_level + line.lstrip()
        result.append(line)
    return '\n'.join(result)

def _extract_mermaid_blocks(md_text):
    """Pull ```mermaid blocks out before markdown processing, return (modified_md, list_of_blocks)."""
    import re
    blocks = []
    def replacer(m):
        blocks.append(m.group(1))
        return f'<!-- MERMAID_PLACEHOLDER_{len(blocks) - 1} -->'
    modified = re.sub(r'```mermaid\s*\n(.*?)```', replacer, md_text, flags=re.DOTALL)
    return modified, blocks

def _reinject_mermaid_blocks(html, blocks):
    """Replace placeholders with proper <pre><code class="language-mermaid"> elements."""
    import html as html_mod
    for i, block in enumerate(blocks):
        placeholder = f'<!-- MERMAID_PLACEHOLDER_{i} -->'
        replacement = f'<pre><code class="language-mermaid">{html_mod.escape(block)}</code></pre>'
        html = html.replace(placeholder, replacement)
    return html

def export_pdf_chrome(md_content, chrome_path):
    try:
        import markdown
        preprocessed = _preprocess_md_for_lists(md_content)
        preprocessed, mermaid_blocks = _extract_mermaid_blocks(preprocessed)
        html_body = markdown.markdown(preprocessed, extensions=["tables", "fenced_code", "codehilite"])
        html_body = _reinject_mermaid_blocks(html_body, mermaid_blocks)
    except ImportError:
        html_body = _basic_md_to_html(md_content)

    full_html = PDF_HTML_TEMPLATE.replace("CONTENT_PLACEHOLDER", html_body)

    import threading
    temp_port = find_free_port()

    class TempHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(full_html.encode())
        def log_message(self, *args):
            pass

    temp_server = http.server.HTTPServer(("127.0.0.1", temp_port), TempHandler)
    serve_thread = threading.Thread(target=temp_server.serve_forever, daemon=True)
    serve_thread.start()

    pdf_fd = tempfile.NamedTemporaryFile(suffix=".pdf", delete=False)
    pdf_path = pdf_fd.name
    pdf_fd.close()
    try:
        subprocess.run(
            [chrome_path, "--headless=new", "--disable-gpu", "--no-sandbox",
             "--run-all-compositor-stages-before-draw",
             "--virtual-time-budget=10000",
             "--print-to-pdf=" + pdf_path,
             "--no-pdf-header-footer",
             f"http://127.0.0.1:{temp_port}/"],
            capture_output=True, timeout=30,
        )
        if os.path.isfile(pdf_path):
            with open(pdf_path, "rb") as f:
                return f.read()
    except Exception:
        pass
    finally:
        try: os.remove(pdf_path)
        except: pass
        temp_server.shutdown()
    return None

def export_pdf_pandoc(md_content, pandoc_path, source_path=""):
    with tempfile.NamedTemporaryFile(suffix=".md", mode="w", delete=False, encoding="utf-8") as mf:
        mf.write(md_content)
        md_path = mf.name

    pdf_path = md_path.replace(".md", ".pdf")
    try:
        subprocess.run(
            [pandoc_path, md_path, "-o", pdf_path,
             "--pdf-engine=xelatex",
             "-V", "geometry:margin=1in",
             "-V", "mainfont:Helvetica",
             "-V", "monofont:Menlo"],
            capture_output=True, timeout=60,
        )
        if os.path.isfile(pdf_path):
            with open(pdf_path, "rb") as f:
                return f.read()
    except Exception:
        pass
    finally:
        for p in [md_path, pdf_path]:
            try: os.remove(p)
            except: pass
    return None

def _basic_md_to_html(md_text):
    """Minimal markdown to HTML when the markdown library isn't installed."""
    import re
    html = md_text
    html = re.sub(r'^### (.+)$', r'<h3>\1</h3>', html, flags=re.MULTILINE)
    html = re.sub(r'^## (.+)$', r'<h2>\1</h2>', html, flags=re.MULTILINE)
    html = re.sub(r'^# (.+)$', r'<h1>\1</h1>', html, flags=re.MULTILINE)
    html = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', html)
    html = re.sub(r'`([^`]+)`', r'<code>\1</code>', html)
    html = re.sub(r'^- (.+)$', r'<li>\1</li>', html, flags=re.MULTILINE)
    html = re.sub(r'((?:<li>.*</li>\n?)+)', r'<ul>\1</ul>', html)
    html = re.sub(r'\n\n', '</p><p>', html)
    html = '<p>' + html + '</p>'
    return html


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        pass

    def handle_websocket(self):
        import traceback as _tb
        try:
            self._do_websocket()
        except Exception as _e:
            print(f"WS CRASH: {_e}", file=sys.stderr, flush=True)
            _tb.print_exc(file=sys.stderr)

    def _do_websocket(self):
        print(f"WS: upgrade request from {self.client_address}, path={self.path}", file=sys.stderr, flush=True)
        key = self.headers.get("Sec-WebSocket-Key", "")
        if not key:
            print("WS: no key!", file=sys.stderr, flush=True)
            self.send_error(400)
            return
        self.close_connection = True
        accept = base64.b64encode(hashlib.sha1((key + WS_MAGIC).encode()).digest()).decode()
        self.send_response(101, "Switching Protocols")
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept)
        self.end_headers()
        self.wfile.flush()
        print("WS: handshake flushed", file=sys.stderr, flush=True)
        sock = self.request
        sock.settimeout(60)
        rfile = self.rfile
        cid = None
        current_file = None
        send_lock = None
        buf = b""
        try:
            while True:
                try:
                    data = rfile.read1(4096)
                except (socket.timeout, OSError):
                    continue
                if not data:
                    break
                buf += data
                while buf:
                    opcode, payload, consumed = ws_decode_frame(buf)
                    if opcode is None:
                        break
                    buf = buf[consumed:]
                    if opcode == 0x08:
                        try:
                            sock.sendall(ws_encode_frame(0x08, b""))
                        except Exception:
                            pass
                        return
                    if opcode == 0x09:
                        try:
                            sock.sendall(ws_encode_frame(0x0A, payload))
                        except Exception:
                            pass
                        continue
                    if opcode != 0x01:
                        continue
                    try:
                        msg = json.loads(payload.decode("utf-8"))
                    except Exception:
                        continue
                    msg_type = msg.get("type")
                    if msg_type == "join":
                        fp = msg.get("file", "")
                        if not fp:
                            continue
                        if current_file and cid:
                            unregister_client(current_file, cid)
                        current_file = fp
                        cid, name, color, send_lock = register_client(fp, sock)
                        with collab_lock:
                            room = get_room(fp)
                            content = room["content"]
                            version = room["version"]
                            presence = get_presence_locked(fp)
                        ws_send(sock, send_lock, {"type": "welcome", "client_id": cid, "name": name, "color": color, "content": content, "version": version})
                        broadcast_to_room(fp, {"type": "presence_update", "users": presence})
                    elif msg_type == "edit" and current_file and cid:
                        content = msg.get("content", "")
                        with collab_lock:
                            room = get_room(current_file)
                            room["version"] += 1
                            room["content"] = content
                            version = room["version"]
                            client = room["clients"].get(cid)
                            author = {"id": cid, "name": client["name"] if client else "Unknown", "color": client["color"] if client else "#999"}
                        broadcast_to_room(current_file, {"type": "edit", "content": content, "version": version, "author": author}, exclude_cid=cid)
                    elif msg_type == "switch_file" and cid:
                        new_file = msg.get("file", "")
                        prev = msg.get("prev", current_file)
                        if prev and cid:
                            unregister_client(prev, cid)
                        if new_file:
                            current_file = new_file
                            cid, name, color, send_lock = register_client(new_file, sock)
                            with collab_lock:
                                room = get_room(new_file)
                                content = room["content"]
                                version = room["version"]
                                presence = get_presence_locked(new_file)
                            ws_send(sock, send_lock, {"type": "welcome", "client_id": cid, "name": name, "color": color, "content": content, "version": version})
                            broadcast_to_room(new_file, {"type": "presence_update", "users": presence})
                    elif msg_type == "ping":
                        if send_lock:
                            ws_send(sock, send_lock, {"type": "pong"})
        except (ConnectionResetError, BrokenPipeError, OSError):
            pass
        finally:
            if current_file and cid:
                unregister_client(current_file, cid)

    def do_GET(self):
        if self.headers.get("Upgrade", "").lower() == "websocket":
            self.handle_websocket()
            return

        parsed = urllib.parse.urlparse(self.path)
        params = urllib.parse.parse_qs(parsed.query)

        if parsed.path == "/api/files":
            body = json.dumps({"files": FILES}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        elif parsed.path == "/api/content":
            fp = params.get("file", [FILES[-1] if FILES else ""])[0]
            if not fp or not os.path.isfile(fp):
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            with open(fp, "r") as f:
                body = f.read().encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        else:
            body = HTML_PAGE.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length)) if length > 0 else {}

        if parsed.path == "/api/save":
            fp = body.get("file", FILES[-1] if FILES else "")
            content = body.get("content", "")
            if fp and os.path.isfile(fp):
                with open(fp, "w") as f:
                    f.write(content)
                with collab_lock:
                    room = get_room(fp)
                    old_content = room["content"]
                    room["version"] += 1
                    room["content"] = content
                    version = room["version"]
                chunks = compute_ai_chunks(old_content, content)
                broadcast_to_room(fp, {
                    "type": "ai_edit",
                    "content": content,
                    "version": version,
                    "author": {"id": "claude-ai", "name": "Claude AI", "color": "#94FAD5", "is_ai": True},
                    "chunks": chunks,
                })
                resp_body = b'{"ok":true}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp_body)))
                self.end_headers()
                self.wfile.write(resp_body)
            else:
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()

        elif parsed.path == "/api/add":
            fp = body.get("file", "")
            if fp and os.path.isfile(fp) and fp not in FILES:
                FILES.append(fp)
                save_server_info(PORT, FILES)
            resp_body = json.dumps({"ok": True, "files": FILES}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp_body)))
            self.end_headers()
            self.wfile.write(resp_body)

        elif parsed.path == "/api/export/pdf":
            fp = body.get("file", "")
            md_content = body.get("content", "")
            if not md_content and fp and os.path.isfile(fp):
                with open(fp, "r") as f:
                    md_content = f.read()
            if not md_content:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": "No content to export"}).encode())
                return

            pdf_bytes = export_pdf(md_content, fp)
            if pdf_bytes:
                self.send_response(200)
                self.send_header("Content-Type", "application/pdf")
                self.send_header("Content-Length", str(len(pdf_bytes)))
                self.end_headers()
                self.wfile.write(pdf_bytes)
            else:
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": "PDF generation failed. Install Chrome or pandoc."}).encode())

        else:
            self.send_response(404)
            self.end_headers()

class ThreadedHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

def shutdown(_sig, _frame):
    with collab_lock:
        for fp, room in collab_rooms.items():
            for cid, client in room["clients"].items():
                try:
                    client["socket"].sendall(ws_encode_frame(0x08, b""))
                except Exception:
                    pass
    cleanup_pid_file()
    sys.exit(0)

signal.signal(signal.SIGINT, shutdown)
signal.signal(signal.SIGTERM, shutdown)

save_server_info(PORT, FILES)
server = ThreadedHTTPServer(("127.0.0.1", PORT), Handler)
print(f"http://127.0.0.1:{PORT}")
sys.stdout.flush()
try:
    server.serve_forever()
finally:
    cleanup_pid_file()
