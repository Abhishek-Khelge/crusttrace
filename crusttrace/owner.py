"""Owner chat, feedback -> improve + lessons, and ask-the-build."""
from __future__ import annotations

import asyncio
import re
from datetime import date

from . import llm, memory, store
from .memory import Trace

EXTRACT_SYSTEM = """The owner of the pizza chain Slice & Co wrote a chat message.
Decide if it contains a durable fact, decision or instruction worth remembering for future
investigations (for example a supplier change, a delivery partner change, equipment repairs,
or "always check X"). Return JSON: store (bool), fact (the fact restated in one plain sentence
with store names and dates if given, or "")."""

REPLY_SYSTEM = """You are CrustTrace, the complaint root-cause agent for Slice & Co.
Answer the owner in 1-3 short sentences. Use the recalled memory when it helps. If you stored a
new fact, say so in a few words."""

LESSON_SYSTEM = """Turn an owner's feedback on a diagnosis into one reusable lesson for future
investigations (max 30 words, plain English, start with "For <issue> complaints at <store>," or
"For <issue> complaints,"). Return JSON: lesson."""

ASK_BUILD_SYSTEM = """Answer a question about how the CrustTrace app was built, using only the recalled
build notes (Entire checkpoint excerpts). Quote the checkpoint ID if one is present. If the notes do
not answer it, say so. Max 4 sentences."""


async def chat(session_id: str, message: str) -> dict:
    trace = Trace()
    context = await memory.recall_answer(message, ["owner_memory", "incidents", "ops_records"], trace,
                                         session_id=None)
    ext = await llm.json_chat("owner_extract", EXTRACT_SYSTEM, {"message": message, "today": date.today().isoformat()})
    stored = False
    if ext.get("store") and ext.get("fact"):
        fact = ext["fact"].replace("|", "/").replace("\n", " ")
        # Permanent write (not only session cache), so it survives a restart.
        await memory.remember(f"OWNERNOTE date={date.today().isoformat()} | session={session_id} | {fact}",
                              "owner_memory")
        stored = True
    reply = await llm.chat(REPLY_SYSTEM, f"Owner: {message}\n\nRecalled memory:\n{context[:2000]}\n\nStored new fact: {stored}",
                           task="owner_reply", payload={"memories": [context] if context else []})
    return {"reply": reply.strip(), "stored": stored,
            "memories_used": [it["snippet"][:300] for it in trace.items if it["snippet"] and "[no match]" not in it["snippet"]]}


async def feedback(inc_id: str, verdict: str, note: str) -> dict:
    inc = store.get_incident(inc_id)
    if not inc:
        return {"ok": False, "lesson": ""}
    cause = inc.get("cause") or {}
    res = await llm.json_chat("lesson", LESSON_SYSTEM, {
        "verdict": verdict, "note": note, "store_id": inc["store_id"], "issue_type": inc["issue_type"],
        "diagnosis": cause.get("label"), "attribute": cause.get("attribute")})
    lesson = (res.get("lesson") or note or "").replace("|", "/").replace("\n", " ").strip()
    inc["status"] = "confirmed" if verdict == "correct" else "rejected"
    store.save_incident({k: v for k, v in inc.items() if k not in ("updates", "actions")})
    lines = [f"LESSON id=lesson-{inc_id} | store={inc['store_id']} | issue={inc['issue_type']} | "
             f"from={inc_id} | verdict={verdict} | text={lesson}"]
    if note:
        lines.append(f"OWNERNOTE date={date.today().isoformat()} | about={inc_id} | {note.replace('|', '/')}")
    await memory.remember("\n".join(lines), "incidents", node_set=[inc["store_id"], inc_id])
    if note:
        await memory.remember(lines[-1], "owner_memory")
    store.add_update(inc_id, "info", f"Owner marked the diagnosis {verdict}. Lesson saved: {lesson}")
    asyncio.create_task(_improve())
    return {"ok": True, "lesson": lesson}


async def _improve():
    for ds in ("incidents", "owner_memory"):
        try:
            await memory.improve(ds)
        except Exception as exc:
            store.add_update(None, "info", f"Cognee improve on {ds} failed: {exc}")


async def ask_build(question: str) -> dict:
    trace = Trace()
    answer_ctx = await memory.recall_answer(question, ["build_history"], trace)
    chunks = await memory.recall_chunks("checkpoint " + question, ["build_history"], trace, top_k=8)
    context = answer_ctx + "\n" + "\n".join(chunks)
    ids = sorted(set(re.findall(r"\b[0-9a-f]{12}\b", context)))
    answer = await llm.chat(ASK_BUILD_SYSTEM, f"Question: {question}\n\nBuild notes:\n{context[:4000]}",
                            task="ask_build", payload={"context": context})
    return {"answer": answer.strip(), "sources": [f"Entire checkpoint {i}" for i in ids] or ["build_history dataset"]}
