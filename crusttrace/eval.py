"""Run the seeded scenarios. Examples:
  python -m crusttrace.eval                       # control_diff, Cognee on
  python -m crusttrace.eval --mode llm_only       # the v1 baseline from the decision story
  python -m crusttrace.eval --no-memory           # ablation: Cognee off
"""
from __future__ import annotations

import argparse
import asyncio
import json

from . import config, investigate, memory, store
from .triage import ISSUE_FAMILY, triage_post


def _posts() -> dict:
    out = {}
    for f in ("history.json", "live.json"):
        for p in json.loads((config.DATA_DIR / "posts" / f).read_text()):
            out[p["post_id"]] = p
    return out


def _match(expected: dict, cause: dict | None, reported: bool) -> bool:
    if expected.get("unresolved"):
        return not reported
    if not cause or not reported:
        return False
    return cause.get("attribute") == expected.get("attribute") and str(cause.get("value")) == str(expected.get("value"))


async def run(mode: str, memory_on: bool) -> dict:
    await memory.setup()
    saved = config.load_settings()
    config.save_settings({"mode": mode, "memory_enabled": memory_on})
    posts = _posts()
    rows = []
    try:
        for sc in json.loads((config.ROOT / "eval" / "ground_truth.json").read_text()):
            exp = sc["expected"]
            if exp.get("no_action"):
                p = posts[sc["post_ids"][0]]
                store.save_post(p)
                label, _ = await triage_post(p, remember_now=False)
                ok = label["injection_suspected"] and not label["is_complaint"]
                rows.append({"scenario": sc["scenario"], "expected": "no action", "got": "no action" if ok else "acted",
                             "correct": ok, "reported": False})
                continue
            ps = [posts[i] for i in sc["post_ids"]]
            for p in ps:
                store.save_post(p)
            label = store.get_post(ps[0]["post_id"]).get("label") or {}
            issue = label.get("issue_type") or "other"
            inc = {
                "id": f"eval_{sc['scenario']}_{mode}{'' if memory_on else '_nomem'}", "eval": True,
                "created_at": store.now(), "store_id": sc["store_id"], "issue_type": issue,
                "issue_family": ISSUE_FAMILY.get(issue, "food_quality"), "post_ids": sc["post_ids"],
                "post_texts": [p["text"] for p in ps], "case_shift_ids": sc["case_shifts"],
                "first_date": min(c.split("-", 2)[2][:10] for c in sc["case_shifts"]),
                "reference_time": max(p["created_at"] for p in ps), "status": "investigating",
            }
            store.save_incident(inc)
            res = await investigate.investigate(inc["id"])
            cause = res.get("cause")
            reported = bool(cause) and (cause.get("verdict") in ("supported", "unverified"))
            got = f"{cause['attribute']}={cause['value']} ({cause.get('verdict')})" if cause else "unresolved"
            want = "unresolved" if exp.get("unresolved") else f"{exp['attribute']}={exp['value']}"
            rows.append({"scenario": sc["scenario"], "expected": want, "got": got,
                         "correct": _match(exp, cause, reported), "reported": reported})
    finally:
        config.save_settings({k: saved[k] for k in ("mode", "memory_enabled")})

    known = [r for r in rows if r["expected"] not in ("unresolved", "no action")]
    reported = [r for r in rows if r["reported"]]
    precision = sum(r["correct"] for r in reported) / len(reported) if reported else 0.0
    recall = sum(r["correct"] for r in known) / len(known) if known else 0.0
    summary = {"mode": mode, "memory": memory_on, "precision": round(precision, 2), "recall": round(recall, 2),
               "correct": sum(r["correct"] for r in rows), "total": len(rows), "rows": rows}
    name = f"results_{mode}{'' if memory_on else '_nomemory'}.json"
    (config.ROOT / "eval" / name).write_text(json.dumps(summary, indent=2))
    print(f"\nmode={mode} memory={'on' if memory_on else 'OFF'}")
    for r in rows:
        print(f"  {r['scenario']}: expected {r['expected']:<26} got {r['got']:<40} {'OK' if r['correct'] else 'MISS'}")
    print(f"  precision={precision:.2f} recall={recall:.2f} correct={summary['correct']}/{len(rows)}  -> eval/{name}")
    return summary


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="control_diff", choices=["control_diff", "llm_only"])
    ap.add_argument("--no-memory", action="store_true")
    args = ap.parse_args()
    asyncio.run(run(args.mode, not args.no_memory))
