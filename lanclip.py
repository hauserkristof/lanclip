#!/usr/bin/env python3
"""lanclip: a tiny shared clipboard for two computers on the same network.

Run:  python3 lanclip.py [port]
Open the printed URL (it contains a random token) on both machines.
Text snippets and files live in memory / a temp folder until the server stops.
"""
import json
import secrets
import socket
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
TOKEN = secrets.token_urlsafe(8)
MAX_BODY = 200 * 1024 * 1024  # 200 MB per request
FILES_DIR = Path(tempfile.mkdtemp(prefix="lanclip-"))

_lock = threading.Lock()
_items: list[dict] = []  # newest first; never mutated in place, replaced on write
_next_id = 1


def add_item(item: dict) -> None:
    global _items, _next_id
    with _lock:
        _items = [{**item, "id": _next_id, "ts": time.strftime("%H:%M:%S")}] + _items
        _next_id += 1


def lan_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


PAGE = """<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>lanclip</title><style>
body{font:15px system-ui,sans-serif;max-width:900px;margin:20px auto;padding:0 12px;background:#f6f6f4;color:#222}
textarea{width:100%;box-sizing:border-box;height:140px;font:13px ui-monospace,Consolas,monospace;padding:8px}
button{font:inherit;padding:6px 14px;cursor:pointer}
.row{display:flex;gap:8px;align-items:center;margin:8px 0;flex-wrap:wrap}
.item{background:#fff;border:1px solid #ddd;border-radius:6px;margin:10px 0;padding:8px}
.meta{display:flex;justify-content:space-between;color:#777;font-size:12px;margin-bottom:4px}
pre{margin:0;white-space:pre-wrap;word-break:break-word;font:13px ui-monospace,Consolas,monospace;max-height:320px;overflow:auto}
#status{color:#777;font-size:12px}
</style></head><body>
<h2>lanclip</h2>
<textarea id="t" placeholder="Paste here, then Send (Ctrl/Cmd+Enter)"></textarea>
<div class="row"><button onclick="send()">Send</button>
<input type="file" id="f" multiple><button onclick="upload()">Upload file(s)</button>
<span id="status"></span></div>
<div id="list"></div>
<script>
const TOKEN=__TOKEN__;
const q='token='+encodeURIComponent(TOKEN);
let last='';
function esc(s){const d=document.createElement('div');d.textContent=s;return d.innerHTML}
function copyText(s){
  if(navigator.clipboard&&window.isSecureContext){navigator.clipboard.writeText(s);return}
  const a=document.createElement('textarea');a.value=s;document.body.appendChild(a);
  a.select();document.execCommand('copy');a.remove();
}
async function refresh(){
  try{
    const r=await fetch('/api/items?'+q);const items=await r.json();
    const sig=JSON.stringify(items.map(i=>i.id));if(sig===last)return;last=sig;
    document.getElementById('list').innerHTML=items.map(i=>i.kind==='text'
      ?`<div class="item"><div class="meta"><span>${i.ts} · ${esc(i.from)}</span>
         <button data-id="${i.id}">Copy</button></div><pre>${esc(i.text)}</pre></div>`
      :`<div class="item"><div class="meta"><span>${i.ts} · ${esc(i.from)}</span></div>
         📎 <a href="/files/${encodeURIComponent(i.name)}?${q}" download>${esc(i.name)}</a> (${i.size} bytes)</div>`).join('');
    document.querySelectorAll('button[data-id]').forEach(b=>b.onclick=()=>{
      const it=items.find(x=>x.id==b.dataset.id);copyText(it.text);b.textContent='Copied';
      setTimeout(()=>b.textContent='Copy',1200)});
    document.getElementById('status').textContent='';
  }catch(e){document.getElementById('status').textContent='offline: '+e}
}
async function send(){
  const t=document.getElementById('t');if(!t.value)return;
  const r=await fetch('/api/text?'+q,{method:'POST',body:t.value});
  if(r.ok){t.value='';last='';refresh()}else alert('Send failed: '+r.status);
}
async function upload(){
  for(const file of document.getElementById('f').files){
    const r=await fetch('/api/file?'+q+'&name='+encodeURIComponent(file.name),{method:'POST',body:file});
    if(!r.ok)alert('Upload failed: '+file.name);
  }
  document.getElementById('f').value='';last='';refresh();
}
document.getElementById('t').addEventListener('keydown',e=>{if(e.key==='Enter'&&(e.ctrlKey||e.metaKey))send()});
refresh();setInterval(refresh,1500);
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # quieter log
        sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))

    def _authorized(self) -> bool:
        token = parse_qs(urlparse(self.path).query).get("token", [""])[0]
        if secrets.compare_digest(token, TOKEN):
            return True
        self._send(403, b"forbidden: open the URL with ?token=...", "text/plain")
        return False

    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> bytes | None:
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            self._send(413, b"too large", "text/plain")
            return None
        return self.rfile.read(length)

    def _from(self) -> str:
        ua = self.headers.get("User-Agent", "")
        os_name = "Windows" if "Windows" in ua else "Mac" if "Macintosh" in ua else "other"
        return f"{os_name} {self.client_address[0]}"

    def do_GET(self):
        if not self._authorized():
            return
        path = urlparse(self.path).path
        if path == "/":
            page = PAGE.replace("__TOKEN__", json.dumps(TOKEN)).encode()
            self._send(200, page, "text/html; charset=utf-8")
        elif path == "/api/items":
            with _lock:
                snapshot = list(_items)
            self._send(200, json.dumps(snapshot).encode(), "application/json")
        elif path.startswith("/files/"):
            name = Path(unquote(path[len("/files/"):])).name
            f = FILES_DIR / name
            if not name or not f.is_file():
                self._send(404, b"not found", "text/plain")
                return
            self._send(200, f.read_bytes(), "application/octet-stream",
                       {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})
        else:
            self._send(404, b"not found", "text/plain")

    def do_POST(self):
        if not self._authorized():
            return
        url = urlparse(self.path)
        body = self._body()
        if body is None:
            return
        if url.path == "/api/text":
            text = body.decode("utf-8", errors="replace")
            if text.strip():
                add_item({"kind": "text", "text": text, "from": self._from()})
            self._send(204, b"", "text/plain")
        elif url.path == "/api/file":
            raw = parse_qs(url.query).get("name", ["file"])[0]
            name = Path(raw).name or "file"
            target = FILES_DIR / name
            stem, suffix, n = target.stem, target.suffix, 1
            while target.exists():
                target = FILES_DIR / f"{stem}-{n}{suffix}"
                n += 1
            target.write_bytes(body)
            add_item({"kind": "file", "name": target.name, "size": len(body), "from": self._from()})
            self._send(204, b"", "text/plain")
        else:
            self._send(404, b"not found", "text/plain")


if __name__ == "__main__":
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"lanclip running. Open on both computers:\n  http://{lan_ip()}:{PORT}/?token={TOKEN}", flush=True)
    print(f"  (this Mac: http://localhost:{PORT}/?token={TOKEN})", flush=True)
    print(f"  files stored in {FILES_DIR}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
