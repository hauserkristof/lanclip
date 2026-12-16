#!/usr/bin/env python3
"""lanclip: a tiny shared clipboard for two computers on the same network.

Run:  python3 lanclip.py [port]
Open the printed URL (it contains a random token) on both machines, or open
http://<LAN-IP>:<port>/ without a token on the other machine and accept it from
the page on this machine (http://localhost:<port>/ needs no token).
Text snippets and files live in memory / a temp folder until the server stops.
"""
import json
import secrets
import socket
import sys
import tempfile
import threading
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

TOKEN = secrets.token_urlsafe(8)
MAX_BODY = 200 * 1024 * 1024  # 200 MB per request
FILES_DIR = Path(tempfile.mkdtemp(prefix="lanclip-"))
JOIN_TTL = 300  # seconds a join request waits for approval
MAX_PENDING = 20
JOIN_COOKIE = "lanclip_join"
LOCAL_NAMES = {"localhost", "127.0.0.1", "::1"}

_lock = threading.Lock()
_items: list[dict] = []  # newest first; never mutated in place, replaced on write
_next_id = 1


def add_item(item: dict) -> None:
    global _items, _next_id
    with _lock:
        _items = [{**item, "id": _next_id, "ts": time.strftime("%H:%M:%S")}] + _items
        _next_id += 1


_joins: dict[str, dict] = {}  # join id -> request; replaced on write, never mutated


def _live_joins(now: float) -> dict[str, dict]:
    return {k: j for k, j in _joins.items() if now - j["created"] < JOIN_TTL}


def create_join(origin: str) -> dict | None:
    """Register a device asking to connect without a token. None if too many are waiting."""
    global _joins
    now = time.time()
    with _lock:
        live = _live_joins(now)
        if sum(j["status"] == "pending" for j in live.values()) >= MAX_PENDING:
            _joins = live
            return None
        join = {"id": secrets.token_urlsafe(16), "code": f"{secrets.randbelow(1000):03d}",
                "from": origin, "ts": time.strftime("%H:%M:%S"), "created": now, "status": "pending"}
        _joins = {**live, join["id"]: join}
        return join


def get_join(join_id: str) -> dict | None:
    with _lock:
        return _live_joins(time.time()).get(join_id)


def decide_join(join_id: str, accept: bool) -> bool:
    global _joins
    with _lock:
        live = _live_joins(time.time())
        join = live.get(join_id)
        if not join or join["status"] != "pending":
            return False
        _joins = {**live, join_id: {**join, "status": "accepted" if accept else "denied"}}
        return True


def pop_join(join_id: str) -> None:
    global _joins
    with _lock:
        _joins = {k: j for k, j in _joins.items() if k != join_id}


def pending_joins() -> list[dict]:
    with _lock:
        live = _live_joins(time.time()).values()
    return [{k: j[k] for k in ("id", "code", "from", "ts")} for j in live if j["status"] == "pending"]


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
.join{background:#fff8e1;border:1px solid #e0c060;border-radius:6px;margin:10px 0;padding:8px;display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.join b{font-family:ui-monospace,Consolas,monospace}
</style></head><body>
<h2>lanclip</h2>
<div id="joins"></div>
<textarea id="t" placeholder="Paste here, then Send (Ctrl/Cmd+Enter)"></textarea>
<div class="row"><button onclick="send()">Send</button>
<input type="file" id="f" multiple><button onclick="upload()">Upload file(s)</button>
<span id="status"></span></div>
<div id="list"></div>
<script>
const TOKEN=__TOKEN__;
const LOCAL=__LOCAL__;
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
async function refreshJoins(){
  if(!LOCAL)return;
  try{
    const joins=await (await fetch('/api/joins')).json();
    document.getElementById('joins').innerHTML=joins.map(j=>`<div class="join">
      <span>${esc(j.from)} wants to connect (${j.ts}), code <b>${esc(j.code)}</b></span>
      <button data-join="${esc(j.id)}" data-accept="1">Accept</button>
      <button data-join="${esc(j.id)}" data-accept="">Deny</button></div>`).join('');
    document.querySelectorAll('button[data-join]').forEach(b=>b.onclick=async()=>{
      await fetch('/api/joins',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({id:b.dataset.join,accept:!!b.dataset.accept})});
      refreshJoins()});
  }catch(e){}
}
document.getElementById('t').addEventListener('keydown',e=>{if(e.key==='Enter'&&(e.ctrlKey||e.metaKey))send()});
refresh();setInterval(refresh,1500);
refreshJoins();setInterval(refreshJoins,1500);
</script></body></html>"""


WAIT_PAGE = """<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>lanclip: waiting</title><style>
body{font:15px system-ui,sans-serif;max-width:600px;margin:60px auto;padding:0 12px;background:#f6f6f4;color:#222}
.code{font:32px ui-monospace,Consolas,monospace;letter-spacing:4px}
</style></head><body>
<h2>lanclip</h2>
<p id="msg">Waiting for approval. Accept this device on the lanclip page of the computer running it.</p>
<p>Code: <span class="code">__CODE__</span></p>
<script>
async function poll(){
  try{
    const s=await (await fetch('/api/join')).json();
    if(s.status==='accepted'){location.replace('/?token='+encodeURIComponent(s.token));return}
    if(s.status!=='pending'){document.getElementById('msg').textContent=
      s.status==='denied'?'Denied.':'Request expired. Reload to ask again.';return}
  }catch(e){}
  setTimeout(poll,1500);
}
poll();
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # quieter log
        sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))

    def _has_token(self) -> bool:
        token = parse_qs(urlparse(self.path).query).get("token", [""])[0]
        return secrets.compare_digest(token, TOKEN)

    def _is_local(self) -> bool:
        """A browser on this machine, addressing it as localhost.

        The Host and Origin checks stop other websites from reaching the
        token-free localhost access through DNS rebinding or cross-site requests.
        """
        ip = self.client_address[0]
        if not (ip.startswith("127.") or ip == "::1"):
            return False
        if urlparse("//" + self.headers.get("Host", "")).hostname not in LOCAL_NAMES:
            return False
        origin = self.headers.get("Origin")
        return origin is None or urlparse(origin).hostname in LOCAL_NAMES

    def _authorized(self) -> bool:
        if self._has_token() or self._is_local():
            return True
        self._send(403, b"forbidden: open the URL with ?token=...", "text/plain")
        return False

    def _join_id(self) -> str:
        cookie = SimpleCookie(self.headers.get("Cookie", ""))
        return cookie[JOIN_COOKIE].value if JOIN_COOKIE in cookie else ""

    def _ask_to_join(self):
        """A device opened the page without a token: show it a waiting page."""
        join = get_join(self._join_id())
        if not join or join["status"] == "denied":
            join = create_join(self._from())
        if join is None:
            self._send(429, b"too many devices waiting for approval", "text/plain")
            return
        page = WAIT_PAGE.replace("__CODE__", join["code"]).encode()
        cookie = f"{JOIN_COOKIE}={join['id']}; Path=/; HttpOnly; SameSite=Strict; Max-Age={JOIN_TTL}"
        self._send(200, page, "text/html; charset=utf-8", {"Set-Cookie": cookie})

    def _join_status(self):
        join_id = self._join_id()
        join = get_join(join_id)
        status = join["status"] if join else "expired"
        body = {"status": status}
        if status == "accepted":
            body["token"] = TOKEN
            pop_join(join_id)  # hand the token out once
        self._send(200, json.dumps(body).encode(), "application/json")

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
        path = urlparse(self.path).path
        if path == "/" and not (self._has_token() or self._is_local()):
            self._ask_to_join()
            return
        if path == "/api/join":
            self._join_status()
            return
        if path == "/api/joins":
            if self._is_local():
                self._send(200, json.dumps(pending_joins()).encode(), "application/json")
            else:
                self._send(403, b"forbidden: only from localhost", "text/plain")
            return
        if not self._authorized():
            return
        if path == "/":
            page = (PAGE.replace("__TOKEN__", json.dumps(TOKEN))
                    .replace("__LOCAL__", json.dumps(self._is_local())).encode())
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
        url = urlparse(self.path)
        if url.path == "/api/joins":
            self._decide_join()
            return
        if not self._authorized():
            return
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

    def _decide_join(self):
        if not self._is_local():
            self._send(403, b"forbidden: only from localhost", "text/plain")
            return
        body = self._body()
        if body is None:
            return
        try:
            req = json.loads(body)
            join_id, accept = str(req["id"]), bool(req["accept"])
        except (ValueError, KeyError, TypeError):
            self._send(400, b"expected JSON {id, accept}", "text/plain")
            return
        if decide_join(join_id, accept):
            self._send(204, b"", "text/plain")
        else:
            self._send(404, b"no such pending request", "text/plain")


if __name__ == "__main__":
    PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"lanclip running. Open on both computers:\n  http://{lan_ip()}:{PORT}/?token={TOKEN}", flush=True)
    print(f"  (this Mac: http://localhost:{PORT}/ , no token needed; other devices can open\n"
          f"   http://{lan_ip()}:{PORT}/ without a token and you accept them there)", flush=True)
    print(f"  files stored in {FILES_DIR}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
