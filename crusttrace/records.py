"""Parse ops records out of recalled Cognee text, and diff case shifts against control shifts.

Records are single lines: `TYPE key=value | key=value | ...` (see CONTRACTS.md).
The diff is plain code on purpose: the LLM decides what to compare and explains the
result, but the set difference itself must not be a guess.
"""
from __future__ import annotations

import re
from datetime import datetime

RECORD_TYPES = (
    "STORE", "SUPPLIER", "LOT", "SHIFT", "EQUIPMENT", "WEATHER", "STAFF", "MENU",
    "OWNERNOTE", "INCIDENT", "LESSON", "COMPLAINT", "HOLD",
)
_RECORD_RE = re.compile(r"\b(" + "|".join(RECORD_TYPES) + r")\s+([a-z_]+=[^\n]*)")
_KV_RE = re.compile(r"^\s*([a-z_]+)=(.*?)\s*$")

SHIFT_KEYS = [
    "id", "store", "date", "shift", "dough_batch", "sauce_lot", "cheese_lot", "proof_hours",
    "oven_avg_f", "walkin_max_f", "staff_count", "new_hire_on_shift", "courier",
]
DIFF_EXCLUDE = {"id", "store", "date", "shift", "dough_batch"}
NUMERIC_KEYS = {"proof_hours", "oven_avg_f", "walkin_max_f", "staff_count"}
SHIFT_START = {"lunch": "11:00", "dinner": "17:00"}

CATEGORY = {
    "sauce_lot": "ingredient_lot", "cheese_lot": "ingredient_lot", "dough_batch": "ingredient_lot",
    "walkin_max_f": "equipment", "oven_avg_f": "equipment",
    "staff_count": "process", "new_hire_on_shift": "process", "proof_hours": "process",
    "courier": "process",
}


def parse_records(text: str) -> list[dict]:
    """Find every record line in a blob of text. Partial lines (cut by chunking) are kept
    only if they carry an id-like key; dedupe keeps the most complete copy."""
    found: dict[tuple, dict] = {}
    for m in _RECORD_RE.finditer(text or ""):
        rtype, body = m.group(1), m.group(2)
        rec: dict = {"_type": rtype}
        for part in body.split("|"):
            kv = _KV_RE.match(part)
            if kv:
                rec[kv.group(1)] = kv.group(2).strip().rstrip("`").strip()
        key_val = rec.get("id") or rec.get("item") or (rec.get("city", "") + rec.get("date", ""))
        if not key_val:
            continue
        key = (rtype, key_val)
        if key not in found or len(rec) > len(found[key]):
            found[key] = rec
    return list(found.values())


def by_type(records: list[dict], rtype: str) -> list[dict]:
    return [r for r in records if r.get("_type") == rtype]


def complete_shifts(records: list[dict]) -> dict[str, dict]:
    out = {}
    for r in by_type(records, "SHIFT"):
        if all(k in r for k in SHIFT_KEYS):
            out[r["id"]] = r
    return out


def shift_start(shift: dict) -> datetime:
    return datetime.fromisoformat(f"{shift['date']}T{SHIFT_START.get(shift['shift'], '11:00')}")


def shift_for_time(ts: datetime) -> tuple[str, str]:
    """Map a post time to the shift it most likely describes (posts come after the meal)."""
    local = ts.replace(tzinfo=None)
    date = local.date().isoformat()
    if local.hour >= 17:
        return date, "dinner"
    if local.hour >= 11:
        return date, "lunch"
    # Early-morning post: last night's dinner.
    prev = local.date().fromordinal(local.date().toordinal() - 1).isoformat()
    return prev, "dinner"


def select_controls(case_ids: list[str], shifts: dict[str, dict], reference_time: datetime,
                    complaint_shift_ids: set[str]) -> list[dict]:
    """Controls: same store, same shift type, other dates; plus other stores, same date and shift.
    Skip shifts with complaints and shifts that start after the reference time."""
    cases = [shifts[c] for c in case_ids if c in shifts]
    case_set = set(case_ids)
    ref = reference_time.replace(tzinfo=None)
    controls: dict[str, dict] = {}
    for c in cases:
        for s in shifts.values():
            if s["id"] in case_set or s["id"] in complaint_shift_ids:
                continue
            if shift_start(s) > ref:
                continue
            same_store_other_day = s["store"] == c["store"] and s["shift"] == c["shift"] and s["date"] != c["date"]
            other_store_same_slot = s["store"] != c["store"] and s["shift"] == c["shift"] and s["date"] == c["date"]
            if same_store_other_day or other_store_same_slot:
                controls[s["id"]] = s
    return sorted(controls.values(), key=lambda s: (s["store"], s["date"], s["shift"]))


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def diff_shifts(cases: list[dict], controls: list[dict]) -> list[dict]:
    """Return attributes that differ between cases and controls, strongest first."""
    out = []
    if not cases or not controls:
        return out
    for key in SHIFT_KEYS:
        if key in DIFF_EXCLUDE:
            continue
        case_vals = [c.get(key) for c in cases]
        ctrl_vals = [c.get(key) for c in controls]
        if key in NUMERIC_KEYS:
            cn = [_num(v) for v in case_vals]
            kn = [_num(v) for v in ctrl_vals if _num(v) is not None]
            if None in cn or not kn:
                continue
            lo, hi = min(kn), max(kn)
            margin = max(2.0, 0.02 * max(abs(hi), 1))
            high = [v > hi + margin for v in cn]
            low = [v < lo - margin for v in cn]
            if any(high) or any(low):
                direction = "high" if sum(high) >= sum(low) else "low"
                flags = high if direction == "high" else low
                out.append({
                    "attribute": key, "direction": direction,
                    "case_values": sorted(set(case_vals)), "control_values": sorted(set(ctrl_vals)),
                    "in_all_cases": all(flags), "cases_matching": sum(flags),
                    "control_range": [lo, hi],
                })
        else:
            ctrl_set = set(ctrl_vals)
            new_vals = [v for v in case_vals if v not in ctrl_set]
            if not new_vals:
                continue
            shared = len(set(case_vals)) == 1 and case_vals[0] not in ctrl_set
            out.append({
                "attribute": key, "direction": None,
                "case_values": sorted(set(case_vals)), "control_values": sorted(ctrl_set),
                "in_all_cases": shared, "cases_matching": len(new_vals),
            })
    out.sort(key=lambda d: (not d["in_all_cases"], -d["cases_matching"]))
    return out


def cause_value(d: dict) -> str:
    if d.get("direction"):
        return d["direction"]
    return d["case_values"][0] if d["case_values"] else ""


def describe_cause(d: dict, records: list[dict]) -> str:
    """Human label for a differing attribute. Never names a person."""
    attr, vals = d["attribute"], d["case_values"]
    lots = {r["id"]: r for r in by_type(records, "LOT")}
    suppliers = {r["id"]: r for r in by_type(records, "SUPPLIER")}
    if attr in ("sauce_lot", "cheese_lot"):
        lot = lots.get(vals[0], {})
        sup = suppliers.get(lot.get("supplier", ""), {})
        name = sup.get("name") or lot.get("supplier") or "unknown supplier"
        kind = "Sauce" if attr == "sauce_lot" else "Cheese"
        return f"{kind} lot {vals[0]} ({name})"
    if attr == "walkin_max_f":
        lo, hi = d.get("control_range", [None, None])
        return f"Walk-in fridge running warm ({', '.join(vals)}°F vs {lo:.0f}-{hi:.0f}°F)"
    if attr == "oven_avg_f":
        lo, hi = d.get("control_range", [None, None])
        return f"Oven running hot ({', '.join(vals)}°F vs {lo:.0f}-{hi:.0f}°F)"
    if attr == "staff_count":
        lo, hi = d.get("control_range", [None, None])
        return f"Short-staffed shift ({', '.join(vals)} staff vs {lo:.0f}-{hi:.0f})"
    if attr == "proof_hours":
        return f"Dough proof time changed ({', '.join(vals)} h)"
    if attr == "courier":
        return f"Delivery courier changed to {vals[0]}"
    if attr == "new_hire_on_shift":
        return "Possible process or training gap on the shift"
    return f"{attr} = {', '.join(vals)}"


def first_seen(store: str, attr: str, value: str, shifts: dict[str, dict]) -> str | None:
    dates = sorted(s["date"] for s in shifts.values() if s["store"] == store and s.get(attr) == value)
    return dates[0] if dates else None
