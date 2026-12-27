"""Lokale Restaurant-Stempelkarten. Start: python3 demo.py"""
import argparse
import base64
import functools
import hashlib
import hmac
import ipaddress
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import sqlite3
import subprocess
import sys
import time
from contextlib import closing, contextmanager
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
DAY = 86400
CODE = re.compile(r"[A-Z2-7]{12}")
SCHEMA = """
CREATE TABLE IF NOT EXISTS cards (
 code TEXT PRIMARY KEY, restaurant TEXT NOT NULL, owner TEXT UNIQUE NOT NULL,
 goal INTEGER NOT NULL, reward TEXT NOT NULL, stamps INTEGER NOT NULL DEFAULT 0,
 version INTEGER NOT NULL DEFAULT 0, last_visit INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
 card TEXT NOT NULL REFERENCES cards(code) ON DELETE CASCADE,
 version INTEGER NOT NULL, action TEXT NOT NULL, happened INTEGER NOT NULL,
 PRIMARY KEY(card, version)
);
CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY, restaurant TEXT NOT NULL, expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS attempts (restaurant TEXT PRIMARY KEY, failures INTEGER NOT NULL, since INTEGER NOT NULL);
"""


class Problem(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def read_settings(path):
    restaurants = {}
    for item in json.loads(path.read_text()):
        slug = item["slug"]
        if not re.fullmatch(r"[a-z0-9-]{1,40}", slug) or slug in restaurants:
            raise ValueError("Jedes Restaurant braucht ein eindeutiges Kürzel.")
        if not all(re.fullmatch(r"#[a-fA-F0-9]{6}", item[k]) for k in ("farbe", "akzent")):
            raise ValueError("Farben bitte als sechsstelligen Hex-Wert angeben.")
        if not re.fullmatch(r"[\w-]+\.(?:png|svg|jpe?g|webp)", item["logo"]) or not (STATIC / item["logo"]).is_file():
            raise ValueError("Bitte eine vorhandene Logo-Datei aus static angeben.")
        if type(item["stempelziel"]) is not int or not 1 <= item["stempelziel"] <= 20:
            raise ValueError("Das Stempelziel muss zwischen 1 und 20 liegen.")
        if not all(isinstance(item[k], str) and item[k].strip() for k in ("name", "belohnung")):
            raise ValueError("Name und Belohnung dürfen nicht leer sein.")
        restaurants[slug] = item
    if not restaurants:
        raise ValueError("Mindestens ein Restaurant eintragen.")
    return restaurants


class Demo:
    online = False
    initial_stamps = 0

    def begin_write(self, db):
        db.execute("BEGIN IMMEDIATE")

    def __init__(self, directory, config):
        self.directory = directory
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.database = directory / "demo.sqlite3"
        self.restaurants = read_settings(config)
        self.passwords = {}
        for slug in self.restaurants:
            path = directory / f"personal-{slug}.txt"
            if not path.exists():
                with path.open("x") as f:
                    f.write(secrets.token_urlsafe(12) + "\n")
            self.passwords[slug] = path.read_text().strip()
        with self.db() as db:
            db.executescript(SCHEMA)
        self.cleanup()

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.database, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("PRAGMA secure_delete = ON")
            with db:
                yield db

    def cleanup(self):
        now = int(time.time())
        with self.db() as db:
            db.execute("DELETE FROM cards WHERE last_visit <= ?", (now - 90 * DAY,))
            db.execute("DELETE FROM sessions WHERE expires <= ?", (now,))
            db.execute("DELETE FROM attempts WHERE since <= ?", (now - 300,))

    def build_qr(self):
        self.helper = self.directory / "qr-helper"
        source = ROOT / "qr.m"
        if not self.helper.exists() or self.helper.stat().st_mtime < source.stat().st_mtime:
            subprocess.run(["xcrun", "clang", "-fobjc-arc", str(source), "-framework", "Foundation",
                            "-framework", "CoreImage", "-framework", "CoreGraphics", "-o", str(self.helper)], check=True)

    @functools.lru_cache(maxsize=32)
    def restaurant_qr(self, url):
        return self.qr(url.encode())

    def qr(self, payload, read=False):
        result = subprocess.run([self.helper, "read" if read else "write"], input=payload,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10)
        if result.returncode:
            raise Problem(422, "QR nicht lesbar. Bitte den Karten-Code eingeben.")
        return result.stdout


def snapshot(card):
    return {k: card[k] for k in ("stamps", "goal", "reward", "version")}


def lan_address():
    # Ask the Mac for its local interface address without contacting a remote service.
    for device in ("en0", "en1", "en2", "en3"):
        found = subprocess.run(["/usr/sbin/ipconfig", "getifaddr", device], capture_output=True, text=True)
        if found.returncode == 0 and found.stdout.strip():
            return str(ipaddress.IPv4Address(found.stdout.strip()))
    return "127.0.0.1"


class Server(ThreadingHTTPServer):
    daemon_threads = True
    next_cleanup = 0

    def service_actions(self):
        if time.monotonic() >= self.next_cleanup:
            self.demo.cleanup()
            self.next_cleanup = time.monotonic() + 3600

    def handle_error(self, request, client_address):
        print("Verbindung unterbrochen.", file=sys.stderr)


class Endpoints:
    def log_message(self, *args):
        pass  # No access log, including for errors.

    def reply(self, body, mime="application/json", status=200):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.common_headers()
        self.end_headers()
        self.wfile.write(body)

    def common_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        for value in self.set_cookies:
            self.send_header("Set-Cookie", value)

    def serve(self, method):
        self.set_cookies = []
        self.demo = self.server.demo
        try:
            if method == "GET":
                self.get()
            else:
                self.post()
        except Problem as error:
            self.reply({"error": error.message}, status=error.status)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            self.reply({"error": "Serverfehler. Bitte erneut versuchen."}, status=500)

    def do_GET(self):
        self.serve("GET")

    def do_POST(self):
        self.serve("POST")

    def cookie(self, name):
        jar = SimpleCookie()
        jar.load(self.headers.get("Cookie", ""))
        return jar[name].value if name in jar else ""

    def set_cookie(self, name, value, age):
        secure = "; Secure" if self.demo.online else ""
        self.set_cookies.append(f"{name}={value}; Path=/; Max-Age={age}; HttpOnly; SameSite=Strict{secure}")

    def restaurant(self, slug):
        if slug not in self.demo.restaurants:
            raise Problem(404, "Restaurant nicht gefunden.")
        return self.demo.restaurants[slug]

    def origin(self):
        return "http://" + self.headers.get("Host", "")

    def public_base(self):
        host = self.headers.get("Host", "")
        if host.split(":")[0] in ("localhost", "127.0.0.1"):
            return self.server.lan_base
        return "http://" + host

    def get(self):
        path = self.path
        if path == "/" or path == "/personal" or re.fullmatch(r"/(demo|r)/[a-z0-9-]+", path):
            if path.count("/") == 2:
                self.restaurant(path.rsplit("/", 1)[1])
            return self.reply((STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
        if re.fullmatch(r"/static/[\w.-]+", path):
            asset = STATIC / path.rsplit("/", 1)[1]
            if asset.is_file():
                return self.reply(asset.read_bytes(), mimetypes.guess_type(str(asset))[0] or "application/octet-stream")
        if path == "/api/settings":
            return self.reply({"restaurants": list(self.demo.restaurants.values()), "base": self.public_base(), "online": self.demo.online})
        if path.startswith("/qr/"):
            slug = path[4:]
            self.restaurant(slug)
            return self.reply(self.demo.restaurant_qr(self.public_base() + "/r/" + slug), "image/png")
        if path == "/api/staff":
            with self.demo.db() as db:
                return self.reply({"restaurant": self.staff(db)})
        if path.startswith("/api/card/") or path.startswith("/api/card-qr/"):
            slug = path.rsplit("/", 1)[1]
            self.restaurant(slug)
            with self.demo.db() as db:
                card = self.owned_card(db, slug)
                if not card:
                    raise Problem(404, "Diese Karte ist abgelaufen. Bitte die Seite neu laden.")
                if path.startswith("/api/card-qr/"):
                    return self.reply(self.demo.qr(card["code"].encode()), "image/png")
                return self.reply({**snapshot(card), "code": card["code"]})
        raise Problem(404, "Seite nicht gefunden.")

    def owned_card(self, db, slug):
        return db.execute("SELECT * FROM cards WHERE owner=? AND restaurant=?",
                          (digest(self.cookie("gast_" + slug)), slug)).fetchone()

    def staff(self, db):
        session = db.execute("SELECT restaurant FROM sessions WHERE token=? AND expires>?",
                             (digest(self.cookie("personal")), int(time.time()))).fetchone()
        if not session or session["restaurant"] not in self.demo.restaurants:
            raise Problem(401, "Bitte als Personal anmelden.")
        return session["restaurant"]

    def post(self):
        if self.headers.get("Origin") != self.origin() or self.headers.get("X-Demo") != "1":
            raise Problem(403, "Bitte die Aktion direkt in der Demo ausführen.")
        photo = self.path == "/api/photo"
        if self.headers.get_content_type() != ("image/jpeg" if photo else "application/json"):
            raise Problem(415, "Unbekanntes Format.")
        try:
            length = int(self.headers.get("Content-Length", "-1"))
        except ValueError:
            length = -1
        if not 0 <= length <= (1024 * 1024 if photo else 4096):
            raise Problem(413, "Eingabe zu groß.")
        if photo:
            with self.demo.db() as db:
                self.staff(db)
            value = self.demo.qr(self.rfile.read(length), read=True).decode()
            if not CODE.fullmatch(value):
                raise Problem(422, "Bitte den QR einer Gästekarte fotografieren.")
            return self.reply({"code": value})
        try:
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError()
        except (UnicodeError, ValueError):
            raise Problem(400, "Ungültige Eingabe.")
        now = int(time.time())
        with self.demo.db() as db:
            self.demo.begin_write(db)
            result = self.change(db, body, now)
        self.reply(result)

    def change(self, db, body, now):
        path = self.path
        if path in ("/api/open", "/api/login"):
            slug = body.get("restaurant", "")
            if not isinstance(slug, str):
                raise Problem(400, "Restaurant fehlt.")
            settings = self.restaurant(slug)
        if path == "/api/open":
            card = self.owned_card(db, slug)
            if not card:
                owner = secrets.token_urlsafe(32)
                code = base64.b32encode(secrets.token_bytes(8)).decode()[:12]
                db.execute("INSERT INTO cards(code,restaurant,owner,goal,reward,last_visit,stamps) VALUES(?,?,?,?,?,?,?)",
                           (code, slug, digest(owner), settings["stempelziel"], settings["belohnung"], now, self.demo.initial_stamps))
                self.set_cookie("gast_" + slug, owner, 90 * DAY)
            else:
                self.set_cookie("gast_" + slug, self.cookie("gast_" + slug), 90 * DAY)
            return {"ok": True}
        if path == "/api/login":
            attempts = db.execute("SELECT * FROM attempts WHERE restaurant=?", (slug,)).fetchone()
            if attempts and attempts["since"] > now - 300 and attempts["failures"] >= 10:
                raise Problem(429, "Zu viele Versuche. Bitte fünf Minuten warten.")
            password = body.get("password", "")
            if not isinstance(password, str) or not hmac.compare_digest(password.encode(), self.demo.passwords[slug].encode()):
                since = attempts["since"] if attempts and attempts["since"] > now - 300 else now
                failures = attempts["failures"] + 1 if attempts and since == attempts["since"] else 1
                db.execute("INSERT INTO attempts VALUES(?,?,?) ON CONFLICT(restaurant) DO UPDATE SET failures=excluded.failures, since=excluded.since", (slug, failures, since))
                db.commit()
                raise Problem(401, "Das Kennwort stimmt nicht.")
            db.execute("DELETE FROM attempts WHERE restaurant=?", (slug,))
            token = secrets.token_urlsafe(32)
            db.execute("DELETE FROM sessions WHERE token=?", (digest(self.cookie("personal")),))
            db.execute("INSERT INTO sessions VALUES(?,?,?)", (digest(token), slug, now + 8 * 3600))
            self.set_cookie("personal", token, 8 * 3600)
            return {"restaurant": slug}
        restaurant = self.staff(db)
        if path == "/api/logout":
            db.execute("DELETE FROM sessions WHERE token=?", (digest(self.cookie("personal")),))
            self.set_cookie("personal", "", 0)
            return {"ok": True}
        if path not in ("/api/lookup", "/api/stamp", "/api/redeem"):
            raise Problem(404, "Aktion nicht gefunden.")
        raw = body.get("code", "")
        code = re.sub(r"[\s-]", "", raw).upper() if isinstance(raw, str) else ""
        card = db.execute("SELECT * FROM cards WHERE code=? AND restaurant=?", (code, restaurant)).fetchone()
        if not card:
            raise Problem(404, "Für dieses Restaurant wurde keine Karte mit diesem Code gefunden.")
        if path == "/api/lookup":
            return snapshot(card)
        version = body.get("version")
        if type(version) is not int or not 0 <= version <= 2**63 - 1:
            raise Problem(400, "Bitte die Karte erneut prüfen.")
        action = path.rsplit("/", 1)[1]
        if version != card["version"]:
            event = db.execute("SELECT action FROM events WHERE card=? AND version=?", (code, version)).fetchone()
            if event and event["action"] == action:
                return {"repeat": True, **snapshot(card)}
            raise Problem(409, "Die Karte hat sich geändert. Bitte erneut prüfen.")
        if action == "stamp" and card["stamps"] >= card["goal"]:
            raise Problem(409, "Die Karte ist voll. Bitte die Belohnung einlösen.")
        if action == "redeem" and card["stamps"] < card["goal"]:
            raise Problem(409, "Die Karte ist noch nicht voll.")
        stamps = card["stamps"] + 1 if action == "stamp" else 0
        db.execute("INSERT INTO events VALUES(?,?,?,?)", (code, version, action, now))
        db.execute("UPDATE cards SET stamps=?, version=version+1, last_visit=? WHERE code=?", (stamps, now, code))
        return {**snapshot(card), "stamps": stamps, "version": version + 1, "repeat": False}


class Handler(Endpoints, BaseHTTPRequestHandler):
    pass


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", nargs="?", choices=["start", "backup", "reset"], default="start")
    parser.add_argument("--data", type=Path, default=ROOT / "data")
    parser.add_argument("--config", type=Path, default=ROOT / "restaurants.json")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--host", default="0.0.0.0")
    args = parser.parse_args()
    demo = Demo(args.data, args.config)
    if args.command == "backup":
        folder = args.data.resolve().parent / "backups"
        folder.mkdir(exist_ok=True, mode=0o700)
        path = folder / f"demo-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}.sqlite3"
        with demo.db() as db, closing(sqlite3.connect(path)) as copy:
            db.backup(copy)
            copy.execute("DELETE FROM sessions")
            copy.commit()
        print(f"Sicherung erstellt: {path}")
        return
    if args.command == "reset":
        with demo.db() as db:
            for table in ("cards", "sessions", "attempts"):
                db.execute(f"DELETE FROM {table}")
        print("Karten, Besuche, Einlösungen und Sitzungen gelöscht.")
        return
    demo.build_qr()
    with Server((args.host, args.port), Handler) as server:
        server.demo = demo
        address = lan_address() if args.host == "0.0.0.0" else args.host
        server.lan_base = f"http://{address}:{server.server_port}"
        print(f"Am Mac: http://localhost:{server.server_port}\nIm WLAN: {server.lan_base}\n"
              f"Personal-Kennwort in: {args.data}/personal-{next(iter(demo.restaurants))}.txt", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
