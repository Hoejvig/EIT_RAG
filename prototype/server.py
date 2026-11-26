"""Local HTTP API and single-origin frontend for the prototype."""

import hmac
import json
import logging
import os
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import agent, store, workplace
from .ollama import ModelError, Ollama

WEB = Path(__file__).resolve().parent / "web"
PAGES = {"/", "/review", "/demo", "/demo/", "/demo/review"}
ASSETS = {"/app.js": ("app.js", "text/javascript"),
          "/styles.css": ("styles.css", "text/css")}
PASSWORDS = {
    name: os.environ.get(f"DEMO_{name.upper()}_PASSWORD", f"demo-{name}") for name in store.USERS
}
OLLAMA = Ollama()
POOL = ThreadPoolExecutor(max_workers=2)
CAPACITY = threading.BoundedSemaphore(8)
INDEX_WAKE = threading.Event()
MODEL_STATE = {"ready": False, "message": "Checking Ollama", "models": OLLAMA.models}
SESSION_SECONDS = 12 * 60 * 60


class APIError(Exception):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)


def indexing_loop():
    while True:
        try:
            missing = OLLAMA.missing()
        except ModelError:
            missing = OLLAMA.models
            message = "Waiting for Ollama"
        else:
            message = (
                f"Waiting for {', '.join(missing)}. Check docker compose logs models."
                if missing else "Models ready"
            )
        MODEL_STATE.update(ready=not missing, message=message)
        if not missing:
            with store.database() as db:
                item = db.execute("SELECT id FROM documents WHERE status='queued' ORDER BY created,id LIMIT 1").fetchone()
            if item:
                store.index_document(item["id"], OLLAMA)
                continue
        INDEX_WAKE.wait(5)
        INDEX_WAKE.clear()


def run_in_background(run):
    try:
        agent.execute_request(run, OLLAMA)
    except Exception:
        logging.exception("Agent run %s failed", run["id"])
        agent.handover(run, "Processing failed. A specialist can review this case.", "processing_error")
    finally:
        CAPACITY.release()


def can_view(db, run, username):
    role, team = store.USERS[username]
    if role == "admin":
        return True
    if run["owner"] != username and not (role == "reviewer" and run["team"] == team):
        return False
    policy = store.settings(db)
    return all(store.role_can_read(policy, role, item["collection"]) for item in run["sources"])


def view_run(run, technical, reveal_draft=True):
    if technical:
        if not reveal_draft:
            events = []
            for event in run["events"]:
                details = event["details"]
                if event["stage"] == "Qwen generation":
                    details = {key: value for key, value in details.items() if key != "draft"}
                elif event["stage"] == "Claim verification":
                    checks = [{key: value for key, value in check.items() if key not in ("claim", "input")}
                              for check in details["checks"]]
                    details = {**details, "checks": checks}
                events.append({**event, "details": details})
            return {**run, "events": events}
        return run
    hidden = {"events", "proposal", "owner"}
    result = {key: value for key, value in run.items() if key not in hidden}
    sources = {claim["source"] for claim in run["claims"]}
    result["sources"] = [{key: value for key, value in source.items() if key != "similarity"}
                         for source in run["sources"] if not sources or source["id"] in sources]
    return result


def health(mode="study"):
    status = dict(MODEL_STATE)
    if status["ready"] and mode == "demo":
        with store.database() as db:
            seed_pending = db.execute(
                """SELECT COUNT(*) FROM documents
                   WHERE collection=? AND status IN ('queued','indexing')""", (store.DEMO_COLLECTION,)
            ).fetchone()[0]
        if seed_pending:
            status.update(ready=False, message=f"Indexing MX-240 demo files ({seed_pending} remaining)")
    return status


def validate_policy(value):
    if not isinstance(value, dict):
        raise ValueError("Expected a policy object.")
    thresholds = {key: value.get(key, default) for key, default in (
        ("threshold", None), ("draft_threshold", 0.5), ("publish_threshold", 0.8)
    )}
    if any(type(score) not in (int, float) or not 0 <= score <= 1 for score in thresholds.values()):
        raise ValueError("Thresholds must be between 0 and 1.")
    if thresholds["draft_threshold"] > thresholds["publish_threshold"]:
        raise ValueError("The final verification threshold must be at least the draft threshold.")

    def roles(items):
        if not isinstance(items, list) or any(role not in store.ROLES for role in items):
            raise ValueError("Select valid roles.")
        return list(dict.fromkeys(items))

    raw_collections = value.get("collections")
    if not isinstance(raw_collections, dict):
        raise ValueError("Expected collection permissions.")
    collections = {}
    for collection, permitted in raw_collections.items():
        if not 1 <= len(collection.strip()) <= 64:
            raise ValueError("Collection names must be between 1 and 64 characters.")
        collections[collection] = roles(permitted)
    raw_tools = value.get("tools")
    if not isinstance(raw_tools, dict) or set(raw_tools) != set(store.TOOLS):
        raise ValueError("Expected configuration for the built-in tools.")
    tools = {}
    for name, option in raw_tools.items():
        if not isinstance(option, dict) or type(option.get("enabled")) is not bool or type(option.get("approval")) is not bool:
            raise ValueError("Tool settings require enabled and approval flags.")
        tools[name] = {"enabled": option["enabled"], "roles": roles(option.get("roles")),
                       "approval": store.TOOLS[name][1] == "write" or option["approval"]}
    return {**thresholds, "collections": collections, "tools": tools}


class Handler(BaseHTTPRequestHandler):
    server_version = "EIT-RAG"
    protocol_version = "HTTP/1.0"

    def setup(self):
        super().setup()
        self.connection.settimeout(20)

    def do_GET(self):
        self.dispatch()

    def do_POST(self):
        self.dispatch()

    def write_response(self, status, content, mime, headers=None):
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(content)

    def json_response(self, value, status=200, headers=None):
        self.write_response(status, store.encode(value).encode(), "application/json", headers)

    def body(self, limit=128 * 1024):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise APIError(400, "Invalid Content-Length.") from None
        if not 0 < length <= limit:
            raise APIError(413 if length > limit else 400, "Request body is empty or too large.")
        return self.rfile.read(length)

    def json_body(self):
        if self.headers.get_content_type() != "application/json":
            raise APIError(415, "Use application/json.")
        value = json.loads(self.body())
        if not isinstance(value, dict):
            raise ValueError("Expected a JSON object.")
        return value

    def session(self):
        parsed = SimpleCookie()
        parsed.load(self.headers.get("Cookie", ""))
        cookie = parsed.get("eit_session")
        return cookie.value if cookie and len(cookie.value) < 128 else ""

    def require_user(self, required_role=None):
        with store.database() as db:
            row = db.execute("SELECT username FROM sessions WHERE token=? AND expires>?",
                             (self.session(), int(time.time()))).fetchone()
        if row is None:
            raise APIError(401, "Sign in first.")
        username = row["username"]
        if required_role and store.USERS[username][0] != required_role:
            raise APIError(403, "This view requires a different role.")
        return username

    def dispatch(self):
        path = urlsplit(self.path)
        if self.command == "GET" and (path.path in PAGES or path.path in ASSETS):
            filename, mime = ASSETS.get(path.path, ("index.html", "text/html"))
            self.write_response(200, (WEB / filename).read_bytes(), mime)
            return
        try:
            if self.command == "POST" and self.headers.get("X-EIT-Request") != "1":
                raise APIError(403, "Missing application request header.")
            self.route(path.path, parse_qs(path.query))
        except APIError as error:
            self.json_response({"error": str(error)}, error.status)
        except (ValueError, UnicodeError) as error:
            self.json_response({"error": str(error)}, 400)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            logging.exception("Request failed")
            self.json_response({"error": "The server could not complete this request."}, 500)

    def login(self):
        body = self.json_body()
        username, password = body.get("username"), body.get("password")
        if (not isinstance(username, str) or not isinstance(password, str) or username not in PASSWORDS
                or not hmac.compare_digest(password.encode(), PASSWORDS[username].encode())):
            raise APIError(401, "Incorrect username or password.")
        token = secrets.token_urlsafe(32)
        with store.database() as db:
            db.execute("DELETE FROM sessions WHERE expires<=? OR token=?", (int(time.time()), self.session()))
            db.execute("INSERT INTO sessions VALUES(?,?,?)", (token, username, int(time.time()) + SESSION_SECONDS))
        self.json_response(identity(username), headers={"Set-Cookie": self.session_cookie(token, SESSION_SECONDS)})

    def session_cookie(self, token, seconds):
        secure = "; Secure" if os.environ.get("DEMO_SECURE_COOKIE") == "1" else ""
        return f"eit_session={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={seconds}{secure}"

    def route(self, path, query):
        mode = "demo" if path.startswith("/api/demo/") else "study"
        if mode == "demo":
            path = "/api/" + path.removeprefix("/api/demo/")
            if path == "/api/workplace" and self.command == "GET":
                self.require_user()
                with store.database() as db:
                    return self.json_response(workplace.snapshot(db))
            if path not in ("/api/health", "/api/runs") and not path.startswith("/api/runs/"):
                raise APIError(404, "Demo API route not found.")
        if path == "/api/health" and self.command == "GET":
            return self.json_response(health(mode))
        if path == "/api/login" and self.command == "POST":
            return self.login()
        if path == "/api/logout" and self.command == "POST":
            with store.database() as db:
                db.execute("DELETE FROM sessions WHERE token=?", (self.session(),))
            return self.json_response({"ok": True}, headers={"Set-Cookie": self.session_cookie("", 0)})
        if path == "/api/me" and self.command == "GET":
            return self.json_response(identity(self.require_user()))
        if path == "/api/runs":
            return self.runs(self.require_user(), mode)
        if path.startswith("/api/runs/"):
            parts = path.split("/")
            if len(parts) == 4 or (len(parts) == 5 and parts[4] == "review"):
                return self.run_detail(self.require_user(), parts[3], len(parts) == 5, mode)
        if path == "/api/admin/policy":
            self.require_user("admin")
            return self.policy()
        if path == "/api/admin/documents":
            self.require_user("admin")
            return self.documents(query)
        if path.startswith("/api/admin/documents/"):
            self.require_user("admin")
            parts = path.split("/")
            if len(parts) == 5 or (len(parts) == 6 and parts[5] == "retry"):
                return self.document(parts[4], len(parts) == 6, query)
        raise APIError(404, "Page or API route not found.")

    def runs(self, username, mode):
        if self.command == "POST":
            question = self.json_body().get("question")
            if not isinstance(question, str) or not 1 <= len(question.strip()) <= 1200:
                raise ValueError("Enter a request between 1 and 1,200 characters.")
            status = health(mode)
            if not status["ready"]:
                raise APIError(503, status["message"])
            if not CAPACITY.acquire(blocking=False):
                raise APIError(429, "The request queue is full. Try again shortly.")
            try:
                run = agent.new_run(username, question.strip(), mode)
                initial = view_run(run, False)
                POOL.submit(run_in_background, run)
            except Exception:
                CAPACITY.release()
                raise
            return self.json_response(initial, 202)

        role, team = store.USERS[username]
        with store.database() as db:
            if role == "admin":
                rows = db.execute("SELECT * FROM runs WHERE mode=? ORDER BY created DESC LIMIT 100", (mode,))
            else:
                rows = db.execute(
                    "SELECT * FROM runs WHERE mode=? AND (owner=? OR team=?) ORDER BY created DESC LIMIT 100",
                    (mode, username, team),
                )
            runs = []
            for row in rows:
                run = store.unpack(row)
                if can_view(db, run, username):
                    runs.append({key: run[key] for key in ("id", "owner", "question", "status", "team", "created")})
        return self.json_response(runs)

    def run_detail(self, username, run_id, review, mode):
        role, team = store.USERS[username]
        if review:
            if self.command != "POST":
                raise APIError(405, "Use POST to record a review.")
            if role not in ("admin", "reviewer"):
                raise APIError(403, "Only reviewers can decide requests.")
            body = self.json_body()
            approved, note = body.get("approved"), body.get("note")
            if type(approved) is not bool or not isinstance(note, str) or not 1 <= len(note.strip()) <= 1500:
                raise ValueError("Choose approve or reject and enter a review note.")
        with store.database() as db:
            if review:
                db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM runs WHERE id=? AND mode=?", (run_id, mode)).fetchone()
            if row is None or not can_view(db, store.unpack(row), username):
                raise APIError(404, "Request not found.")
            run = store.unpack(row)
            if review:
                if run["owner"] == username or (role != "admin" and team != run["team"]):
                    raise APIError(403, "A reviewer assigned to this request must decide it.")
                if run["status"] != "review":
                    raise APIError(409, "This request has already been decided or is still running.")
                try:
                    agent.review_run(db, run, username, approved, note.strip())
                except ValueError as error:
                    raise APIError(409, str(error)) from error
            elif self.command != "GET":
                raise APIError(405, "Use GET to view a request.")
        return self.json_response(view_run(run, role != "operator" or mode == "demo",
                                           reveal_draft=role != "operator"))

    def policy(self):
        with store.database() as db:
            if self.command == "POST":
                value = validate_policy(self.json_body())
                db.execute("INSERT OR REPLACE INTO settings VALUES('policy',?)", (store.encode(value),))
            value = store.settings(db)
        return self.json_response({"policy": value, "roles": store.ROLES, "tools": store.TOOLS})

    def documents(self, query):
        if self.command == "POST":
            name = query.get("name", [""])[0]
            collection = query.get("collection", [""])[0].strip()
            kind = query.get("kind", [""])[0]
            if collection.casefold() == store.DEMO_COLLECTION.casefold():
                raise ValueError("Choose a different collection name. The bundled demo collection is reserved.")
            result = store.enqueue(name, kind, collection, self.body(store.UPLOAD_LIMIT))
            INDEX_WAKE.set()
            return self.json_response(result, 202)
        with store.database() as db:
            rows = db.execute(
                """SELECT d.id,d.name,d.kind,d.collection,d.status,d.error,d.created,
                          COUNT(c.id) AS chunks FROM documents d LEFT JOIN chunks c ON c.doc=d.id
                   GROUP BY d.id ORDER BY d.created DESC,d.name"""
            )
            documents = [dict(row) for row in rows]
        return self.json_response({"documents": documents, "types": store.SOURCE_TYPES})

    def document(self, doc_id, retry, query):
        with store.database() as db:
            row = db.execute("SELECT id,name,status FROM documents WHERE id=?", (doc_id,)).fetchone()
            if row is None:
                raise APIError(404, "Document not found.")
            if retry:
                if self.command != "POST":
                    raise APIError(405, "Use POST to queue indexing.")
                changed = db.execute(
                    "UPDATE documents SET status='queued',error=NULL WHERE id=? AND status IN ('failed','ready')",
                    (doc_id,),
                ).rowcount
                if not changed:
                    raise APIError(409, "The document is already queued or indexing.")
            else:
                if self.command != "GET":
                    raise APIError(405, "Use GET to view a document.")
                start = max(0, int(query.get("start", ["0"])[0]))
                chunks = [dict(chunk) for chunk in db.execute(
                    "SELECT id,location,text FROM chunks WHERE doc=? ORDER BY rowid LIMIT 31 OFFSET ?", (doc_id, start)
                )]
        if retry:
            INDEX_WAKE.set()
            return self.json_response({"status": "queued"}, 202)
        return self.json_response({"document": dict(row), "chunks": chunks[:30], "more": len(chunks) > 30})


def identity(username):
    role, team = store.USERS[username]
    return {"username": username, "role": role, "team": team}


def main():
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
    store.initialize()
    with store.database() as db:
        db.execute("""UPDATE documents SET status='queued',error=NULL WHERE status='ready'
                      AND EXISTS (SELECT 1 FROM chunks WHERE doc=documents.id AND model<>?)""",
                   (OLLAMA.embedding,))
    threading.Thread(target=indexing_loop, name="indexer", daemon=True).start()
    address = os.environ.get("PROTOTYPE_BIND", "127.0.0.1")
    port = int(os.environ.get("PROTOTYPE_PORT", "8080"))
    with ThreadingHTTPServer((address, port), Handler) as server:
        logging.info("EIT RAG listening on %s:%d", address, port)
        server.serve_forever()


if __name__ == "__main__":
    main()
