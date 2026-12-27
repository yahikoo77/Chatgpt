"""Public demo behind Render's HTTPS proxy. No local data directory is opened."""
import io
import json
import os
import re
import sys
import threading
from contextlib import contextmanager
from http import HTTPStatus
from types import SimpleNamespace
from urllib.parse import urlsplit
from email.message import Message

import psycopg
import segno
from psycopg.rows import dict_row
from waitress import serve

from demo import Demo, Endpoints, Problem, ROOT, SCHEMA, read_settings


class Postgres:
    def __init__(self, connection):
        self.connection = connection

    def execute(self, query, params=()):
        # Shared queries use SQLite placeholders and contain no literal question marks.
        return self.connection.execute(query.replace("?", "%s"), params)

    def commit(self):
        self.connection.commit()


class OnlineDemo(Demo):
    online = True
    initial_stamps = 4

    def __init__(self, url, password):
        if not url.startswith(("postgresql://", "postgres://")) or len(password.strip()) < 24:
            raise ValueError("DATABASE_URL und ein langes, zufälliges STAFF_PASSWORD setzen.")
        self.url = url
        self.restaurants = read_settings(ROOT / "online-restaurant.json")
        self.passwords = {"foerde": password}
        with self.db() as db:
            for statement in SCHEMA.split(";"):
                if statement.strip():
                    db.execute(statement)
        self.cleanup()

    @contextmanager
    def db(self):
        with psycopg.connect(self.url, sslmode="verify-full", sslrootcert="system",
                             connect_timeout=10, row_factory=dict_row, prepare_threshold=None) as conn:
            yield Postgres(conn)

    def begin_write(self, db):
        # Serialize the short read/check/write sequence across demo workers.
        db.execute("SELECT pg_advisory_xact_lock(593804)")

    def qr(self, payload, read=False):
        if read:
            raise Problem(415, "Bitte den Karten-Code eingeben.")
        buf = io.BytesIO()
        segno.make_qr(payload.decode(), error="m").save(buf, kind="png", scale=8)
        return buf.getvalue()


class OnlineRequest(Endpoints):
    def __init__(self, demo, origin, env):
        self.server = SimpleNamespace(demo=demo)
        self.base = origin
        self.path = env["PATH_INFO"]
        self.rfile = env["wsgi.input"]
        self.headers = Message()
        for name, key in (
            ("Cookie", "HTTP_COOKIE"), ("Origin", "HTTP_ORIGIN"), ("X-Demo", "HTTP_X_DEMO"),
            ("Content-Length", "CONTENT_LENGTH"), ("Content-Type", "CONTENT_TYPE")):
            self.headers[name] = env.get(key, "")
        self.response_headers = []

    def origin(self):
        return self.base

    public_base = origin

    def send_header(self, key, value):
        self.response_headers.append((key, value))

    def reply(self, body, mime="application/json", status=200):
        self.status = status
        self.body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_header("Content-Type", mime)
        self.send_header("Strict-Transport-Security", "max-age=31536000")
        self.common_headers()


def application(demo, origin):
    def handle(env, start_response):
        method = env["REQUEST_METHOD"]
        if env["PATH_INFO"] == "/health":
            start_response("200 OK", [("Content-Type", "text/plain")])
            return [b"ok"]
        if env.get("HTTP_HOST") != urlsplit(origin).netloc:
            start_response("400 Bad Request", [])
            return [b""]
        if method not in ("GET", "POST", "HEAD"):
            start_response("405 Method Not Allowed", [])
            return [b""]
        request = OnlineRequest(demo, origin, env)
        request.serve("GET" if method == "HEAD" else method)
        start_response(f"{request.status} {HTTPStatus(request.status).phrase}", request.response_headers)
        return [b"" if method == "HEAD" else request.body]
    return handle


def cleanup_loop(demo):
    while True:
        threading.Event().wait(3600)
        try:
            demo.cleanup()
        except Exception:
            print("Bereinigung wird später wiederholt.", file=sys.stderr)


if __name__ == "__main__":
    origin = os.getenv("PUBLIC_ORIGIN") or os.getenv("RENDER_EXTERNAL_URL", "")
    if not re.fullmatch(r"https://[a-z0-9.-]+", origin):
        sys.exit("Eine öffentliche HTTPS-Adresse ohne abschließenden Schrägstrich setzen.")
    try:
        demo = OnlineDemo(os.getenv("DATABASE_URL", ""), os.getenv("STAFF_PASSWORD", ""))
    except ValueError:
        sys.exit("Online-Konfiguration prüfen. Datenbank und zufälliges Kennwort ab 24 Zeichen erforderlich.")
    except Exception:
        sys.exit("Die Online-Datenbank konnte nicht sicher initialisiert werden.")
    threading.Thread(target=cleanup_loop, args=(demo,), daemon=True).start()
    serve(application(demo, origin), host="0.0.0.0", port=int(os.environ.get("PORT", "10000")),
          max_request_body_size=4096, max_request_header_size=16384, threads=6)
