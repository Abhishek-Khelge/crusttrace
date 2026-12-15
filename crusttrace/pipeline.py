"""Post -> triage -> group -> incident -> investigation."""
from __future__ import annotations

import asyncio
import hashlib
import logging
from datetime import datetime

from . import investigate, store
from .memory import Trace
from .triage import ISSUE_FAMILY, related_complaints, triage_post

log = logging.getLogger("crusttrace.pipeline")
_tasks: set = set()


def spawn(coro):
    task = asyncio.create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return task


def normalize(post: dict) -> dict:
    post = dict(post)
    if not post.get("post_id"):
        post["post_id"] = "p_" + hashlib.sha1((post.get("text", "") + post.get("created_at", "")).encode()).hexdigest()[:10]
    post.setdefault("platform", "x")
    post.setdefault("created_at", datetime.now().astimezone().isoformat(timespec="seconds"))
    return post


async def process_post(post: dict) -> dict | None:
    """Full flow for one new post. Returns the incident if one was opened or updated."""
    try:
        label, trace = await triage_post(post)
    except Exception as exc:
        log.exception("triage failed")
        store.add_update(None, "info", f"Triage failed for {post['post_id']}: {exc}")
        return None
    if label["injection_suspected"]:
        store.add_update(None, "info", f"Post {post['post_id']} contains instructions aimed at the agent. "
                                       "Treated as data. No action taken.")
        return None
    if not label["is_complaint"]:
        return None
    if label["store_id"] == "unknown":
        store.add_update(None, "info", f"Complaint {post['post_id']} names no store. Kept for pattern checks only.")
        return None

    related = await related_complaints(label, trace)
    family = ISSUE_FAMILY.get(label["issue_type"], "food_quality")
    post_ids = sorted({r["id"] for r in related} | {post["post_id"]})
    case_shift_ids = sorted({f"{r['store']}-{r['date']}-{r['shift']}" for r in related}
                            | {f"{label['store_id']}-{label['shift_date']}-{label['shift']}"})
    existing = store.open_incident_for(label["store_id"], family)
    inc = existing or {"id": store.next_id("inc"), "created_at": store.now()}
    texts = []
    for pid in post_ids:
        p = store.get_post(pid)
        if p:
            texts.append(p.get("text", ""))
    inc.update({
        "store_id": label["store_id"], "issue_type": label["issue_type"], "issue_family": family,
        "post_ids": post_ids, "post_texts": texts, "case_shift_ids": case_shift_ids,
        "first_date": min(c.split("-")[2:5] and "-".join(c.split("-")[2:5]) for c in case_shift_ids),
        "reference_time": post.get("created_at"), "status": "investigating",
    })
    inc.pop("updates", None)
    inc.pop("actions", None)
    store.save_incident(inc)
    for pid in post_ids:
        store.set_post_incident(pid, inc["id"])
    await investigate.investigate(inc["id"])
    return store.get_incident(inc["id"])
