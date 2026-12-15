"""FastAPI app: API + UI. Run: uvicorn crusttrace.app:app --port 8000"""
from __future__ import annotations

import json
import logging

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel

from . import actions, config, memory, owner, pipeline, social, store

logging.basicConfig(level=logging.INFO)
app = FastAPI(title="CrustTrace")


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


@app.on_event("startup")
async def startup():
    await memory.setup()


@app.get("/")
async def index():
    return FileResponse(config.ROOT / "ui" / "index.html")


@app.get("/api/feed")
async def feed():
    return {"posts": store.list_posts(), "incidents": [i for i in store.list_incidents() if not i["id"].startswith("eval")],
            "updates": store.list_updates(), "settings": config.load_settings()}


@app.post("/api/posts")
async def new_post(body: PostIn):
    post = pipeline.normalize(body.model_dump(exclude_none=True))
    if store.save_post(post):
        pipeline.spawn(pipeline.process_post(post))
    return {"post_id": post["post_id"], "status": "queued"}


@app.post("/api/simulate/next")
async def simulate_next():
    live = json.loads((config.DATA_DIR / "posts" / "live.json").read_text())
    idx = int(store.kv_get("simulate_idx", "0"))
    if idx >= len(live):
        return {"post": None, "remaining": 0}
    post = pipeline.normalize(live[idx])
    store.kv_set("simulate_idx", str(idx + 1))
    if store.save_post(post):
        pipeline.spawn(pipeline.process_post(post))
    return {"post": post, "remaining": len(live) - idx - 1}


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
    return await owner.feedback(inc_id, body.verdict, body.note)


@app.post("/api/owner/chat")
async def owner_chat(body: ChatIn):
    return await owner.chat(body.session_id, body.message)


@app.get("/api/actions")
async def list_actions():
    return {"actions": store.list_actions()}


@app.post("/api/actions/{act_id}/approve")
async def approve(act_id: str):
    return {"ok": True, "result": await actions.approve(act_id)}


@app.post("/api/ask_build")
async def ask_build(body: AskIn):
    return await owner.ask_build(body.question)


@app.get("/api/graph", response_class=HTMLResponse)
async def graph():
    path = config.STATE_DIR / "graph.html"
    try:
        await memory.visualize(str(path))
        return HTMLResponse(path.read_text())
    except Exception as exc:
        return HTMLResponse(f"<p>Graph view failed: {exc}. Run <code>cognee-cli -ui</code> instead.</p>")


@app.get("/api/settings")
async def get_settings():
    return config.load_settings()


@app.post("/api/settings")
async def set_settings(body: SettingsIn):
    return config.save_settings(body.model_dump(exclude_none=True))


@app.post("/api/social/pull")
async def social_pull(body: PullIn):
    try:
        return {"posts": await social.search_x(body.query)}
    except Exception as exc:
        raise HTTPException(502, f"AIsa search failed: {exc}")
