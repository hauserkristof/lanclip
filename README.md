# lanclip

A tiny shared clipboard for two computers on the same network: a browser page with a text box, a list of snippets (each with a Copy button), and file upload/download. Python 3 stdlib only, no install.

```
python3 lanclip.py [port]     # default port 8765
```

It prints a URL like `http://<LAN-IP>:8765/?token=...`. Open it on both machines. Every request needs the token (it's random per start), so other devices on the network get 403. Two exceptions:

- **This machine:** `http://localhost:8765/` works without a token.
- **Accept a device instead of typing the token:** on the other computer open `http://<LAN-IP>:8765/` with no token. It shows a waiting page with a 3-digit code. The localhost page shows "… wants to connect, code 123" with Accept / Deny; check the codes match and Accept, and the other computer is redirected into lanclip with the token. Requests expire after 5 minutes; at most 20 wait at once.

Only a browser on this machine using `localhost` / `127.0.0.1` can skip the token or accept devices: the server checks the `Host` and `Origin` headers, so other websites can't use it through DNS rebinding or cross-site requests.

- Ctrl/Cmd+Enter sends; the page refreshes every 1.5 s.
- Copy works on plain http (falls back to `execCommand('copy')`).
- Text lives in memory, files in a temp folder: both are gone when the server stops.
- Files are held in memory while uploading/downloading (200 MB per request limit). For big files (ISOs), serve a folder with `python3 -m http.server` instead.
- On first run macOS may ask to allow incoming connections for Python: allow it.

Tests: `python3 -m unittest -v`
