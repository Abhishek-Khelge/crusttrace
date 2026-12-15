"""FastAPI app: API + UI. Run: uvicorn crusttrace.app:app --port 8000

Every endpoint that waits on an LLM or Cognee has a time limit and answers with a clear error
(HTTP 504) instead of hanging the demo.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel

from . import actions, config, memory, owner, pipeline, social, store

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("crusttrace.app")
app = FastAPI(title="CrustTrace")

CHAT_TIMEOUT = 200       # recall + extract run together, then the permanent write, then the reply
FEEDBACK_TIMEOUT = 200   # lesson writer + permanent write
ASK_TIMEOUT = 90
GRAPH_TIMEOUT = 60
PULL_TIMEOUT = 30
STARTED = store.now()


class PostIn(BaseModel):
    post_id: str | None = None
    platform: str = "x"
    text: str
    author_hash: str | None = None
    created_at: str | None = None
    url: str | None = None


class FeedbackIn(BaseModel):
    verdict: str
    note: str = ""


class ChatIn(BaseModel):
    session_id: str
    message: str


class AskIn(BaseModel):
    question: str


class SettingsIn(BaseModel):
    mode: str | None = None
    memory_enabled: bool | None = None


class PullIn(BaseModel):
    query: str = "\"Slice & Co\" pizza"


class SimulateIn(BaseModel):
    post_id: str | None = None   # send this live post instead of the next one
    again: bool = False          # send a post that was already sent, under a new id


async def _limit(coro, seconds: int, what: str):
    try:
        return await asyncio.wait_for(coro, seconds)
    except asyncio.TimeoutError:
        raise HTTPException(504, f"{what} took longer than {seconds}s (LLM or Cognee is slow). Try again.")


@app.on_event("startup")
async def startup():
    await memory.setup()
    # A restart kills running investigations: mark them so the UI does not spin forever.
    for summary in store.list_incidents():
        if summary["status"] == "investigating":
            inc = store.get_incident(summary["id"]) or {}
            inc = {k: v for k, v in inc.items() if k not in ("updates", "actions")}
            inc.update({"status": "error", "error": "Interrupted by a server restart. Send the post again."})
            store.save_incident(inc)
            store.add_update(inc["id"], "final", "Investigation interrupted by a server restart. Send the post again.")
    _refresh_graph()  # warm the graph page (about 30 s) so the Graph button opens at once
    store.add_update(None, "info", "CrustTrace started. Memory lives in Cognee on disk; owner notes and lessons "
                                   "from before the restart are still there.")


@app.get("/")
async def index():
    return FileResponse(config.ROOT / "ui" / "index.html", headers={"Cache-Control": "no-store"})


@app.get("/api/health")
async def health():
    s = config.load_settings()
    return {"ok": True, "started": STARTED, "memory_enabled": s["memory_enabled"], "mock_llm": config.MOCK_LLM,
            "mock_memory": config.MOCK_MEMORY, "jobs": pipeline.jobs()}


@app.get("/api/feed")
async def feed():
    return {"posts": store.list_posts(), "incidents": [i for i in store.list_incidents() if not i["id"].startswith("eval")],
            "updates": store.list_updates(), "settings": config.load_settings(),
            "jobs": pipeline.jobs(), "started": STARTED, "server_time": store.now(),
            "mock": {"llm": config.MOCK_LLM, "memory": config.MOCK_MEMORY}}


@app.post("/api/posts")
async def new_post(body: PostIn):
    post = pipeline.normalize(body.model_dump(exclude_none=True))
    if store.save_post(post):
        pipeline.spawn(pipeline.process_post(post))
    return {"post_id": post["post_id"], "status": "queued"}


def _live_posts() -> list[dict]:
    return json.loads((config.DATA_DIR / "posts" / "live.json").read_text())


@app.get("/api/simulate/queue")
async def simulate_queue():
    live = _live_posts()
    idx = int(store.kv_get("simulate_idx", "0"))
    return {"next_index": idx, "posts": [
        {**p, "sent": store.get_post(p["post_id"]) is not None, "is_next": i == idx} for i, p in enumerate(live)]}


@app.post("/api/simulate/next")
async def simulate_next(body: SimulateIn | None = None):
    body = body or SimulateIn()
    live = _live_posts()
    idx = int(store.kv_get("simulate_idx", "0"))
    if body.post_id:
        pos = next((i for i, p in enumerate(live) if p["post_id"] == body.post_id), None)
        if pos is None:
            raise HTTPException(404, f"{body.post_id} is not in data/posts/live.json")
        raw = dict(live[pos])
    else:
        # Skip posts that were already sent by id.
        while idx < len(live) and store.get_post(live[idx]["post_id"]) is not None:
            idx += 1
        if idx >= len(live):
            store.kv_set("simulate_idx", str(idx))
            return {"post": None, "remaining": 0}
        pos, raw = idx, dict(live[idx])
    if store.get_post(raw["post_id"]) is not None:
        if not body.again:
            raise HTTPException(409, f"{raw['post_id']} was already sent. Use 'send again' to send a copy.")
        raw["post_id"] = f"{raw['post_id']}_r{int(time.time()) % 100000}"
    post = pipeline.normalize(raw)
    if pos == idx:
        store.kv_set("simulate_idx", str(idx + 1))
    if store.save_post(post):
        pipeline._job(post["post_id"], f"Post {post['post_id']}", "queued")
        pipeline.spawn(pipeline.process_post(post))
    remaining = sum(1 for p in live if store.get_post(p["post_id"]) is None)
    return {"post": post, "remaining": remaining}


@app.get("/api/incidents/{inc_id}")
async def incident(inc_id: str):
    inc = store.get_incident(inc_id)
    if not inc:
        raise HTTPException(404, "not found")
    return {"incident": inc}


@app.post("/api/incidents/{inc_id}/feedback")
async def incident_feedback(inc_id: str, body: FeedbackIn):
    if body.verdict not in ("correct", "wrong"):
        raise HTTPException(400, "verdict must be correct or wrong")
    return await _limit(owner.feedback(inc_id, body.verdict, body.note), FEEDBACK_TIMEOUT, "Saving feedback")


@app.post("/api/owner/chat")
async def owner_chat(body: ChatIn):
    return await _limit(owner.chat(body.session_id, body.message), CHAT_TIMEOUT, "Owner chat")


@app.get("/api/actions")
async def list_actions():
    return {"actions": store.list_actions()}


@app.post("/api/actions/{act_id}/approve")
async def approve(act_id: str):
    return {"ok": True, "result": await actions.approve(act_id)}


@app.post("/api/ask_build")
async def ask_build(body: AskIn):
    return await _limit(owner.ask_build(body.question), ASK_TIMEOUT, "Ask the build")


_graph: dict = {"task": None, "at": 0.0, "error": None}
GRAPH_PATH = config.STATE_DIR / "graph.html"


async def _render_graph():
    t0 = time.time()
    try:
        await asyncio.wait_for(memory.visualize(str(GRAPH_PATH) + ".tmp"), GRAPH_TIMEOUT * 2)
        (config.STATE_DIR / "graph.html.tmp").replace(GRAPH_PATH)
        _graph.update(at=time.time(), error=None)
        log.info("Cognee graph rendered in %.0fs", time.time() - t0)
    except Exception as exc:
        _graph["error"] = str(exc) or type(exc).__name__
        log.warning("graph render failed: %s", _graph["error"])


def _refresh_graph():
    if _graph["task"] is None or _graph["task"].done():
        _graph["task"] = asyncio.create_task(_render_graph())
    return _graph["task"]


@app.get("/api/graph", response_class=HTMLResponse)
async def graph(fresh: bool = False):
    """The Cognee graph page. Rendering takes ~30 s, so a cached copy is served at once and refreshed
    in the background; ?fresh=1 waits for a new render."""
    if fresh or not GRAPH_PATH.exists():
        try:
            await asyncio.wait_for(asyncio.shield(_refresh_graph()), GRAPH_TIMEOUT)
        except asyncio.TimeoutError:
            pass
    elif time.time() - _graph["at"] > 60:
        _refresh_graph()
    if GRAPH_PATH.exists():
        return HTMLResponse(GRAPH_PATH.read_text(), headers={"Cache-Control": "no-store"})
    msg = _graph["error"] or f"Cognee is still rendering the graph (over {GRAPH_TIMEOUT}s)"
    return HTMLResponse(f"<p style='font:20px system-ui;padding:24px'>{msg}. Close and click Graph again in a few "
                        "seconds.</p>")


@app.get("/api/graph/status")
async def graph_status():
    return {"ready": GRAPH_PATH.exists(), "rendering": bool(_graph["task"] and not _graph["task"].done()),
            "rendered_at": _graph["at"], "error": _graph["error"]}


@app.get("/api/settings")
async def get_settings():
    return config.load_settings()


@app.post("/api/settings")
async def set_settings(body: SettingsIn):
    return config.save_settings(body.model_dump(exclude_none=True))


@app.post("/api/social/pull")
async def social_pull(body: PullIn):
    # search_social (X + Reddit) lands from the collector branch; fall back to X only before that merge.
    search = getattr(social, "search_social", None) or social.search_x
    try:
        return {"posts": await asyncio.wait_for(search(body.query), PULL_TIMEOUT)}
    except asyncio.TimeoutError:
        raise HTTPException(504, f"AIsa search took longer than {PULL_TIMEOUT}s")
    except Exception as exc:
        raise HTTPException(502, f"AIsa search failed: {exc}")
