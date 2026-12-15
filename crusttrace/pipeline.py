"""Post -> triage -> group -> incident -> investigation.

Every step has a time limit so the UI never waits on a hung LLM or Cognee call: on a timeout the
incident is marked `error` with a plain reason, and the feed shows it.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from datetime import datetime

from . import investigate, memory, store
from .memory import Trace
from .triage import ISSUE_FAMILY, complaint_line, related_complaints, triage_post

log = logging.getLogger("crusttrace.pipeline")
_tasks: set = set()

TRIAGE_TIMEOUT = 45          # LLM label + Cognee store lookup
GROUP_TIMEOUT = 30           # Cognee recall of earlier complaints
INVESTIGATE_TIMEOUT = 150    # whole investigation, including subagents and verifier
REMEMBER_TIMEOUT = 180       # background write of the complaint into Cognee

# Running jobs, shown in the UI status bar: {job_id: {"id","label","stage","started"}}
JOBS: dict[str, dict] = {}


def spawn(coro):
    task = asyncio.create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return task


def jobs() -> list[dict]:
    now = time.time()
    return [{**j, "elapsed_s": round(now - j["t0"])} for j in JOBS.values()]


def _job(job_id: str, label: str, stage: str):
    j = JOBS.setdefault(job_id, {"id": job_id, "label": label, "t0": time.time(), "started": store.now()})
    j.update({"label": label, "stage": stage})


def normalize(post: dict) -> dict:
    post = dict(post)
    if not post.get("post_id"):
        post["post_id"] = "p_" + hashlib.sha1((post.get("text", "") + post.get("created_at", "")).encode()).hexdigest()[:10]
    post.setdefault("platform", "x")
    post.setdefault("created_at", datetime.now().astimezone().isoformat(timespec="seconds"))
    return post


async def process_post(post: dict) -> dict | None:
    pid = post["post_id"]
    try:
        return await _process(post)
    except Exception as exc:  # never leave a post stuck without telling the UI
        log.exception("pipeline failed for %s", pid)
        store.add_update(None, "info", f"Processing {pid} failed: {exc or type(exc).__name__}")
        return None
    finally:
        JOBS.pop(pid, None)


async def _process(post: dict) -> dict | None:
    """Full flow for one new post. Returns the incident if one was opened or updated."""
    pid = post["post_id"]
    received = store.now()
    _job(pid, f"Post {pid}", "triage: labelling the post and matching it to a store")
    try:
        label, trace = await asyncio.wait_for(triage_post(post, remember_now=False), TRIAGE_TIMEOUT)
    except asyncio.TimeoutError:
        store.add_update(None, "info", f"Triage of {pid} timed out after {TRIAGE_TIMEOUT}s (LLM or Cognee slow). "
                                       "Send the post again to retry.")
        return None
    except Exception as exc:
        log.exception("triage failed")
        store.add_update(None, "info", f"Triage failed for {pid}: {exc}")
        return None

    if label["injection_suspected"]:
        store.add_update(None, "info", f"Post {pid} contains instructions aimed at the agent. "
                                       "Treated as data. No action taken.")
        return None
    if not label["is_complaint"]:
        store.add_update(None, "info", f"Post {pid} is not a complaint. Nothing to investigate.")
        return None
    if not memory.enabled():
        return await _no_memory_incident(post, label, trace, received)
    if label["store_id"] == "unknown":
        store.add_update(None, "info", f"Complaint {pid} names no store. Kept for pattern checks only.")
        return None

    store.add_update(None, "info", f"Triaged {pid}: {label['issue_type']} complaint at {label['store_id']} "
                                   f"({label['shift_date']} {label['shift']}). Recalling earlier complaints from Cognee.")
    _job(pid, f"Post {pid}", "grouping: recalling earlier complaints from Cognee")
    try:
        related = await asyncio.wait_for(related_complaints(label, trace), GROUP_TIMEOUT)
    except Exception as exc:
        log.warning("grouping failed: %s", exc)
        store.add_update(None, "info", f"Could not recall earlier complaints for {pid} ({exc or 'timeout'}); "
                                       "investigating this post on its own.")
        related = []

    family = ISSUE_FAMILY.get(label["issue_type"], "food_quality")
    post_ids = sorted({r["id"] for r in related} | {pid})
    case_shift_ids = sorted({f"{r['store']}-{r['date']}-{r['shift']}" for r in related}
                            | {f"{label['store_id']}-{label['shift_date']}-{label['shift']}"})
    existing = store.open_incident_for(label["store_id"], family)
    inc = existing or {"id": store.next_id("inc"), "created_at": store.now()}
    texts = []
    for p_id in post_ids:
        p = store.get_post(p_id)
        if p:
            texts.append(p.get("text", ""))
    inc.update({
        "store_id": label["store_id"], "issue_type": label["issue_type"], "issue_family": family,
        "post_ids": post_ids, "post_texts": texts, "case_shift_ids": case_shift_ids,
        "first_date": min("-".join(c.split("-")[2:5]) for c in case_shift_ids),
        "reference_time": post.get("created_at"), "status": "investigating",
        "received_at": received, "trigger_post": pid, "error": None,
    })
    inc.pop("updates", None)
    inc.pop("actions", None)
    store.save_incident(inc)
    for p_id in post_ids:
        store.set_post_incident(p_id, inc["id"])

    _job(pid, f"Incident {inc['id']}", "investigating: memory, control diff, subagents, verifier")
    try:
        await asyncio.wait_for(investigate.investigate(inc["id"]), INVESTIGATE_TIMEOUT)
    except asyncio.TimeoutError:
        _fail(inc["id"], f"Investigation timed out after {INVESTIGATE_TIMEOUT}s (LLM or Cognee did not answer).")
    except Exception as exc:
        log.exception("investigation failed")
        _fail(inc["id"], f"Investigation failed: {exc or type(exc).__name__}")
    finally:
        JOBS.pop(pid, None)

    # Write the complaint into Cognee after the report so it never delays the first answer.
    spawn(_remember_complaint(post, label))
    return store.get_incident(inc["id"])


def _fail(inc_id: str, reason: str):
    inc = store.get_incident(inc_id) or {"id": inc_id}
    inc = {k: v for k, v in inc.items() if k not in ("updates", "actions")}
    inc["status"] = "error"
    inc["error"] = reason
    store.save_incident(inc)
    store.add_update(inc_id, "final", reason + " Try again, or check the server log.")


async def _remember_complaint(post: dict, label: dict):
    try:
        await asyncio.wait_for(memory.remember(complaint_line(post, label), "social_posts",
                                               node_set=[label["store_id"]]), REMEMBER_TIMEOUT)
    except Exception as exc:
        log.warning("complaint write failed: %s", exc)
        store.add_update(None, "info", f"Could not write {post['post_id']} into Cognee: {exc or 'timeout'}")


async def _no_memory_incident(post: dict, label: dict, trace: Trace, received: str) -> dict:
    """Memory OFF (ablation): the agent has no store aliases, shift logs, lots, owner notes or lessons,
    so it opens an incident it cannot resolve. Nothing is written to Cognee."""
    pid = post["post_id"]
    inc = {
        "id": store.next_id("inc"), "created_at": store.now(), "received_at": received, "trigger_post": pid,
        "store_id": label["store_id"], "issue_type": label["issue_type"],
        "issue_family": ISSUE_FAMILY.get(label["issue_type"], "food_quality"),
        "post_ids": [pid], "post_texts": [post.get("text", "")], "case_shift_ids": [],
        "mode": "control_diff", "memory_enabled": False, "status": "investigating",
    }
    store.save_incident(inc)
    store.set_post_incident(pid, inc["id"])
    store.add_update(inc["id"], "assessment", f"{label['issue_type']} complaint {pid}. Cognee memory is OFF: "
                                              "no store aliases, shift logs, lots, owner notes or lessons to check.")
    for ds, q in (("owner_memory", "What has the owner said recently?"),
                  ("incidents", "Lessons from past incidents"),
                  ("ops_records", "SHIFT / LOT / SUPPLIER records for the complaint shift")):
        if not any(e["dataset"] == ds for e in trace.items):
            trace.add(ds, q, "[memory disabled: Cognee OFF]")
    unresolved = [
        "Memory is off, so I cannot tell which store this is"
        + (f" beyond the name '{label['store_id']}'" if label["store_id"] != "unknown" else "") + ".",
        "No shift logs, ingredient lots or supplier records to compare.",
        "No owner notes or past lessons to check.",
    ]
    inc.update({
        "status": "reported", "cause": None, "unresolved": unresolved, "findings": [],
        "diff": {"case_shifts": [], "control_shifts": [], "differing": []},
        "evidence": trace.items, "verifier": {"verdict": None, "checks": []},
        "graph": {"nodes": [{"id": f"post_{pid}", "label": f"Complaint {pid}", "type": "Complaint", "highlight": True}],
                  "edges": []},
        "lessons_used": "", "owner_notes_used": "",
    })
    store.save_incident(inc)
    store.add_update(inc["id"], "final", "I cannot name a cause: with Cognee memory off I have no records to "
                                         "link this complaint to a shift, lot, supplier or piece of equipment.")
    return store.get_incident(inc["id"])
