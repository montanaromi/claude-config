#!/usr/bin/env python3
"""Multi-file markdown preview server with live editing and channel switching."""

import http.server
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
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
  @media print { html, body { height: auto !important; overflow: visible !important; } .toolbar { display: none !important; } .export-toast { display: none !important; } .container { display: block !important; height: auto !important; overflow: visible !important; } .editor-pane { display: none !important; } .pane { overflow: visible !important; height: auto !important; flex: none !important; } .preview-pane { padding: 40px 60px !important; overflow: visible !important; height: auto !important; } .preview-pane pre { white-space: pre-wrap !important; word-wrap: break-word !important; } .preview-pane table { page-break-inside: auto; } .preview-pane tr { page-break-inside: avoid; } .preview-pane h1, .preview-pane h2, .preview-pane h3 { page-break-after: avoid; } .preview-pane pre, .preview-pane blockquote { page-break-inside: avoid; } }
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
  <div class="mode-toggle">
    <button class="active" onclick="setMode('split')">Split</button>
    <button onclick="setMode('edit')">Edit</button>
    <button onclick="setMode('preview')">Preview</button>
  </div>
  <button class="sync-btn" id="syncBtn" onclick="syncFromDisk()" title="Reload file from disk">Sync</button>
  <button class="save-btn" id="saveBtn" onclick="save()">Save</button>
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
<div class="container" id="container">
  <div class="pane editor-pane" id="editorPane">
    <textarea id="editor" spellcheck="false"></textarea>
  </div>
  <div class="pane preview-pane" id="previewPane"></div>
</div>
<script>
  const editor = document.getElementById('editor');
  const previewEl = document.getElementById('previewPane');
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

  mermaid.initialize({ startOnLoad: false, theme: 'default', securityLevel: 'loose' });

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
    previewEl.innerHTML = renderMdx(editor.value);
    const codeBlocks = previewEl.querySelectorAll('code.language-mermaid');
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
    activeFile = fp;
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

  // Poll for new files added by other /preview invocations
  function startPolling() {
    pollTimer = setInterval(() => {
      refreshFileList().then(newFiles => {
        if (!activeFile && newFiles.length > 0) switchFile(newFiles[0]);
      });
    }, 2000);
  }

  // --- Init ---
  refreshFileList().then(fl => {
    if (fl.length > 0) switchFile(fl[fl.length - 1]);
    startPolling();
  });

  editor.addEventListener('input', () => {
    dirty = true;
    if (activeFile) buffers[activeFile] = { content: editor.value, dirty: true };
    statusEl.textContent = 'Unsaved changes';
    saveBtn.classList.remove('saved');
    saveBtn.textContent = 'Save';
    render();
    renderChannelMenu();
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
    navigator.clipboard.writeText(previewEl.innerHTML).then(() => toast('HTML copied to clipboard'));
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
    const previewHtml = previewEl.innerHTML;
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
  th { background: #5B39F3; color: white; font-weight: 600; padding: 8px 12px; text-align: left; text-transform: uppercase; letter-spacing: 0.04em; font-size: 9pt; }
  td { padding: 8px 12px; border-bottom: 1px solid #D9D9D9; }
  tr:nth-child(even) td { background: #F2F0FE; }
  blockquote { border-left: 3px solid #5B39F3; padding: 10px 16px; margin: 1em 0; background: #F2F0FE; border-radius: 0 6px 6px 0; }
  ul, ol { padding-left: 1.5em; }
  li { margin: 0.3em 0; }
  a { color: #5B39F3; }
  hr { border: none; border-top: 2px solid #D4CBFC; margin: 1.5em 0; }
  strong { font-weight: 600; color: #000; }
  h1 { page-break-before: always; }
  h1:first-child { page-break-before: avoid; }
  h2 { page-break-before: always; }
  h1 + h2 { page-break-before: avoid; }
  h1, h2, h3 { page-break-after: avoid; }
  table { page-break-inside: avoid; }
  tr { page-break-inside: avoid; }
  pre { page-break-inside: avoid; }
  blockquote { page-break-inside: avoid; }
  ul, ol { page-break-inside: avoid; }
  img { page-break-inside: avoid; }
  @page {
    margin: 60px 56px 80px 56px;
    @bottom-left { content: "Powered by Blitzy"; font-size: 8pt; color: #5B39F3; font-family: -apple-system, Helvetica, sans-serif; font-weight: 600; }
    @bottom-right { content: "Page " counter(page) " of " counter(pages); font-size: 8pt; color: #999; font-family: -apple-system, Helvetica, sans-serif; }
  }
  body { margin: 0; }
</style>
</head><body>CONTENT_PLACEHOLDER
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

def export_pdf_chrome(md_content, chrome_path):
    try:
        import markdown
        preprocessed = _preprocess_md_for_lists(md_content)
        html_body = markdown.markdown(preprocessed, extensions=["tables", "fenced_code", "codehilite"])
    except ImportError:
        html_body = _basic_md_to_html(md_content)

    full_html = PDF_HTML_TEMPLATE.replace("CONTENT_PLACEHOLDER", html_body)

    # Spin up a throwaway HTTP server on a random port to serve the HTML to Chrome
    # (main server is single-threaded, can't serve while handling the PDF request)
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
    t = threading.Thread(target=temp_server.handle_request, daemon=True)
    t.start()

    pdf_path = tempfile.mktemp(suffix=".pdf")
    try:
        subprocess.run(
            [chrome_path, "--headless=new", "--disable-gpu", "--no-sandbox",
             "--run-all-compositor-stages-before-draw",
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
        temp_server.server_close()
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
    def log_message(self, format, *args):
        pass

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        params = urllib.parse.parse_qs(parsed.query)

        if parsed.path == "/api/files":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(json.dumps({"files": FILES}).encode())

        elif parsed.path == "/api/content":
            fp = params.get("file", [FILES[-1] if FILES else ""])[0]
            if not fp or not os.path.isfile(fp):
                self.send_response(404)
                self.end_headers()
                return
            with open(fp, "r") as f:
                content = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(content.encode())

        else:
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(HTML_PAGE.encode())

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
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"ok":true}')
            else:
                self.send_response(404)
                self.end_headers()

        elif parsed.path == "/api/add":
            fp = body.get("file", "")
            if fp and os.path.isfile(fp) and fp not in FILES:
                FILES.append(fp)
                save_server_info(PORT, FILES)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(json.dumps({"ok": True, "files": FILES}).encode())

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

def shutdown(_sig, _frame):
    cleanup_pid_file()
    sys.exit(0)

signal.signal(signal.SIGINT, shutdown)
signal.signal(signal.SIGTERM, shutdown)

save_server_info(PORT, FILES)
server = http.server.HTTPServer(("127.0.0.1", PORT), Handler)
print(f"http://127.0.0.1:{PORT}")
sys.stdout.flush()
try:
    server.serve_forever()
finally:
    cleanup_pid_file()
