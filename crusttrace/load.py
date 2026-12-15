"""Load the sample data into Cognee. Run once before the demo:  python -m crusttrace.load [--reset]

Datasets: ops_records, owner_memory, incidents, build_history, social_posts (history posts, triaged).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import time

from . import config, memory, store
from .triage import complaint_line, triage_post


def _read(path) -> str:
    return path.read_text(encoding="utf-8")


async def load_dataset(name: str, texts: list[str]):
    t0 = time.time()
    texts = [t for t in texts if t.strip()]
    if not texts:
        print(f"  {name}: nothing to load")
        return
    await memory.remember(texts if len(texts) > 1 else texts[0], name)
    print(f"  {name}: {len(texts)} document(s) in {time.time() - t0:.0f}s")


async def load_history_posts():
    posts = json.loads(_read(config.DATA_DIR / "posts" / "history.json"))
    sem = asyncio.Semaphore(5)
    lines = []

    async def one(p):
        async with sem:
            store.save_post(p)
            label, _ = await triage_post(p, remember_now=False)
            if label["is_complaint"] and label["store_id"] != "unknown":
                lines.append(complaint_line(p, label))
            print(f"    triaged {p['post_id']}: {label['issue_type']} @ {label['store_id']}")

    await asyncio.gather(*[one(p) for p in posts])
    await load_dataset("social_posts", ["# Complaints seen on social media\n\n" + "\n".join(sorted(lines))])


async def main(reset: bool, only: str | None):
    await memory.setup()
    if reset:
        for ds in config.DATASETS:
            try:
                await memory.forget_dataset(ds)
            except Exception as exc:
                print(f"  forget {ds}: {exc}")
        for table in ("posts", "incidents", "updates", "actions", "kv"):
            store.db().execute(f"DELETE FROM {table}")
        store.db().commit()
        print("Reset done.")
    d = config.DATA_DIR
    steps = {
        "ops": lambda: load_dataset("ops_records", [_read(p) for p in sorted((d / "ops").glob("*.md"))]),
        "owner": lambda: load_dataset("owner_memory", [_read(d / "owner" / "notes.md")]),
        "incidents": lambda: load_dataset("incidents", [_read(d / "incidents" / "past.md")]),
        "build": lambda: load_dataset("build_history", [_read(p) for p in sorted((d / "build").glob("*.md"))]),
        "posts": load_history_posts,
    }
    for name, step in steps.items():
        if only and name != only:
            continue
        print(f"Loading {name} ...")
        await step()
    print("Done. Memory is on disk in .cognee_data/. You can restart the app now.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true", help="forget all CrustTrace datasets first")
    ap.add_argument("--only", choices=["ops", "owner", "incidents", "build", "posts"])
    args = ap.parse_args()
    asyncio.run(main(args.reset, args.only))
