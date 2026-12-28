"""Playlist öneri aracı. Ek paket gerekmez: python playlist_oneri.py"""
import base64, hashlib, html, json, os, re, secrets, threading, time, unicodedata, webbrowser
import urllib.error, urllib.parse, urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, HTTPServer

SPOTIFY_CLIENT_ID = os.getenv("SPOTIFY_CLIENT_ID", "BURAYA_CLIENT_ID")
REDIRECT = "http://127.0.0.1:8888/callback"
AUTH = {}  # token ve PKCE bilgisi yalnızca bellekte tutulur


def get_json(url, data=None, headers=None):
    body = urllib.parse.urlencode(data).encode() if data else None
    req = urllib.request.Request(url, body, headers or {})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)


LOCK = threading.Lock()


def deezer(path, **params):
    """Anahtarsız Deezer API. Sınır 5 saniyede 50 istek olduğu için yavaşlatılır."""
    url = "https://api.deezer.com/" + path + ("?" + urllib.parse.urlencode(params) if params else "")
    with LOCK:
        time.sleep(0.12)
    d = get_json(url, headers={"User-Agent": "PlaylistOneri/1.0"})
    if "error" in d:
        raise RuntimeError("Deezer hatası: " + str(d["error"].get("message", d["error"])))
    return d


def login_url():
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    AUTH.update(verifier=verifier, state=secrets.token_urlsafe(16))
    return "https://accounts.spotify.com/authorize?" + urllib.parse.urlencode({
        "client_id": SPOTIFY_CLIENT_ID, "response_type": "code", "redirect_uri": REDIRECT,
        "scope": "playlist-read-private playlist-read-collaborative playlist-modify-private playlist-modify-public",
        "code_challenge_method": "S256", "code_challenge": challenge, "state": AUTH["state"]})


HISTORY = os.path.join(os.path.expanduser("~"), ".playlist_oneri_gecmis.json")
DAILY = "Günün Playlisti"


def load_history():
    if not os.path.exists(HISTORY):
        return {"playlist": None, "used": []}
    with open(HISTORY, encoding="utf-8") as f:
        return json.load(f)


def save_history(data):
    with open(HISTORY + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(HISTORY + ".tmp", HISTORY)


def spotify(path, body=None, method="GET"):
    req = urllib.request.Request(
        "https://api.spotify.com/v1/" + path, json.dumps(body).encode() if body else None,
        {"Authorization": "Bearer " + AUTH["token"], "Content-Type": "application/json"}, method=method)
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)


def find_uri(artist, title):
    q = urllib.parse.urlencode({"q": f"{title} {artist}", "type": "track", "limit": 5})
    for t in spotify("search?" + q)["tracks"]["items"]:
        if plain(t["artists"][0]["name"]) == plain(artist) and plain(key(artist, t["name"])[1]) == plain(key(artist, title)[1]):
            images = t.get("album", {}).get("images") or []
            cover = images[min(1, len(images) - 1)]["url"] if images else ""
            return t["uri"], cover, t.get("album", {}).get("name", "")


def still_listed(playlist_id):
    path = "me/playlists?limit=50"
    while path:
        page = spotify(path)
        if any(p and p["id"] == playlist_id for p in page["items"]):
            return True
        path = (page.get("next") or "").replace("https://api.spotify.com/v1/", "")
    return False


def update_daily(songs):
    """Bulunan şarkıları Günün Playlisti'ne yazar ve geçmişe ekler."""
    data = load_history()
    uris, added = [], []
    for song in songs:
        match = find_uri(song[1], song[2])
        if match:
            uris.append(match[0])
            added.append(song + [match])
    if not uris:
        return []  # yeni şarkı yoksa eski liste korunur
    if not data["playlist"] or not still_listed(data["playlist"]):
        data["playlist"] = spotify("me/playlists", {"name": DAILY, "public": False}, "POST")["id"]
        save_history(data)
    spotify(f"playlists/{data['playlist']}/items", {"uris": uris}, "PUT")
    data["used"] += [list(key(c[1], c[2])) for c in added]
    save_history(data)
    return added


SESSION = os.path.join(os.path.expanduser("~"), ".playlist_oneri_oturum.json")


def keep_token(token, old_refresh=None):
    """Erişim anahtarını bellekte, yenileme anahtarını diskte tutar."""
    AUTH["token"] = token["access_token"]
    AUTH["expires"] = time.time() + token.get("expires_in", 3600) - 300
    refresh = token.get("refresh_token") or old_refresh
    if refresh:
        with open(SESSION, "w", encoding="utf-8") as f:
            json.dump({"client_id": SPOTIFY_CLIENT_ID, "refresh": refresh}, f)


def restore_session():
    if AUTH.get("expires", 0) > time.time() and "token" in AUTH:
        return
    AUTH.pop("token", None)
    try:
        with open(SESSION, encoding="utf-8") as f:
            saved = json.load(f)
    except (OSError, ValueError):
        return
    if saved.get("client_id") != SPOTIFY_CLIENT_ID:
        return
    try:
        keep_token(get_json("https://accounts.spotify.com/api/token", {
            "grant_type": "refresh_token", "refresh_token": saved["refresh"],
            "client_id": SPOTIFY_CLIENT_ID}), saved["refresh"])
    except urllib.error.HTTPError as err:
        if err.code == 400:  # anahtar artık geçersiz, yeniden giriş gerekir
            os.remove(SESSION)


def read_playlist(link):
    m = re.search(r"playlist[/:]([A-Za-z0-9]+)", link)
    if not m:
        raise RuntimeError("Bu bir Spotify playlist linkine benzemiyor.")
    url = f"https://api.spotify.com/v1/playlists/{m[1]}/items?limit=50"
    tracks = []
    while url:
        page = get_json(url, headers={"Authorization": "Bearer " + AUTH["token"]})
        for row in page["items"]:
            t = row.get("item") or row.get("track")
            if isinstance(t, dict) and t.get("artists") and t.get("name"):
                tracks.append((t["artists"][0]["name"], t["name"]))
        url = page.get("next")
    if not tracks:
        raise RuntimeError("Playlistte okunabilir şarkı bulunamadı.")
    return tracks


def key(artist, title):
    title = re.sub(r"\(.*?\)|\[.*?\]| - .*", "", title)
    return artist.casefold().strip(), title.casefold().strip()


def plain(name):
    text = unicodedata.normalize("NFKD", name.casefold().replace("ı", "i"))
    return "".join(c for c in text if c.isalnum())


def safe(path, **params):
    try:
        return deezer(path, **params).get("data", [])
    except Exception:
        return []


def find_artist(name):
    hits = safe("search/artist", q=name, limit=5)
    return next((h["id"] for h in hits if plain(h["name"]) == plain(name)), None)


@lru_cache(maxsize=2000)
def genres(album_id):
    try:
        return tuple(g["name"] for g in deezer(f"album/{album_id}").get("genres", {}).get("data", []))
    except Exception:
        return ()


def recommend(tracks, limit=30):
    try:
        deezer("artist/27")  # bağlantı sınaması, hata gizlenmez
    except RuntimeError:
        raise
    except Exception as err:
        raise RuntimeError(f"Deezer'a bağlanılamadı: {err}")

    have = {key(a, t) for a, t in tracks} | {tuple(k) for k in load_history()["used"]}
    counts = Counter(a for a, _ in tracks)
    top = counts.most_common(15)

    with ThreadPoolExecutor(4) as pool:
        ids = list(pool.map(find_artist, [a for a, _ in top]))
        known = [(name, n, i) for (name, n), i in zip(top, ids) if i]
        if not known:
            raise RuntimeError("Playlistteki sanatçılar Deezer'da bulunamadı.")

        # Playlistin tarz profili
        profile = Counter()
        own = pool.map(lambda k: safe(f"artist/{k[2]}/top", limit=2), known)
        for (_, n, _), songs in zip(known, own):
            for g in {g for s in songs for g in genres(s["album"]["id"])}:
                profile[g] += n

        # Benzer sanatçılar: kaç kaynaktan geliyorsa o kadar puan
        near = pool.map(lambda k: safe(f"artist/{k[2]}/related", limit=6), known)
        related = {}
        mine = {plain(a) for a in counts}
        for (src, n, _), found in zip(known, near):
            for rank, a in enumerate(found):
                if plain(a["name"]) not in mine:
                    r = related.setdefault(a["id"], [0, a["name"], src])
                    r[0] += n * (1 - rank * 0.1)

        best = sorted(related.items(), key=lambda x: -x[1][0])[:50]
        # Sık dinlenen sanatçıların listede olmayan şarkıları da aday
        pool_ids = best + [(i, [n * 0.8, name, None]) for name, n, i in known]
        lists = pool.map(lambda x: safe(f"artist/{x[0]}/top", limit=30), pool_ids)

        total = sum(profile.values()) or 1
        candidates = []
        for (_, (score, name, src)), songs in zip(pool_ids, lists):
            fresh = [s for s in songs if key(name, s["title"]) not in have][:2]
            if not fresh:
                continue
            tg = genres(fresh[0]["album"]["id"])
            fit = sum(profile[g] for g in tg) / total
            why = f"{src} dinleyenler {name} da dinliyor" if src else "Listendeki bir sanatçıdan"
            for pos, s in enumerate(fresh):
                candidates.append([score * (0.5 + 2 * fit) * (1 - pos * 0.2), name, s["title"], why, list(tg[:3])])

    candidates.sort(key=lambda c: -c[0])
    return candidates[:limit], [g for g, _ in profile.most_common(8)]


PAGE = """<!doctype html><html lang="tr"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Sıradaki şarkı</title>
<style>
:root{color-scheme:dark;--ink:#fff4dc;--hit:#ffb02e;--pink:#ff4f81;--card:rgba(38,20,66,.82);--line:#5b3b8c}
html{background:#140a26}
body{color:var(--ink);font:16px/1.5 "Trebuchet MS",sans-serif;max-width:44rem;margin:auto;padding:2rem 1rem}
body::before{content:"";position:fixed;inset:0;z-index:-2;background:radial-gradient(circle at 10% 0,#5a1f7a,transparent 55%),radial-gradient(circle at 100% 90%,#8a2352,transparent 50%),#140a26}
.plak{position:fixed;z-index:-1;width:42rem;height:42rem;right:-17rem;bottom:-15rem;border-radius:50%;opacity:.6;
background:radial-gradient(circle,#140a26 0 .5rem,var(--hit) .55rem 4.5rem,var(--pink) 4.6rem 6.5rem,transparent 6.6rem),
conic-gradient(transparent 0 30deg,rgba(255,255,255,.22) 55deg,transparent 80deg 210deg,rgba(255,255,255,.16) 235deg,transparent 260deg),
repeating-radial-gradient(circle,#08060d 0 3px,#24202e 4px 5px);animation:don 6s linear infinite}
@keyframes don{to{transform:rotate(1turn)}}
@media(prefers-reduced-motion:reduce){.plak{animation:none}}
h1{font-size:2.8rem;margin:0 0 1.2rem;color:var(--hit);text-shadow:3px 3px 0 var(--pink)}
a{color:var(--hit)}
input,button,.btn{font:inherit;padding:.8rem 1.2rem;border-radius:99px}
input{width:100%;box-sizing:border-box;margin-bottom:.7rem;background:var(--card);color:var(--ink);border:2px solid var(--line)}
input:focus{outline:0;border-color:var(--hit)}
button,.btn{background:linear-gradient(90deg,var(--hit),var(--pink));color:#1c0b24;font-weight:bold;border:0;display:inline-block;cursor:pointer;text-decoration:none}
ul{list-style:none;padding:0}
li{display:flex;gap:1rem;align-items:center;padding:.7rem;margin-bottom:.7rem;background:var(--card);border:1px solid var(--line);border-radius:14px;transition:transform .15s}
li:hover{border-color:var(--hit);transform:translateX(4px)}li div{min-width:0}
img,.nocover{width:88px;height:88px;border-radius:10px;flex:none;object-fit:cover}
.nocover{display:grid;place-items:center;border:1px solid var(--line);font-size:2rem}
li a{font-size:1.15rem;font-weight:bold;text-decoration:none}b,small{display:block}b{font-weight:normal;color:var(--pink)}small{opacity:.75}
</style><div class="plak" aria-hidden="true"></div><h1>Sıradaki şarkı</h1>__BODY__<p><a href="/telefon">Telefondan bağlan</a> · <a href="/ayarlar">Anahtarları değiştir</a></p></html>"""

FORM = """<form action="/oner" onsubmit="this.lastElementChild.textContent='Aranıyor, 1-2 dakika sürebilir…'">
<input name="link" required placeholder="https://open.spotify.com/playlist/..." aria-label="Playlist linki">
<button>Şarkı öner</button></form>"""


class Handler(BaseHTTPRequestHandler):
    def send_page(self, body, status=200):
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(PAGE.replace("__BODY__", body).encode())

    def redirect(self, to):
        self.send_response(302)
        self.send_header("Location", to)
        self.end_headers()

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(url.query))
        try:
            if url.path == "/giris":
                return self.redirect(login_url())
            if url.path == "/callback":
                if "code" not in q or q.get("state") != AUTH.get("state"):
                    raise RuntimeError("Spotify girişi tamamlanmadı.")
                token = get_json("https://accounts.spotify.com/api/token", {
                    "grant_type": "authorization_code", "code": q["code"], "redirect_uri": REDIRECT,
                    "client_id": SPOTIFY_CLIENT_ID, "code_verifier": AUTH["verifier"]})
                keep_token(token)
                return self.redirect("/")
            restore_session()
            if "token" not in AUTH:
                return self.send_page('<p><a class="btn" href="/giris">Spotify ile giriş yap</a></p>')
            if url.path != "/oner":
                return self.send_page(FORM)
            tracks = read_playlist(q.get("link", ""))
            songs, style = recommend(tracks)
            songs = update_daily(songs)
            e = html.escape
            items = "".join(
                f'<li>{f"""<img src="{e(cover)}" alt="{e(album)} albüm kapağı">""" if cover else "<span class=nocover>♪</span>"}'
                f'<div><a target="_blank" href="https://open.spotify.com/track/{uri.split(":")[-1]}">{e(t)}</a>'
                f'<b>{e(a)}</b><small>{e(album)}</small><small>{e(why)}. {e(", ".join(tg))}</small></div></li>'
                for _, a, t, why, tg, (uri, cover, album) in songs)
            self.send_page(f"{FORM}<p>{len(tracks)} şarkı incelendi, {len(songs)} yeni şarkı {DAILY} listesine yazıldı. Öne çıkan tarzlar: {e(', '.join(style))}</p>"
                           f"<ul>{items or '<li>Yeni şarkı bulunamadı, Günün Playlisti değiştirilmedi.</li>'}</ul>")
        except urllib.error.HTTPError as err:
            if err.code == 401:
                AUTH.pop("token", None)
            hint = {401: "Oturum süresi doldu, sayfayı yenileyip tekrar giriş yap.",
                    403: "Spotify erişime izin vermedi. Playlisti, Premium şartını ve User Management listesini kontrol et.",
                    404: "Playlist bulunamadı. Gizli ya da Spotify'ın kendi listesi olabilir.",
                    429: "Spotify istek sınırı aşıldı, biraz bekle."}.get(err.code, f"Spotify hatası: {err.code}")
            self.send_page(f"<p>{hint}</p>{FORM}", 502)
        except Exception as err:
            self.send_page(f"<p>{html.escape(str(err))}</p>{FORM}", 500)


if __name__ == "__main__":
    server = HTTPServer(("127.0.0.1", 8888), Handler)
    print("Açık: http://127.0.0.1:8888  (kapatmak için Ctrl+C)")
    webbrowser.open("http://127.0.0.1:8888")
    server.serve_forever()
