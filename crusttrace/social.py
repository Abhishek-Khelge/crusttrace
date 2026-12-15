"""Live social search through AIsa (X advanced search). Results are shown, never saved to the repo."""
from __future__ import annotations

import hashlib

import httpx

from . import config


def _pick(d: dict, *keys, default=""):
    for k in keys:
        if isinstance(d, dict) and d.get(k):
            return d[k]
    return default


async def search_x(query: str, limit: int = 10) -> list[dict]:
    if not config.AISA_API_KEY:
        raise RuntimeError("AISA_API_KEY is not set")
    url = f"{config.AISA_DATA_URL}/twitter/tweet/advanced_search"
    async with httpx.AsyncClient(timeout=20) as client:
        r = await client.get(url, params={"query": query, "queryType": "Latest"},
                             headers={"Authorization": f"Bearer {config.AISA_API_KEY}"})
        r.raise_for_status()
        data = r.json()
    tweets = data.get("tweets") or data.get("data", {}).get("tweets") if isinstance(data, dict) else None
    if tweets is None and isinstance(data, dict):
        tweets = data.get("data") if isinstance(data.get("data"), list) else []
    posts = []
    for t in (tweets or [])[:limit]:
        author = t.get("author") or {}
        handle = _pick(author, "userName", "username", "screen_name") or "unknown"
        posts.append({
            "post_id": f"live_x_{_pick(t, 'id', 'id_str')}",
            "platform": "x", "live": True,
            "author_hash": hashlib.sha1(handle.encode()).hexdigest()[:6],
            "created_at": _pick(t, "createdAt", "created_at"),
            "text": _pick(t, "text", "full_text"),
            "url": _pick(t, "url", "twitterUrl"),
        })
    return posts
