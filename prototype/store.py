"""Persistent corpus, run history, roles and the simulated ticket register."""

import csv
import hashlib
import io
import json
import os
import sqlite3
import struct
import subprocess
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("PROTOTYPE_DATA", ROOT / "var" / "prototype"))
USERS = {
    "operator": ("operator", None),
    "maintenance": ("reviewer", "Maintenance"),
    "quality": ("reviewer", "Quality"),
    "hse": ("reviewer", "HSE"),
    "specialist": ("reviewer", "Specialist"),
    "admin": ("admin", None),
}
ROLES = ("operator", "reviewer", "admin")
TEAMS = ("Maintenance", "Quality", "HSE", "Specialist")
SOURCE_TYPES = ("Manual", "Procedure", "Work order", "Operator log",
                "Quality record", "Safety checklist", "Reference", "Dataset")
TOOLS = {
    "find_tickets": ("Search demo tickets", "read"),
    "create_ticket": ("Create demo ticket", "write"),
    "machine_status": ("Inspect workplace status", "read"),
    "schedule_inspection": ("Schedule a maintenance inspection", "write"),
    "place_quality_hold": ("Record a quality hold", "write"),
    "start_machine": ("Start a simulated machine", "write"),
    "stop_machine": ("Stop a simulated machine", "write"),
}
DEMO_COLLECTION = "MX-240 demo"
UPLOAD_LIMIT = 10 * 1024 * 1024

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, collection TEXT NOT NULL,
    digest TEXT NOT NULL, body BLOB NOT NULL, status TEXT NOT NULL DEFAULT 'queued',
    error TEXT, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(name, collection, digest)
);
CREATE TABLE IF NOT EXISTS chunks (
    id TEXT PRIMARY KEY, doc TEXT NOT NULL REFERENCES documents(id),
    location TEXT NOT NULL, text TEXT NOT NULL, vector BLOB NOT NULL, model TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS chunks_doc ON chunks(doc);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL, question TEXT NOT NULL,
    status TEXT NOT NULL, team TEXT, payload TEXT NOT NULL,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, mode TEXT NOT NULL DEFAULT 'study'
);
CREATE INDEX IF NOT EXISTS runs_queue ON runs(status, team);
CREATE TABLE IF NOT EXISTS tickets (
    id TEXT PRIMARY KEY, run TEXT UNIQUE NOT NULL REFERENCES runs(id),
    team TEXT NOT NULL, asset TEXT NOT NULL, summary TEXT NOT NULL,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS demo_machines (
    asset TEXT PRIMARY KEY, name TEXT NOT NULL, cell TEXT NOT NULL,
    state TEXT NOT NULL, inspection TEXT NOT NULL, quality TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS demo_activity (
    run TEXT PRIMARY KEY REFERENCES runs(id), asset TEXT NOT NULL REFERENCES demo_machines(asset),
    kind TEXT NOT NULL, note TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY, username TEXT NOT NULL, expires INTEGER NOT NULL
);
"""


@contextmanager
def database():
    DATA.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DATA / "prototype.sqlite3", timeout=20)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    try:
        with db:
            yield db
    finally:
        db.close()


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def initialize():
    with database() as db:
        db.execute("PRAGMA journal_mode = WAL")
        db.executescript(SCHEMA)
        columns = {row["name"] for row in db.execute("PRAGMA table_info(runs)")}
        if "mode" not in columns:
            db.execute("ALTER TABLE runs ADD COLUMN mode TEXT NOT NULL DEFAULT 'study'")
            db.execute("""UPDATE runs SET mode='demo' WHERE
                          json_extract(payload,'$.proposal.intent') IN ('find_tickets','create_ticket')
                          OR EXISTS (SELECT 1 FROM json_each(runs.payload,'$.sources')
                                     WHERE json_extract(value,'$.collection')=?)""", (DEMO_COLLECTION,))
        db.execute("CREATE INDEX IF NOT EXISTS runs_mode_created ON runs(mode,created)")
        db.executemany("INSERT OR IGNORE INTO demo_machines VALUES(?,?,?,?,?,?)", [
            ("MX-240-A", "CNC machining centre", "Cell 01", "Stopped", "Awaiting inspection", "Under assessment"),
            ("MX-240-B", "CNC machining centre", "Cell 02", "Idle", "None scheduled", "Released"),
        ])
        db.execute("UPDATE documents SET status='queued' WHERE status='indexing'")
        interrupted = db.execute("SELECT * FROM runs WHERE status='running'").fetchall()
        for row in interrupted:
            run = unpack(row)
            run.update(status="review", team="Specialist",
                       message="Processing was interrupted. A specialist can review this request.")
            run.pop("progress", None)
            run["events"].append({"stage": "Decision", "summary": "Processing interrupted",
                                  "details": {"rule": "interrupted"}})
            save_run(db, run)
    seed = ROOT / "data" / "storkmind"
    for path in sorted(seed.glob("*.pdf")):
        types = dict(zip(("D1", "D2", "D3", "D4", "D5", "D6"), SOURCE_TYPES))
        enqueue(path.name, types.get(path.name[:2], "Reference"), DEMO_COLLECTION, path.read_bytes())


def enqueue(name, kind, collection, body):
    if Path(name).name != name or len(name) > 240 or Path(name).suffix.lower() not in (".pdf", ".csv", ".json"):
        raise ValueError("Choose a PDF, CSV, or JSON file with a valid filename.")
    if not 0 < len(body) <= UPLOAD_LIMIT:
        raise ValueError("Choose a file between 1 byte and 10 MiB.")
    if kind not in SOURCE_TYPES or not 1 <= len(collection) <= 64:
        raise ValueError("Choose a source type and enter a collection name.")
    digest = hashlib.sha256(body).hexdigest()
    with database() as db:
        db.execute(
            "INSERT OR IGNORE INTO documents(id,name,kind,collection,digest,body) VALUES(?,?,?,?,?,?)",
            (uuid4().hex, name, kind, collection, digest, body),
        )
        return dict(db.execute("SELECT id,name,status FROM documents WHERE name=? AND collection=? AND digest=?",
                               (name, collection, digest)).fetchone())


def source_units(name, body):
    suffix = Path(name).suffix.lower()
    if suffix == ".pdf":
        completed = subprocess.run(
            ["pdftotext", "-layout", "-enc", "UTF-8", "-", "-"], input=body,
            capture_output=True, timeout=30, check=True,
        )
        for page, text in enumerate(completed.stdout.decode().split("\f"), 1):
            if text.strip():
                yield f"Page {page}", text
        return

    text = body.decode("utf-8-sig")
    if suffix == ".csv":
        rows = csv.DictReader(io.StringIO(text, newline=""), strict=True)
        if not rows.fieldnames or any(not name.strip() for name in rows.fieldnames):
            raise ValueError("CSV needs a header with named columns.")
    else:
        data = json.loads(text)
        rows = data if isinstance(data, list) else [data]
    for number, row in enumerate(rows, 1):
        if not isinstance(row, dict) or None in row:
            raise ValueError("Use JSON objects or CSV records matching the header.")
        record = {
            key: "[blank]" if value is None or value == "" else value
            for key, value in row.items()
        }
        yield f"Record {number}", encode(record)


def split_text(text, size=580, overlap=95):
    # Same word-boundary and overlap approach as PdfProcessor. Keep each page or record separate.
    text = " ".join(text.split())
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            boundary = text.rfind(" ", start + size // 2, end)
            if boundary != -1:
                end = boundary
        yield text[start:end].strip()
        if end == len(text):
            break
        start = end - overlap
        if text[start - 1] != " ":
            boundary = text.find(" ", start, end)
            if boundary != -1:
                start = boundary + 1


def index_document(db_id, ollama):
    with database() as db:
        row = db.execute("SELECT name,body,kind FROM documents WHERE id=?", (db_id,)).fetchone()
        db.execute("UPDATE documents SET status='indexing', error=NULL WHERE id=?", (db_id,))
    try:
        chunks = [(location, chunk) for location, text in source_units(row["name"], row["body"])
                  for chunk in split_text(text)]
        if not chunks:
            raise ValueError("No extractable text or records. Scanned PDFs need a text layer.")
        if len(chunks) > 5000:
            raise ValueError("This file creates more than 5,000 chunks. Split it into smaller files.")
        entries = []
        for offset in range(0, len(chunks), 32):
            batch = chunks[offset:offset + 32]
            vectors = ollama.embed(
                [f"title: {row['name']} | text: {text}" for _, text in batch]
            )
            for number, ((location, text), vector) in enumerate(zip(batch, vectors, strict=True), offset + 1):
                entries.append((f"{db_id}-{number}", db_id, location, text,
                                struct.pack(f"<{len(vector)}f", *vector), ollama.embedding))
        with database() as db:
            db.execute("DELETE FROM chunks WHERE doc=?", (db_id,))
            db.executemany("INSERT INTO chunks VALUES(?,?,?,?,?,?)", entries)
            db.execute("UPDATE documents SET status='ready' WHERE id=?", (db_id,))
    except (ValueError, OSError, subprocess.SubprocessError, RuntimeError) as error:
        message = str(error)[:350]
        with database() as db:
            db.execute("UPDATE documents SET status='failed',error=? WHERE id=?", (message, db_id))


def settings(db):
    defaults = {
        "threshold": 0.8,
        "draft_threshold": 0.5,
        "publish_threshold": 0.8,
        "collections": {DEMO_COLLECTION: list(ROLES)},
        "tools": {name: {"enabled": True, "roles": list(ROLES), "approval": mode == "write"}
                  for name, (_, mode) in TOOLS.items()},
    }
    saved = db.execute("SELECT value FROM settings WHERE key='policy'").fetchone()
    if saved:
        policy = json.loads(saved["value"])
        return {**defaults, **policy, "tools": {**defaults["tools"], **policy["tools"]}}
    return defaults


def role_can_read(policy, role, collection):
    return role == "admin" or role in policy["collections"].get(collection, [])


def tool_allowed(policy, role, name):
    tool = policy["tools"].get(name)
    return bool(tool and tool["enabled"] and role in tool["roles"])


def unpack(row):
    run = json.loads(row["payload"])
    return {**run, **{key: row[key] for key in ("id", "owner", "question", "status", "team", "created", "mode")}}


def save_run(db, run):
    columns = ("id", "owner", "question", "status", "team", "created", "mode")
    payload = encode({key: value for key, value in run.items() if key not in columns})
    db.execute(
        """INSERT INTO runs(id,owner,question,status,team,mode,payload) VALUES(?,?,?,?,?,?,?)
           ON CONFLICT(id) DO UPDATE SET status=excluded.status, team=excluded.team, payload=excluded.payload""",
        (run["id"], run["owner"], run["question"], run["status"], run["team"], run["mode"], payload),
    )
