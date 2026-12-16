# lanclip

A tiny shared clipboard for two computers on the same network: a browser page with a text box, a list of snippets (each with a Copy button), and file upload/download. Python 3 stdlib only, no install.

```
python3 lanclip.py [port]     # default port 8765
```

It prints a URL like `http://<LAN-IP>:8765/?token=...`. Open it on both machines. Every request needs the token (it's random per start), so other devices on the network get 403.

- Ctrl/Cmd+Enter sends; the page refreshes every 1.5 s.
- Copy works on plain http (falls back to `execCommand('copy')`).
- Text lives in memory, files in a temp folder: both are gone when the server stops.
- Files are held in memory while uploading/downloading (200 MB per request limit). For big files (ISOs), serve a folder with `python3 -m http.server` instead.
- On first run macOS may ask to allow incoming connections for Python: allow it.
