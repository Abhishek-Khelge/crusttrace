#!/usr/bin/env python3
"""Sanity check for CrustTrace sample data.

Parses data/ops/*.md, checks SHIFT lines carry every required key, then for each
scenario in eval/ground_truth.json diffs case shifts against control shifts:
  controls = same store, same shift type, other dates
           + other stores, same date and shift type
  minus case shifts and any shift that starts after the latest case post.
Usage: python eval/check_data.py
"""
import glob
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REQUIRED = ["id", "store", "date", "shift", "dough_batch", "sauce_lot", "cheese_lot", "proof_hours",
            "oven_avg_f", "walkin_max_f", "staff_count", "new_hire_on_shift", "courier"]
SKIP = {"id", "store", "date", "shift", "dough_batch"}
NUMERIC = {"proof_hours", "oven_avg_f", "walkin_max_f", "staff_count"}
SHIFT_START = {"lunch": "11:00", "dinner": "17:00"}


def parse_records():
    recs = []
    for path in sorted(glob.glob(os.path.join(ROOT, "data", "ops", "*.md"))):
        for n, line in enumerate(open(path, encoding="utf-8"), 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            rtype, _, rest = line.partition(" ")
            fields = {}
            for part in rest.split(" | "):
                k, sep, v = part.partition("=")
                if not sep:
                    sys.exit(f"bad field in {path}:{n}: {part!r}")
                fields[k.strip()] = v.strip()
            recs.append((rtype, fields, f"{os.path.basename(path)}:{n}"))
    return recs


def shift_start(s):
    return f"{s['date']}T{SHIFT_START[s['shift']]}:00-08:00"


def diff(cases, controls):
    out = []
    for attr in REQUIRED:
        if attr in SKIP:
            continue
        cvals = [c[attr] for c in cases]
        kvals = [k[attr] for k in controls]
        if attr in NUMERIC:
            cv, kv = [float(x) for x in cvals], [float(x) for x in kvals]
            if not kv:
                continue
            if all(v > max(kv) for v in cv):
                out.append((attr, "high", f"{','.join(cvals)} vs {min(kv):g}..{max(kv):g}"))
            elif all(v < min(kv) for v in cv):
                out.append((attr, "low", f"{','.join(cvals)} vs {min(kv):g}..{max(kv):g}"))
        elif len(set(cvals)) == 1 and cvals[0] not in kvals:
            out.append((attr, cvals[0], f"controls {sorted(set(kvals))}"))
    return out


def main():
    recs = parse_records()
    shifts = {}
    problems = 0
    for rtype, f, where in recs:
        if rtype != "SHIFT":
            continue
        if list(f.keys()) != REQUIRED:
            problems += 1
            print(f"SHIFT key problem at {where}: {list(f.keys())}")
        shifts[f["id"]] = f
    per_store = {}
    for s in shifts.values():
        per_store[s["store"]] = per_store.get(s["store"], 0) + 1
    print(f"records={len(recs)} shifts={len(shifts)} per_store={per_store} key_problems={problems}")

    posts = {}
    for name in ("history.json", "live.json"):
        for p in json.load(open(os.path.join(ROOT, "data", "posts", name), encoding="utf-8")):
            posts[p["post_id"]] = p
    gt = json.load(open(os.path.join(ROOT, "eval", "ground_truth.json"), encoding="utf-8"))

    all_ok = problems == 0
    for sc in gt:
        exp = sc["expected"]
        if not sc["case_shifts"]:
            print(f"{sc['scenario']}: no case shifts (expected {exp}) OK")
            continue
        missing_posts = [p for p in sc["post_ids"] if p not in posts]
        cases = [shifts[i] for i in sc["case_shifts"]]
        case_ids = set(sc["case_shifts"])
        cutoff = max(posts[p]["created_at"] for p in sc["post_ids"] if p in posts)
        ctrl = {}
        for c in cases:
            for s in shifts.values():
                if s["id"] in case_ids or s["shift"] != c["shift"]:
                    continue
                same_store_other_day = s["store"] == c["store"] and s["date"] != c["date"]
                other_store_same_day = s["store"] != c["store"] and s["date"] == c["date"]
                if (same_store_other_day or other_store_same_day) and shift_start(s) <= cutoff:
                    ctrl[s["id"]] = s
        found = diff(cases, list(ctrl.values()))
        if "attribute" in exp:
            ok = [(a, v) for a, v, _ in found] == [(exp["attribute"], exp["value"])]
        else:
            ok = not found
        all_ok &= ok and not missing_posts
        desc = "; ".join(f"{a}={v} ({d})" for a, v, d in found) or "none"
        print(f"{sc['scenario']}: cases={len(cases)} controls={len(ctrl)} differing: {desc} -> {'OK' if ok else 'FAIL'}"
              + (f" missing posts {missing_posts}" if missing_posts else ""))
    print("ALL OK" if all_ok else "PROBLEMS FOUND")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
