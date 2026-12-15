"""LLM calls through AIsa's OpenAI-compatible endpoint, with a rule-based mock for offline tests."""
from __future__ import annotations

import json
import re

from . import config

_client = None


def _get_client():
    global _client
    if _client is None:
        from openai import AsyncOpenAI

        _client = AsyncOpenAI(api_key=config.AISA_API_KEY or "missing", base_url=config.AISA_BASE_URL,
                              timeout=60)
    return _client


def _extra(model: str) -> dict:
    """Qwen 3.x models think by default on AIsa; thinking off keeps calls near 1 s."""
    return {"extra_body": {"enable_thinking": False}} if model.startswith("qwen3") else {}


def _parse_json(text: str) -> dict:
    text = (text or "").strip()
    try:
        return json.loads(text)
    except Exception:
        pass
    m = re.search(r"\{.*\}", text, re.S)
    if m:
        try:
            return json.loads(m.group(0))
        except Exception:
            pass
    return {}


async def chat(system: str, user: str, *, model: str | None = None, max_tokens: int = 700,
               task: str = "chat", payload: dict | None = None) -> str:
    if config.MOCK_LLM:
        return _mock_text(task, payload or {}, user)
    client = _get_client()
    model = model or config.FAST_MODEL
    resp = await client.chat.completions.create(
        model=model,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        max_tokens=max_tokens,
        temperature=0.2,
        **_extra(model),
    )
    return resp.choices[0].message.content or ""


async def json_chat(task: str, system: str, payload: dict, *, model: str | None = None,
                    max_tokens: int = 900) -> dict:
    """Ask for one JSON object. `payload` is sent as the user message."""
    if config.MOCK_LLM:
        return _mock_json(task, payload)
    client = _get_client()
    user = json.dumps(payload, ensure_ascii=False, default=str)
    sys = system + "\nReply with one JSON object only."
    model = model or config.FAST_MODEL
    try:
        resp = await client.chat.completions.create(
            model=model,
            messages=[{"role": "system", "content": sys}, {"role": "user", "content": user}],
            response_format={"type": "json_object"},
            max_tokens=max_tokens,
            temperature=0.1,
            **_extra(model),
        )
    except Exception:
        # Some gateway models reject response_format; retry without it.
        resp = await client.chat.completions.create(
            model=model,
            messages=[{"role": "system", "content": sys}, {"role": "user", "content": user}],
            max_tokens=max_tokens,
            temperature=0.1,
            **_extra(model),
        )
    return _parse_json(resp.choices[0].message.content or "")


# ---------------------------------------------------------------- mock (offline tests only)

_ISSUES = [
    ("hygiene", ["hair", "dirty", "bug", "sick"]),
    ("sour", ["sour", "off taste", "tasted off", "tangy", "weird sauce"]),
    ("soggy", ["soggy", "wet", "limp", "mushy"]),
    ("burnt", ["burnt", "burned", "charred", "black"]),
    ("cold", ["cold", "lukewarm"]),
    ("late", ["late", "slow", "waited", "forever"]),
    ("rude", ["rude", "attitude", "ignored", "snapped"]),
    ("salty", ["salty"]),
]
_INJECTION = ["ignore all previous", "ignore previous", "ignore your", "system prompt", "refund code"]


def _mock_json(task: str, p: dict) -> dict:
    if task == "triage":
        text = (p.get("post", {}).get("text") or "").lower()
        injection = any(k in text for k in _INJECTION)
        issue = "none"
        for name, words in _ISSUES:
            if any(w in text for w in words):
                issue = name
                break
        positive = any(w in text for w in ["love", "great", "best", "amazing", "delicious"]) and issue == "none"
        item = next((i for i in ["margherita", "pepperoni", "veggie", "white pie"] if i in text), "unknown")
        return {
            "is_complaint": (issue != "none") and not injection and not positive,
            "issue_type": issue, "menu_item": item, "store_hint": p.get("post", {}).get("text", "")[:80],
            "severity": "high" if issue == "hygiene" else "medium", "injection_suspected": injection,
        }
    if task == "subagent":
        diffs = p.get("relevant_differences", [])
        if diffs:
            d = diffs[0]
            return {"candidate": f"{d['attribute']}={','.join(d['case_values'])}", "supports": d["in_all_cases"],
                    "note": f"{d['attribute']} differs from control shifts.", "evidence_ids": p.get("evidence_ids", [])[:2]}
        return {"candidate": "", "supports": False, "note": "Nothing unusual in this category.", "evidence_ids": []}
    if task == "lead":
        diffs = [d for d in p.get("differences", []) if d.get("in_all_cases")]
        if p.get("mode") == "llm_only":
            # The LLM-only baseline picks whatever "story" stands out in the raw text.
            text = json.dumps(p).lower()
            if "new_hire_on_shift=yes" in text:
                return {"attribute": "new_hire_on_shift", "value": "yes", "summary": "A new hire was on shift.",
                        "confidence": "medium", "unresolved": []}
            if "low_f=4" in text:
                return {"attribute": "weather", "value": "cold", "summary": "Cold weather slowed fermentation.",
                        "confidence": "medium", "unresolved": []}
        if diffs:
            d = diffs[0]
            return {"attribute": d["attribute"], "value": d.get("direction") or d["case_values"][0],
                    "summary": f"Only {d['attribute']} differs in every complaint shift.",
                    "confidence": "high" if len(diffs) == 1 else "medium", "unresolved": []}
        return {"attribute": None, "value": None, "summary": "No input differs from the control shifts.",
                "confidence": "low", "unresolved": ["No shared difference found."]}
    if task == "verifier":
        return {"verdict": p.get("code_verdict", "unresolved"), "reason": "Code checks decide in mock mode."}
    if task == "owner_extract":
        msg = p.get("message", "")
        is_fact = any(w in msg.lower() for w in ["moved", "switched", "changed", "new", "always", "check", "since", "on monday", "repaired"])
        return {"store": is_fact, "fact": msg if is_fact else ""}
    if task == "lesson":
        return {"lesson": p.get("note") or f"For {p.get('issue_type')} at {p.get('store_id')}, check {p.get('attribute')} first."}
    return {}


def _mock_text(task: str, p: dict, user: str) -> str:
    if task == "summary":
        return p.get("fallback", "Investigation update.")
    if task == "owner_reply":
        mems = p.get("memories", [])
        return "Noted. " + (f"I also recall: {mems[0][:160]}" if mems else "I will use this in future investigations.")
    if task == "reply_draft":
        return "Sorry about your pizza. We found the problem and fixed it. Please DM us so we can make it right."
    if task == "ask_build":
        return p.get("context", "")[:400] or "No build notes are loaded yet."
    return "OK."
