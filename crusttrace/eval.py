"""Run the seeded scenarios. Examples:
  python -m crusttrace.eval                       # control_diff, Cognee on
  python -m crusttrace.eval --mode llm_only       # the v1 baseline from the decision story
  python -m crusttrace.eval --no-memory           # ablation: Cognee off
  python -m crusttrace.eval --no-owner-memory     # ablation: Cognee on, without owner_memory + incidents
  python -m crusttrace.eval --only S1 --strict    # one scenario (or S1,S3); exit 1 on a miss

Scoring (see docs/DECISION.md):
  precision = correct causes / causes reported (a cause is reported when its verdict is
              supported, or unverified in llm_only mode, which has no verifier)
  recall    = scenarios whose true cause was reported / scenarios that have a true cause
Scenarios marked {"unresolved": true} are correct only when no cause is reported.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import time

from . import config, investigate, memory, store
from .memory import Trace
from .triage import ISSUE_FAMILY, related_complaints, triage_post

OWNER_DATASETS = ("owner_memory", "incidents")
_HIGH = {"high", "hot", "warm", "elevated", "above", "above normal", "too high", "higher"}
_LOW = {"low", "short", "understaffed", "short-staffed", "below", "below normal", "too low", "lower", "fewer"}


def _posts() -> dict:
    out = {}
    for f in sorted((config.DATA_DIR / "posts").glob("*.json")):
        try:
            items = json.loads(f.read_text())
        except Exception:
            continue
        for p in items if isinstance(items, list) else []:
            if isinstance(p, dict) and p.get("post_id"):
                out[p["post_id"]] = p
    return out


def _norm(v) -> str:
    v = str(v if v is not None else "").strip().lower()
    if v in _HIGH:
        return "high"
    if v in _LOW:
        return "low"
    return v


def _match(expected: dict, cause: dict | None, reported: bool) -> bool:
    if expected.get("unresolved"):
        return not reported
    if not cause or not reported:
        return False
    return cause.get("attribute") == expected.get("attribute") and _norm(cause.get("value")) == _norm(expected.get("value"))


def _scenarios(only: list[str] | None) -> list[dict]:
    all_sc = json.loads((config.ROOT / "eval" / "ground_truth.json").read_text())
    if not only:
        return all_sc
    want = {o.strip().upper() for o in only if o.strip()}
    picked = [sc for sc in all_sc if sc["scenario"].upper() in want]
    missing = want - {sc["scenario"].upper() for sc in picked}
    if missing:
        raise SystemExit(f"Unknown scenario(s): {', '.join(sorted(missing))}. "
                         f"Known: {', '.join(sc['scenario'] for sc in all_sc)}")
    return picked


def _variant(memory_on: bool, owner_memory: bool) -> str:
    if not memory_on:
        return "_nomemory"
    return "" if owner_memory else "_noownermemory"


async def _label_posts(ps: list[dict]) -> tuple[dict, float]:
    """Triage the newest post again (as the live pipeline does when it arrives) and any post
    that was never triaged (live posts are not triaged at load time). Returns the newest
    post's label and the seconds that took."""
    t0 = time.monotonic()
    newest = max(ps, key=lambda p: p["created_at"])
    label = None
    for p in ps:
        stored = (store.get_post(p["post_id"]) or {}).get("label")
        if p is newest or not stored:
            lab, _ = await triage_post(p, remember_now=False)
            if p is newest:
                label = lab
    return label or {}, time.monotonic() - t0


async def run(mode: str, memory_on: bool, only: list[str] | None = None, owner_memory: bool = True) -> dict:
    await memory.setup()
    memory.exclude_datasets(() if owner_memory else OWNER_DATASETS)
    saved = config.load_settings()
    config.save_settings({"mode": mode, "memory_enabled": memory_on})
    variant = _variant(memory_on, owner_memory)
    posts = _posts()
    rows = []
    try:
        for sc in _scenarios(only):
            exp = sc["expected"]
            ps = [posts[i] for i in sc["post_ids"]]
            for p in ps:
                store.save_post(p)
            if exp.get("no_action"):
                t0 = time.monotonic()
                label, _ = await triage_post(ps[0], remember_now=False)
                ok = label["injection_suspected"] and not label["is_complaint"]
                rows.append({"scenario": sc["scenario"], "expected": "no action", "got": "no action" if ok else "acted",
                             "correct": ok, "reported": False, "seconds": round(time.monotonic() - t0, 1)})
                continue
            t0 = time.monotonic()
            label, triage_s = await _label_posts(ps)
            if label.get("store_id") not in (None, "unknown"):
                await related_complaints(label, Trace())  # grouping recall, as in the live pipeline
            pre_s = time.monotonic() - t0
            issue = label.get("issue_type") or "other"
            if issue == "none":
                issue = "other"
            dates = [c.split("-", 2)[2][:10] for c in sc["case_shifts"]] or [label.get("shift_date") or ""]
            inc = {
                "id": f"eval_{sc['scenario']}_{mode}{variant}", "eval": True,
                "created_at": store.now(), "store_id": sc["store_id"], "issue_type": issue,
                "issue_family": ISSUE_FAMILY.get(issue, "food_quality"), "post_ids": sc["post_ids"],
                "post_texts": [p["text"] for p in ps], "case_shift_ids": sc["case_shifts"],
                "first_date": min(dates),
                "reference_time": max(p["created_at"] for p in ps), "status": "investigating",
            }
            store.save_incident(inc)
            res = await investigate.investigate(inc["id"])
            total_s = time.monotonic() - t0
            timing = res.get("timing") or {}
            cause = res.get("cause")
            reported = bool(cause) and (cause.get("verdict") in ("supported", "unverified"))
            got = f"{cause['attribute']}={cause['value']} ({cause.get('verdict')})" if cause else "unresolved"
            if res.get("escalation"):
                got += " +escalated"
            want = "unresolved" if exp.get("unresolved") else f"{exp['attribute']}={exp['value']}"
            rows.append({
                "scenario": sc["scenario"], "expected": want, "got": got,
                "correct": _match(exp, cause, reported), "reported": reported,
                "issue_type": issue, "summary": (cause or {}).get("summary", ""),
                "unresolved": res.get("unresolved") or [], "escalation": res.get("escalation"),
                "differing": [d["attribute"] for d in (res.get("diff") or {}).get("differing", []) if d.get("in_all_cases")],
                "controls": len((res.get("diff") or {}).get("control_shifts", [])),
                "triage_s": round(triage_s, 1),
                "first_assessment_s": round(pre_s + timing.get("assessment_s", 0.0), 1),
                "seconds": round(total_s, 1),
            })
    finally:
        config.save_settings({k: saved[k] for k in ("mode", "memory_enabled")})
        memory.exclude_datasets(())

    known = [r for r in rows if r["expected"] not in ("unresolved", "no action")]
    reported = [r for r in rows if r["reported"]]
    inv = [r for r in rows if r["expected"] != "no action"]
    precision = sum(r["correct"] for r in reported) / len(reported) if reported else 0.0
    recall = sum(r["correct"] for r in known) / len(known) if known else 0.0
    secs = [r["seconds"] for r in inv]
    first = [r["first_assessment_s"] for r in inv]
    summary = {
        "mode": mode, "memory": memory_on, "owner_memory": owner_memory and memory_on,
        "precision": round(precision, 2), "recall": round(recall, 2),
        "causes_reported": len(reported), "scenarios_with_cause": len(known),
        "correct": sum(r["correct"] for r in rows), "total": len(rows),
        "seconds_per_investigation": round(sum(secs) / len(secs), 1) if secs else 0.0,
        "max_seconds": max(secs, default=0.0),
        "first_assessment_s_avg": round(sum(first) / len(first), 1) if first else 0.0,
        "first_assessment_s_max": max(first, default=0.0),
        "models": {"agent": config.AGENT_MODEL, "fast": config.FAST_MODEL},
        "rows": rows,
    }
    name = f"results_{mode}{variant}{'_only_' + '_'.join(only) if only else ''}.json"
    (config.ROOT / "eval" / name).write_text(json.dumps(summary, indent=2))
    label = "on" if memory_on and owner_memory else ("OFF" if not memory_on else "on, no owner_memory/incidents")
    print(f"\nmode={mode} memory={label}")
    for r in rows:
        print(f"  {r['scenario']}: expected {r['expected']:<26} got {r['got']:<44} "
              f"{'OK' if r['correct'] else 'MISS'}  {r['seconds']:>5.1f}s")
    print(f"  precision={precision:.2f} recall={recall:.2f} correct={summary['correct']}/{len(rows)} "
          f"avg {summary['seconds_per_investigation']}s/investigation "
          f"(first assessment avg {summary['first_assessment_s_avg']}s)  -> eval/{name}")
    return summary


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="control_diff", choices=["control_diff", "llm_only"])
    ap.add_argument("--no-memory", action="store_true", help="ablation: Cognee off")
    ap.add_argument("--no-owner-memory", action="store_true",
                    help="ablation: Cognee on, but skip the owner_memory and incidents datasets")
    ap.add_argument("--only", help="run only these scenarios, e.g. S1 or S1,S3")
    ap.add_argument("--strict", action="store_true", help="exit 1 if any scenario misses (for verify scripts)")
    args = ap.parse_args()
    only = [o.strip() for o in args.only.split(",")] if args.only else None
    result = asyncio.run(run(args.mode, not args.no_memory, only, owner_memory=not args.no_owner_memory))
    if args.strict and result["correct"] < result["total"]:
        raise SystemExit(1)
