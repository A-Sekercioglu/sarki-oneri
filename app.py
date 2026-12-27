"""Masaüstü sürümü. playlist_oneri.py ile aynı klasörde durmalı."""
import json, threading, urllib.parse, webbrowser
from pathlib import Path
from http.server import HTTPServer
import webview  # pip install pywebview
import playlist_oneri as core

CONFIG = Path.home() / ".playlist_oneri.json"


def apply(cfg):
    core.SPOTIFY_CLIENT_ID = cfg.get("spotify") or core.SPOTIFY_CLIENT_ID


SETTINGS = """<p>Client ID'ni bir kez gir, bu bilgisayarda saklanır.</p>
<form method="post" action="/ayarlar">
<input name="spotify" required placeholder="Spotify Client ID" aria-label="Spotify Client ID">
<button>Kaydet</button></form>"""


class App(core.Handler):
    def log_message(self, *args):
        pass  # penceresiz exe'de konsol yok

    def redirect(self, to):
        if self.path.startswith("/callback"):
            return self.send_page("<p>Giriş tamam. Bu sekmeyi kapatıp uygulamaya dönebilirsin.</p>")
        super().redirect(to)

    def do_POST(self):
        size = int(self.headers.get("Content-Length", 0))
        form = dict(urllib.parse.parse_qsl(self.rfile.read(size).decode()))
        cfg = {k: v.strip() for k, v in form.items()}
        CONFIG.write_text(json.dumps(cfg), encoding="utf-8")
        apply(cfg)
        core.AUTH.clear()
        self.redirect("/")

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        missing = core.SPOTIFY_CLIENT_ID.startswith("BURAYA")
        if path == "/ayarlar" or (path == "/" and missing):
            return self.send_page(SETTINGS)
        if path == "/giris":  # giriş, sistem tarayıcısında açılır
            webbrowser.open(core.login_url())
            return self.redirect("/bekle")
        if path == "/bekle":
            if "token" in core.AUTH:
                return self.redirect("/")
            return self.send_page('<meta http-equiv="refresh" content="2"><p>Tarayıcıda Spotify girişini tamamla.</p>'
                                  '<p><a href="/giris">Tekrar dene</a> veya <a href="/ayarlar">anahtarları değiştir</a></p>')
        super().do_GET()


if __name__ == "__main__":
    if CONFIG.exists():
        apply(json.loads(CONFIG.read_text(encoding="utf-8")))
    server = HTTPServer(("127.0.0.1", 8888), App)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    webview.create_window("Sıradaki şarkı", "http://127.0.0.1:8888", width=760, height=820)
    webview.start()
