"""Live social search through AIsa (X advanced search and Reddit search). Results are shown, never saved to the repo."""
from __future__ import annotations

import asyncio
import hashlib
import logging
from datetime import datetime, timezone
from itertools import zip_longest

import httpx

from . import config

log = logging.getLogger("crusttrace.social")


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


def _author_hash(handle: str) -> str:
    """6 hex chars of sha1(handle). The raw handle is never stored or returned."""
    return hashlib.sha1((handle or "unknown").encode()).hexdigest()[:6]


async def search_reddit(query: str, limit: int = 10) -> list[dict]:
    """AIsa Reddit search, mapped to the Post shape in CONTRACTS.md (platform "reddit")."""
    if not config.AISA_API_KEY:
        raise RuntimeError("AISA_API_KEY is not set")
    url = f"{config.AISA_DATA_URL}/reddit/search"
    async with httpx.AsyncClient(timeout=20) as client:
        r = await client.get(url, params={"query": query},
                             headers={"Authorization": f"Bearer {config.AISA_API_KEY}"})
        r.raise_for_status()
        data = r.json()
    if not isinstance(data, dict) or data.get("success") is False:
        raise RuntimeError("reddit search failed")
    posts = []
    for p in (data.get("posts") or [])[:limit]:
        title = (p.get("title") or "").strip()
        body = (p.get("selftext") or "").strip()
        created = p.get("created_at_iso") or ""
        if not created and p.get("created_utc"):
            created = datetime.fromtimestamp(p["created_utc"], timezone.utc).isoformat()
        permalink = p.get("permalink") or ""
        posts.append({
            "post_id": f"live_r_{_pick(p, 'id', 'post_id')}",
            "platform": "reddit", "live": True,
            "author_hash": _author_hash(p.get("author") or ""),
            "created_at": created,
            "text": f"{title}\n{body}".strip()[:1500],
            "url": f"https://www.reddit.com{permalink}" if permalink.startswith("/") else (p.get("url") or permalink),
        })
    return posts


async def search_social(query: str, limit: int = 10) -> list[dict]:
    """Search X and Reddit at the same time and return both lists interleaved.
    One source failing is tolerated; if every source fails the first error is raised."""
    results = await asyncio.gather(search_x(query, limit), search_reddit(query, limit),
                                   return_exceptions=True)
    lists = []
    for name, res in zip(("x", "reddit"), results):
        if isinstance(res, BaseException):
            log.warning("social search source %s failed: %s", name, type(res).__name__)
        else:
            lists.append(res)
    if not lists:
        raise next(r for r in results if isinstance(r, BaseException))
    return [p for group in zip_longest(*lists) for p in group if p is not None]
