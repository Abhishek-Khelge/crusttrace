"""SQLite for job state only (queue rows, incident status, actions, updates).
Facts the agents reason over live in Cognee, not here."""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone

from . import config

_local = threading.local()


def db() -> sqlite3.Connection:
    conn = getattr(_local, "conn", None)
    if conn is None:
        conn = sqlite3.connect(config.DB_PATH, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS posts (post_id TEXT PRIMARY KEY, body TEXT, label TEXT, status TEXT,
                incident_id TEXT, received_at TEXT);
            CREATE TABLE IF NOT EXISTS incidents (id TEXT PRIMARY KEY, body TEXT, status TEXT, created_at TEXT);
            CREATE TABLE IF NOT EXISTS updates (id INTEGER PRIMARY KEY AUTOINCREMENT, incident_id TEXT, ts TEXT,
                kind TEXT, text TEXT);
            CREATE TABLE IF NOT EXISTS actions (id TEXT PRIMARY KEY, incident_id TEXT, kind TEXT, status TEXT,
                title TEXT, body TEXT, created_at TEXT);
            CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
            """
        )
        _local.conn = conn
    return conn


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# posts -----------------------------------------------------------------

def save_post(post: dict) -> bool:
    """Returns False when the post_id is already known (retries are safe)."""
    cur = db().execute("SELECT 1 FROM posts WHERE post_id=?", (post["post_id"],))
    if cur.fetchone():
        return False
    db().execute("INSERT INTO posts VALUES (?,?,?,?,?,?)",
                 (post["post_id"], json.dumps(post), None, "queued", None, now()))
    db().commit()
    return True


def set_post_label(post_id: str, label: dict, status: str = "triaged"):
    db().execute("UPDATE posts SET label=?, status=? WHERE post_id=?", (json.dumps(label), status, post_id))
    db().commit()


def set_post_incident(post_id: str, incident_id: str):
    db().execute("UPDATE posts SET incident_id=?, status='grouped' WHERE post_id=?", (incident_id, post_id))
    db().commit()


def get_post(post_id: str) -> dict | None:
    r = db().execute("SELECT * FROM posts WHERE post_id=?", (post_id,)).fetchone()
    return _post_row(r) if r else None


def list_posts(limit: int = 60) -> list[dict]:
    rows = db().execute("SELECT * FROM posts ORDER BY received_at DESC, rowid DESC LIMIT ?", (limit,)).fetchall()
    return [_post_row(r) for r in rows]


def _post_row(r) -> dict:
    p = json.loads(r["body"])
    p["label"] = json.loads(r["label"]) if r["label"] else None
    p["status"] = r["status"]
    p["incident_id"] = r["incident_id"]
    return p


# incidents ---------------------------------------------------------------

def next_id(prefix: str) -> str:
    key = f"seq_{prefix}"
    r = db().execute("SELECT v FROM kv WHERE k=?", (key,)).fetchone()
    n = int(r["v"]) + 1 if r else 1
    db().execute("INSERT OR REPLACE INTO kv VALUES (?,?)", (key, str(n)))
    db().commit()
    return f"{prefix}_{n}"


def save_incident(inc: dict):
    db().execute("INSERT OR REPLACE INTO incidents VALUES (?,?,?,?)",
                 (inc["id"], json.dumps(inc, default=str), inc.get("status", "investigating"),
                  inc.get("created_at") or now()))
    db().commit()


def get_incident(inc_id: str) -> dict | None:
    r = db().execute("SELECT body FROM incidents WHERE id=?", (inc_id,)).fetchone()
    if not r:
        return None
    inc = json.loads(r["body"])
    inc["updates"] = list_updates(inc_id)
    inc["actions"] = list_actions(inc_id)
    return inc


def list_incidents() -> list[dict]:
    rows = db().execute("SELECT body FROM incidents ORDER BY created_at DESC").fetchall()
    out = []
    for r in rows:
        i = json.loads(r["body"])
        cause = i.get("cause") or {}
        out.append({"id": i["id"], "store_id": i.get("store_id"), "issue_type": i.get("issue_type"),
                    "status": i.get("status"), "cause_label": cause.get("label"),
                    "verdict": cause.get("verdict"), "created_at": i.get("created_at")})
    return out


def open_incident_for(store_id: str, issue_family: str) -> dict | None:
    for summary in list_incidents():
        if summary["store_id"] == store_id and summary["status"] in ("investigating", "reported"):
            inc = get_incident(summary["id"])
            # Eval incidents stay queryable for debugging but must never absorb a live post.
            if inc and not inc.get("eval") and inc.get("issue_family") == issue_family:
                return inc
    return None


# updates + actions -------------------------------------------------------

def add_update(incident_id: str | None, kind: str, text: str):
    db().execute("INSERT INTO updates (incident_id, ts, kind, text) VALUES (?,?,?,?)",
                 (incident_id, now(), kind, text))
    db().commit()


def list_updates(incident_id: str | None = None, limit: int = 100) -> list[dict]:
    if incident_id:
        rows = db().execute("SELECT * FROM updates WHERE incident_id=? ORDER BY id DESC LIMIT ?",
                            (incident_id, limit)).fetchall()
    else:
        rows = db().execute("SELECT * FROM updates ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def add_action(incident_id: str, kind: str, status: str, title: str, body: str) -> dict:
    act_id = next_id("act")
    db().execute("INSERT INTO actions VALUES (?,?,?,?,?,?,?)",
                 (act_id, incident_id, kind, status, title, body, now()))
    db().commit()
    return {"id": act_id, "incident_id": incident_id, "kind": kind, "status": status, "title": title, "body": body}


def list_actions(incident_id: str | None = None) -> list[dict]:
    if incident_id:
        rows = db().execute("SELECT * FROM actions WHERE incident_id=? ORDER BY created_at", (incident_id,)).fetchall()
    else:
        rows = db().execute("SELECT * FROM actions ORDER BY created_at DESC").fetchall()
    return [dict(r) for r in rows]


def set_action_status(act_id: str, status: str):
    db().execute("UPDATE actions SET status=? WHERE id=?", (status, act_id))
    db().commit()


def get_action(act_id: str) -> dict | None:
    r = db().execute("SELECT * FROM actions WHERE id=?", (act_id,)).fetchone()
    return dict(r) if r else None


def kv_get(k: str, default=None):
    r = db().execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
    return r["v"] if r else default


def kv_set(k: str, v: str):
    db().execute("INSERT OR REPLACE INTO kv VALUES (?,?)", (k, v))
    db().commit()
