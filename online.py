"""Public demo behind an HTTPS proxy. No local data directory is opened."""
import io
import json
import logging
import os
import re
import sys
import ssl
import threading
from contextlib import contextmanager
from pathlib import Path
from http import HTTPStatus
from types import SimpleNamespace
from urllib.parse import urlsplit
from email.message import Message

import psycopg
import segno
from psycopg.rows import dict_row
from waitress import serve

from demo import Demo, Endpoints, Problem, ROOT, SCHEMA, read_settings


def trusted_roots():
    # Binary psycopg can use a different OpenSSL installation from Python.
    candidates = (ssl.get_default_verify_paths().cafile,
                  "/etc/ssl/certs/ca-certificates.crt",
                  "/etc/pki/tls/certs/ca-bundle.crt",
                  "/etc/ssl/cert.pem")
    for path in candidates:
        if path and Path(path).is_file() and os.access(path, os.R_OK):
            return path
    return "system"


CA_ROOTS = trusted_roots()


def tls_reason(detail):
    if "channel binding" in detail or "channel_binding" in detail:
        return "Kanalbindung"
    if "does not match host" in detail or "hostname mismatch" in detail:
        return "Hostname"
    if "root certificate file" in detail or "sslrootcert" in detail or "default verify paths" in detail:
        return "CA-Datei"
    if "certificate has expired" in detail or "certificate is not yet valid" in detail:
        return "Gueltigkeit"
    if "certificate verify failed" in detail or "unable to get local issuer" in detail:
        return "Zertifikatspruefung"
    if "server does not support ssl" in detail:
        return "KeinTLS"
    if "ssl syscall" in detail or "ssl connection has been closed" in detail:
        return "Abbruch"
    return "Sonstiges"


def failure_category(error, stage, state):
    if stage in ("URL", "Konfiguration", "Restaurant"):
        return stage
    if state.startswith("28"):
        return "Auth"
    if state == "3D000":
        return "Datenbank"
    if state.startswith(("42", "3F")):
        return "Schema"
    # libpq often supplies no SQLSTATE during connection setup. Never output this text.
    detail = str(error).lower()
    if isinstance(error, TimeoutError) or "timeout" in detail or "timed out" in detail:
        return "Timeout"
    if "authentication failed" in detail or "no password supplied" in detail:
        return "Auth"
    if any(term in detail for term in ("certificate", "ssl error", "sslrootcert", "tls handshake",
                                       "channel binding", "channel_binding", "server does not support ssl",
                                       "ssl syscall", "ssl connection has been closed", "default verify paths",
                                       "hostname mismatch", "unable to get local issuer")):
        return "TLS"
    if state.startswith("08") or any(term in detail for term in (
            "translate host name", "resolve host", "name resolution", "nodename nor servname",
            "connection refused", "network is unreachable", "no route to host", "name or service not known")):
        return "Netz"
    return "Unbekannt"


@contextmanager
def startup_step(stage):
    try:
        yield
    except Exception as error:
        state = error.sqlstate if isinstance(error, psycopg.Error) else None
        if not isinstance(state, str) or not re.fullmatch(r"[A-Z0-9]{5}", state):
            state = ""
        category = failure_category(error, stage, state)
        message = f"BONHAFEN_START phase={stage} kategorie={category}"
        if category == "TLS":
            reason = tls_reason(str(error).lower())
            source = "System" if CA_ROOTS == "system" else "Datei"
            message += f" grund={reason} ca={source}"
        if state:
            message += " sqlstate=" + state
        raise SystemExit(message) from None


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
        with startup_step("URL"):
            if not url.startswith(("postgresql://", "postgres://")):
                raise ValueError
            if not psycopg.conninfo.conninfo_to_dict(url).get("host"):
                raise ValueError
        with startup_step("Konfiguration"):
            if len(password.strip()) < 24:
                raise ValueError
        self.url = url
        with startup_step("Restaurant"):
            self.restaurants = read_settings(ROOT / "online-restaurant.json")
        self.passwords = {"foerde": password}
        self.initializing = True
        with startup_step("Schema"):
            with self.db() as db:
                for statement in SCHEMA.split(";"):
                    if statement.strip():
                        db.execute(statement)
        with startup_step("Bereinigung"):
            self.cleanup()
        self.initializing = False

    def connect(self):
        return psycopg.connect(self.url, sslmode="verify-full", sslrootcert=CA_ROOTS,
                               connect_timeout=10, row_factory=dict_row, prepare_threshold=None)

    @contextmanager
    def db(self):
        if self.initializing:
            with startup_step("Verbindung"):
                conn = self.connect()
        else:
            conn = self.connect()
        with conn:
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
    # Silence driver diagnostics during startup, including failed connection attempts.
    logging.disable(logging.CRITICAL)
    with startup_step("Konfiguration"):
        origin = os.getenv("PUBLIC_ORIGIN") or os.getenv("RENDER_EXTERNAL_URL", "")
        if not re.fullmatch(r"https://[a-z0-9.-]+", origin):
            raise ValueError
        port = int(os.environ.get("PORT", "10000"))
        if not 1 <= port <= 65535:
            raise ValueError
    demo = OnlineDemo(os.getenv("DATABASE_URL", ""), os.getenv("STAFF_PASSWORD", ""))
    logging.disable(logging.NOTSET)
    print("BONHAFEN_START phase=Initialisierung kategorie=OK", flush=True)
    threading.Thread(target=cleanup_loop, args=(demo,), daemon=True).start()
    serve(application(demo, origin), host="0.0.0.0", port=port,
          max_request_body_size=4096, max_request_header_size=16384, threads=6)
