"""Cognee memory layer. Every fact the agents reason over comes through this module.

remember -> cognee.remember (builds graph + vectors, grounded by the OWL ontology)
recall   -> cognee.recall  (CHUNKS_LEXICAL / CHUNKS for exact records, GRAPH_COMPLETION for answers)
improve  -> cognee.improve (refines memory from feedback)
forget   -> cognee.forget

MOCK_MEMORY=true swaps in a tiny file-backed store for offline unit tests only.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from dataclasses import dataclass, field

from . import config

log = logging.getLogger("crusttrace.memory")
_setup_done = False
_lock = asyncio.Lock()


@dataclass
class Trace:
    """Evidence log: what the agent asked memory, and what came back."""
    items: list = field(default_factory=list)

    def add(self, dataset: str, query: str, snippet: str) -> str:
        ev_id = f"ev_{len(self.items) + 1}"
        self.items.append({"id": ev_id, "dataset": dataset, "query": query, "snippet": (snippet or "")[:1200]})
        return ev_id


def enabled() -> bool:
    return bool(config.load_settings().get("memory_enabled", True))


# Ablation switch (eval --no-owner-memory): Cognee stays on, but recalls skip these datasets.
_excluded: set[str] = set()


def exclude_datasets(names) -> None:
    _excluded.clear()
    _excluded.update(names or ())


def _allowed(datasets: list[str], query: str, trace: "Trace | None") -> list[str]:
    kept = [d for d in datasets if d not in _excluded]
    if not kept and trace:
        trace.add(",".join(datasets), query, "[dataset excluded for this run (ablation)]")
    return kept


async def setup():
    global _setup_done
    if _setup_done or config.MOCK_MEMORY:
        _setup_done = True
        return
    async with _lock:
        if _setup_done:
            return
        import cognee

        config.COGNEE_DIR.mkdir(exist_ok=True)
        cognee.config.system_root_directory(str(config.COGNEE_DIR / "system"))
        cognee.config.data_root_directory(str(config.COGNEE_DIR / "data"))
        _setup_done = True


# Cognee 1.6 with backend access control off keeps every dataset in one store, and recall's
# `datasets=` filter does not narrow chunk results (each entry just echoes the requested
# dataset name). We filter ourselves: map each chunk's data_id to the dataset that owns it.
_data_owner: dict[str, str] = {}


async def _refresh_data_owner() -> None:
    import cognee

    mapping = {}
    for d in await cognee.datasets.list_datasets():
        for item in await cognee.datasets.list_data(d.id):
            mapping[str(item.id)] = d.name
    _data_owner.clear()
    _data_owner.update(mapping)


def _data_id(e) -> str | None:
    meta = getattr(e, "metadata", None) or (e.get("metadata") if isinstance(e, dict) else None) or {}
    did = meta.get("data_id") if isinstance(meta, dict) else None
    return str(did) if did else None


async def _filter_to_datasets(entries: list, datasets: list[str]) -> list:
    ids = [_data_id(e) for e in entries]
    if any(i and i not in _data_owner for i in ids):
        try:
            await _refresh_data_owner()
        except Exception as exc:  # pragma: no cover - keep recall working if the listing fails
            log.warning("dataset map refresh failed, recall is unfiltered: %s", exc)
            return entries
    want = set(datasets)
    return [e for e, i in zip(entries, ids) if i is None or _data_owner.get(i) in want]


def _stitch(entries: list) -> list[str]:
    """Cognee's chunker cuts record lines at chunk boundaries (e.g. the SoMa shift log splits
    soma-02-2026-12-14-lunch across chunks 0 and 1), and a half line parses as an incomplete
    record. Re-join consecutive chunks of the same document in chunk order; the cut is exact,
    so plain concatenation restores the line."""
    order: list = []
    groups: dict[str, list] = {}
    for e in entries:
        did = _data_id(e)
        meta = getattr(e, "metadata", None) or {}
        idx = meta.get("chunk_index") if isinstance(meta, dict) else None
        if did is None or not isinstance(idx, int):
            order.append(("single", e))
            continue
        if did not in groups:
            groups[did] = []
            order.append(("doc", did))
        groups[did].append((idx, _entry_text(e)))
    out: list[str] = []
    for kind, ref in order:
        if kind == "single":
            out.append(_entry_text(ref))
            continue
        parts = sorted(dict(groups[ref]).items())
        run, last = [], None
        for idx, text in parts:
            if last is not None and idx != last + 1:
                out.append("".join(run))
                run = []
            run.append(text)
            last = idx
        if run:
            out.append("".join(run))
    return out


def _entry_text(e) -> str:
    for attr in ("text", "content", "answer", "search_result"):
        v = getattr(e, attr, None)
        if isinstance(v, str) and v.strip():
            return v
    if isinstance(e, dict):
        for k in ("text", "content", "answer", "search_result"):
            if isinstance(e.get(k), str):
                return e[k]
    return str(e)


# ------------------------------------------------------------------ write

async def remember(text: str, dataset: str, *, node_set: list[str] | None = None,
                   session_id: str | None = None, chunk_size: int | None = None,
                   self_improvement: bool = False) -> dict:
    await setup()
    if config.MOCK_MEMORY:
        _mock_add(dataset, text, node_set)
        return {"ok": True, "mock": True}
    import cognee

    kwargs = {"dataset_name": dataset, "self_improvement": self_improvement}
    if node_set:
        kwargs["node_set"] = node_set
    if session_id:
        kwargs["session_id"] = session_id
    if chunk_size:
        kwargs["chunk_size"] = chunk_size
    result = await cognee.remember(text, **kwargs)
    return {"ok": True, "result": str(result)[:300]}


async def improve(dataset: str, session_ids: list[str] | None = None) -> str:
    await setup()
    if config.MOCK_MEMORY:
        return "mock improve"
    import cognee

    kwargs = {}
    if session_ids:
        kwargs["session_ids"] = session_ids
    result = await cognee.improve(dataset=dataset, **kwargs)
    return str(result)[:300]


async def forget_dataset(dataset: str) -> dict:
    await setup()
    if config.MOCK_MEMORY:
        _mock_forget(dataset)
        return {"ok": True}
    import cognee

    return await cognee.forget(dataset=dataset)


# ------------------------------------------------------------------ read

PROJECT_DATASET = "crusttrace_project"


async def build_project_notes(question: str, trace: Trace) -> tuple[str, str]:
    """Ask the Build only. Never add project answers to the local Cognee graph."""
    if not enabled():
        return "", ""
    url = os.getenv("CRUSTTRACE_BUILD_COGNEE_URL", "").rstrip("/")
    key = os.getenv("CRUSTTRACE_BUILD_COGNEE_KEY")
    if url.startswith("https://") and key:
        import httpx

        try:
            async with httpx.AsyncClient(timeout=4) as client:
                response = await asyncio.wait_for(client.post(
                    url + "/api/v1/recall", headers={"X-Api-Key": key},
                    json={"query": question, "search_type": "CHUNKS",
                          "datasets": [PROJECT_DATASET], "top_k": 4},
                ), timeout=5)
                response.raise_for_status()
                rows = response.json()
            if isinstance(rows, list):
                notes = "\n".join(r["text"].strip() for r in rows if isinstance(r, dict)
                                  and r.get("dataset_name") == PROJECT_DATASET
                                  and isinstance(r.get("text"), str) and r["text"].strip())
                if notes:
                    trace.add(PROJECT_DATASET, question, notes)
                    return notes, f"Cognee Cloud · {PROJECT_DATASET}"
        except (httpx.HTTPError, ValueError, asyncio.TimeoutError):
            log.warning("Build recall unavailable, using the exported project record")

    try:
        notes = (config.ROOT / "docs" / "crusttrace_project.md").read_text(encoding="utf-8").strip()
    except OSError:
        return "", ""
    trace.add(PROJECT_DATASET, question, notes)
    return notes, f"Cognee export · {PROJECT_DATASET}"

async def recall_chunks(query: str, datasets: list[str], trace: Trace | None = None, *,
                        top_k: int = 30) -> list[str]:
    """Raw text chunks. Used to pull exact ops records (lexical match on IDs and dates)."""
    if not enabled():
        if trace:
            trace.add(",".join(datasets), query, "[memory disabled: Cognee OFF]")
        return []
    datasets = _allowed(datasets, query, trace)
    if not datasets:
        return []
    await setup()
    if config.MOCK_MEMORY:
        texts = _mock_search(query, datasets, top_k)
    else:
        import cognee
        from cognee.modules.search.types import SearchType

        texts = []
        for qtype in (SearchType.CHUNKS_LEXICAL, SearchType.CHUNKS):
            try:
                # Over-fetch: results span every dataset and are filtered down below.
                res = await cognee.recall(query, query_type=qtype, datasets=datasets,
                                          top_k=min(150, top_k * 3), auto_route=False)
                res = (await _filter_to_datasets(list(res or []), datasets))[:top_k]
                texts = _stitch(res)
            except Exception as exc:  # pragma: no cover - depends on Cognee build
                log.warning("recall %s failed: %s", qtype, exc)
                texts = []
            if texts:
                break
    if trace:
        trace.add(",".join(datasets), query, "\n".join(texts)[:1200] or "[no match]")
    return texts


async def recall_answer(query: str, datasets: list[str], trace: Trace | None = None, *,
                        session_id: str | None = None) -> str:
    """Graph-backed answer (Cognee GRAPH_COMPLETION). Used for owner notes, lessons, build history."""
    if not enabled():
        if trace:
            trace.add(",".join(datasets), query, "[memory disabled: Cognee OFF]")
        return ""
    datasets = _allowed(datasets, query, trace)
    if not datasets:
        return ""
    await setup()
    if config.MOCK_MEMORY:
        answer = "\n".join(_mock_search(query, datasets, 5))
    else:
        import cognee
        from cognee.modules.search.types import SearchType

        try:
            kwargs = {"query_type": SearchType.GRAPH_COMPLETION, "datasets": datasets, "auto_route": False}
            if session_id:
                kwargs["session_id"] = session_id
            res = await cognee.recall(query, **kwargs)
            answer = "\n".join(_entry_text(e) for e in res or [])
        except Exception as exc:  # pragma: no cover
            log.warning("graph recall failed: %s", exc)
            answer = ""
    if trace:
        trace.add(",".join(datasets), query, answer or "[no match]")
    return answer


async def visualize(path: str) -> str:
    await setup()
    if config.MOCK_MEMORY:
        lines = "".join(f"<li>[{i['dataset']}] {i['text'][:200]}</li>" for i in _mock_load()[:200])
        html = f"<html><body><h3>Mock memory</h3><ul>{lines}</ul></body></html>"
        open(path, "w").write(html)
        return path
    import cognee

    for ds in (None, "ops_records"):
        try:
            return await cognee.visualize_graph(destination_file_path=path, dataset=ds)
        except Exception as exc:  # pragma: no cover
            log.warning("visualize %s failed: %s", ds, exc)
    raise RuntimeError("Cognee graph visualization failed")


# ------------------------------------------------------------------ mock store (tests only)

_MOCK_PATH = config.STATE_DIR / "mock_memory.json"


def _mock_load() -> list:
    try:
        return json.loads(_MOCK_PATH.read_text())
    except Exception:
        return []


def _mock_add(dataset, text, node_set):
    if isinstance(text, list):
        text = "\n".join(text)
    items = _mock_load()
    items.append({"dataset": dataset, "text": text, "node_set": node_set or []})
    _MOCK_PATH.write_text(json.dumps(items))


def _mock_forget(dataset):
    _MOCK_PATH.write_text(json.dumps([i for i in _mock_load() if i["dataset"] != dataset]))


def _mock_search(query, datasets, top_k):
    toks = [t for t in re.split(r"[^a-z0-9\-]+", query.lower()) if len(t) > 2]
    scored = []
    for item in _mock_load():
        if item["dataset"] not in datasets:
            continue
        for line in item["text"].splitlines():
            low = line.lower()
            score = sum(1 for t in toks if t in low)
            if score:
                scored.append((score, line))
    scored.sort(key=lambda x: -x[0])
    return [line for _, line in scored[:top_k]]
