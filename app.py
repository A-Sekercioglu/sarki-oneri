"""Masaüstü sürümü. playlist_oneri.py ile aynı klasörde durmalı."""
import json, secrets, socket, threading, urllib.parse, webbrowser
from pathlib import Path
from http.server import ThreadingHTTPServer
import webview  # pip install pywebview
import playlist_oneri as core

CONFIG = Path.home() / ".playlist_oneri.json"


KEY_FILE = Path.home() / ".playlist_oneri_telefon"
BUSY = threading.Lock()  # aramalar sırayla çalışsın


def phone_key():
    if not KEY_FILE.exists():
        KEY_FILE.write_text(secrets.token_urlsafe(12), encoding="utf-8")
    return KEY_FILE.read_text(encoding="utf-8").strip()


def lan_ip():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        try:
            sock.connect(("10.255.255.255", 1))  # veri göndermez
            return sock.getsockname()[0]
        except OSError:
            return "127.0.0.1"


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

    def local(self):
        return self.client_address[0] == "127.0.0.1"

    def end_headers(self):
        if getattr(self, "new_cookie", False):
            self.send_header("Set-Cookie", f"k={phone_key()}; Max-Age=31536000; HttpOnly; SameSite=Strict")
        super().end_headers()

    def allowed(self):
        """Telefon gizli bağlantıyla girer; ayar ve giriş yalnızca bilgisayarda."""
        if self.local():
            return True
        url = urllib.parse.urlparse(self.path)
        given = dict(urllib.parse.parse_qsl(url.query)).get("k")
        self.new_cookie = given == phone_key()
        if not self.new_cookie and f"k={phone_key()}" not in self.headers.get("Cookie", ""):
            self.send_page("<p>Bilgisayardaki uygulamada gösterilen telefon bağlantısını kullan.</p>", 403)
        elif url.path in ("/giris", "/callback", "/ayarlar", "/bekle", "/telefon"):
            self.send_page("<p>Bu işlem bilgisayardan yapılmalı. Önce orada Spotify girişini tamamla.</p>", 403)
        else:
            return True
        return False

    def do_POST(self):
        if not self.local():
            return self.send_page("<p>Ayarlar yalnızca bilgisayardan değiştirilebilir.</p>", 403)
        size = int(self.headers.get("Content-Length", 0))
        form = dict(urllib.parse.parse_qsl(self.rfile.read(size).decode()))
        cfg = {k: v.strip() for k, v in form.items()}
        CONFIG.write_text(json.dumps(cfg), encoding="utf-8")
        apply(cfg)
        core.AUTH.clear()
        self.redirect("/")

    def do_GET(self):
        with BUSY:
            if self.allowed():
                self.route()

    def route(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/telefon":
            return self.send_page("<p>Telefonun aynı Wi-Fi ağındayken tarayıcısına bunu yaz:</p>"
                                  f"<p><b>http://{lan_ip()}:8888/?k={phone_key()}</b></p>"
                                  '<p><a href="/">Geri dön</a></p>')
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
    server = ThreadingHTTPServer(("0.0.0.0", 8888), App)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    webview.create_window("Sıradaki şarkı", "http://127.0.0.1:8888", width=760, height=820)
    webview.start()
