"""Lead investigator, category subagents, control-shift diff and verifier.

mode=control_diff (default): recall ops records from Cognee, diff complaint shifts against
control shifts in code, fan out to subagents, let the lead pick among supported differences,
then verify. mode=llm_only: the baseline from the decision story, where the LLM reads the
recalled text and names a cause on its own, with no diff and no verifier.
"""
from __future__ import annotations

import asyncio
import re
import time
from datetime import datetime

from . import actions, config, llm, memory, records, store
from .memory import Trace
from .triage import all_complaint_shift_ids

CATEGORIES = ["ingredient_lot", "equipment", "process", "environment", "supplier"]
_HYGIENE = re.compile(r"\b(hair|bug|cockroach|roach|dirty|mold|mould|rat|mouse|food poisoning|sick)\b", re.I)

SUBAGENT_SYSTEM = """You are the {category} investigator for a pizza chain incident.
You get the complaint shifts, the differences found between complaint shifts and control shifts,
ops records for your category, owner notes and lessons from past incidents.
If a lesson tells you to check something first, say that you checked it and what you found.
Return JSON: candidate (short text or ""), supports (bool: does the evidence support a cause in your
category?), note (1-2 plain sentences), evidence_ids (list of ids you relied on)."""

LEAD_SYSTEM = """You are the lead investigator for complaints about a pizza chain.
Pick the most likely root cause.
Rules: in control_diff mode you may only pick an attribute from `differences` with in_all_cases=true.
If none exists, set attribute to null and list what remains unresolved.
Never name an individual employee as a cause; describe a process or staffing gap instead.
Use owner notes and lessons when they explain a difference (for example a supplier change the owner mentioned).
Return JSON: attribute (string or null), value (string or null), summary (2-3 plain sentences that cite the
evidence), confidence (high, medium or low), unresolved (list of short strings)."""

LLM_ONLY_SYSTEM = """You investigate customer complaints for a pizza chain.
Use the complaint shifts, recalled records, owner notes and lessons to identify the single most
likely root cause of the complaints. Never blame an individual employee.
Return JSON: attribute (sauce_lot, cheese_lot, dough_batch, proof_hours, oven_avg_f, walkin_max_f,
staff_count, new_hire_on_shift, courier, weather or other), value (the recorded ID or name for lots,
batches and couriers, high or low for numeric readings), summary (2 sentences citing the evidence),
confidence (high, medium or low), unresolved (list). If nothing explains the complaints, set
attribute and value to null and explain what remains unresolved."""

VERIFIER_SYSTEM = """You verify a proposed root cause before it is reported.
You get the claim, the code check results, owner notes and lessons.
Only lines on record (starting OWNERNOTE, LESSON or INCIDENT) are facts. A "Graph answer" is a generated
summary that may generalize from other stores; never treat it as a fact.
Only a dated OWNERNOTE on or after the first complaint shift can overturn a claim. Lessons and past
incidents are context only. The note must say the claimed cause was absent, not used, or a
false reading on the complaint shifts (for example: the lot was thrown out before service; the thermometer
was faulty that day).
These are NOT contradictions: the reason a change was made, an earlier repair, a lesson that suggests
checking something else first, a new hire, or a note that describes the same change (that supports the claim).
Return JSON: verdict (supported, contradicted or unresolved), reason (one sentence),
contradicting_line (the line on record copied verbatim, or "")."""


def _on_record(*texts: str) -> list[str]:
    # A generated graph answer can itself contain record-shaped lines.
    return [line.strip() for text in texts
            for line in (text or "").partition("Graph answer:")[0].splitlines()
            if line.startswith(("OWNERNOTE ", "LESSON ", "INCIDENT "))]


def _cited(line: str | None, on_record: list[str]) -> str | None:
    """The on-record line the verifier quoted, or None if the quote is not on record."""
    if not isinstance(line, str):
        return None
    q = " ".join(line.split()).casefold()
    for rec in on_record:
        if q == " ".join(rec.split()).casefold():
            return rec
    return None


_ADVICE = re.compile(r"\b(check|look at|inspect|compare|make sure|watch)\b", re.I)
_NEGATE = re.compile(r"\b(not|never|no|wasn't|didn't|isn't|thrown out|discarded|returned|faulty|"
                     r"false reading|misread|wrong reading)\b", re.I)


def _can_overturn(line: str, cause: dict, first_case: str) -> bool:
    """Code-side limits on what may overturn the code checks. Only an owner note made on or after the
    first complaint shift, that is not advice ('check X first'), and that does not simply describe the
    same change. Lessons and past incidents are advice or other dates, never a contradiction."""
    m = re.match(r"OWNERNOTE date=(\d{4}-\d{2}-\d{2})\s*\|", line)
    if not m or not first_case:
        return False
    try:
        if datetime.fromisoformat(m.group(1)) < datetime.fromisoformat(first_case):
            return False
    except ValueError:
        return False
    body = line.split("|", 1)[-1]
    if _ADVICE.search(body):
        return False
    value = str(cause.get("value") or "").lower()
    return not value or value not in body.lower() or bool(_NEGATE.search(body))


def _family_category(attr: str | None) -> str:
    return records.CATEGORY.get(attr or "", "environment" if attr == "weather" else "process")


def _strip_names(text: str, staff: list[dict]) -> str:
    for s in staff:
        name = s.get("name")
        if name and len(name) > 2:
            text = re.sub(re.escape(name), "a staff member", text, flags=re.I)
    return text


_OWNER_LINE = re.compile(r"\bOWNERNOTE\b[^\n]*")
_LESSON_LINE = re.compile(r"\b(?:LESSON|INCIDENT)\b[^\n]*")


async def _store_terms(sid: str, trace: Trace) -> tuple[dict, list[str]]:
    """The store's record and the words people use for it (name, city, street, aliases)."""
    texts = await memory.recall_chunks(f"STORE id={sid} name city address aliases", ["ops_records"], trace, top_k=10)
    rec = next((r for r in records.by_type(records.parse_records("\n".join(texts)), "STORE") if r.get("id") == sid), {})
    terms = {sid, sid.split("-")[0], rec.get("name", ""), rec.get("city", ""), rec.get("address", "")}
    terms |= {a.strip() for a in rec.get("aliases", "").split(";")}
    return rec, sorted({t.lower() for t in terms if t and len(t.strip()) >= 3})


async def recall_owner_and_lessons(sid: str, issue: str, trace: Trace) -> tuple[str, str]:
    """Memory first: owner notes (owner_memory) and lessons (incidents).
    The graph answer gives Cognee's reading; the exact OWNERNOTE / LESSON lines that mention this
    store or issue are added so a weak graph answer cannot hide a note."""
    rec, terms = await _store_terms(sid, trace)
    where = rec.get("name") or sid
    if rec.get("city"):
        where += f" ({rec['city']}, store id {sid})"
    lessons_ans, owner_ans, chunks = await asyncio.gather(
        memory.recall_answer(f"Lessons from past {issue} incidents at {where} or other stores. "
                             "What should be checked first?", ["incidents"], trace),
        memory.recall_answer(f"What has the owner said about {where}: its suppliers, delivery partners, "
                             "equipment, staffing or recent changes?", ["owner_memory"], trace),
        memory.recall_chunks(f"OWNERNOTE LESSON INCIDENT {sid} {issue} {where}", ["owner_memory", "incidents"],
                             trace, top_k=20),
    )
    text = "\n".join(chunks)
    owner_lines = list(dict.fromkeys(m.group(0).strip() for m in _OWNER_LINE.finditer(text)))
    lesson_lines = list(dict.fromkeys(m.group(0).strip() for m in _LESSON_LINE.finditer(text)))
    owner_sel = [ln for ln in owner_lines if any(t in ln.lower() for t in terms) or "all stores" in ln.lower()]
    lesson_sel = [ln for ln in lesson_lines if f"store={sid}" in ln or f"issue={issue}" in ln]
    owner = "\n".join(x for x in [("Owner notes on record:\n" + "\n".join(owner_sel)) if owner_sel else "",
                                   ("Graph answer: " + owner_ans) if owner_ans else ""] if x)
    lessons = "\n".join(x for x in [("Past incidents and lessons on record:\n" + "\n".join(lesson_sel)) if lesson_sel else "",
                                     ("Graph answer: " + lessons_ans) if lessons_ans else ""] if x)
    return lessons, owner


async def _progress(inc: dict, kind: str, text: str):
    store.add_update(inc["id"], kind, text)


async def gather_ops(case_store: str, trace: Trace) -> tuple[list[dict], dict[str, dict]]:
    """Pull ops records from Cognee: stores/lots/suppliers, every store's shifts, equipment, weather."""
    texts = []
    texts += await memory.recall_chunks("STORE id name city address aliases", ["ops_records"], trace, top_k=20)
    texts += await memory.recall_chunks("SUPPLIER LOT MENU STAFF", ["ops_records"], trace, top_k=40)
    store_recs = records.by_type(records.parse_records("\n".join(texts)), "STORE")
    wanted = {s["id"] for s in store_recs} | {case_store}
    queried: set[str] = set()
    for _ in range(2):  # second round picks up stores first seen inside other records
        batch = sorted(wanted - queried)
        if not batch:
            break
        queried |= set(batch)
        for res in await asyncio.gather(*[memory.recall_chunks(f"SHIFT store={sid}", ["ops_records"], trace, top_k=40)
                                          for sid in batch]):
            texts += res
        wanted |= {r["store"] for r in records.parse_records("\n".join(texts)) if r.get("store")}
    texts += await memory.recall_chunks(f"EQUIPMENT store={case_store}", ["ops_records"], trace, top_k=30)
    city = next((s.get("city") for s in store_recs if s["id"] == case_store), "")
    if city:
        texts += await memory.recall_chunks(f"WEATHER city={city}", ["ops_records"], trace, top_k=20)
    texts += await memory.recall_chunks("LOT SUPPLIER received since", ["ops_records"], trace, top_k=30)
    recs = records.parse_records("\n".join(texts))
    return recs, records.complete_shifts(recs)


_OPS_TYPES = {"STORE", "SUPPLIER", "LOT", "SHIFT", "EQUIPMENT", "WEATHER", "STAFF", "MENU", "HOLD"}


def _baseline_records(recs: list[dict], sid: str, ref: datetime) -> str:
    """Give the lead whole records, prioritizing the case store without computing a diff."""
    def at_store(r: dict) -> bool:
        return r.get("store") == sid or (r["_type"] == "STORE" and r.get("id") == sid)

    lines = []
    remaining = 16_000
    cutoff = ref.replace(tzinfo=None)
    for r in sorted(recs, key=at_store, reverse=True):
        kind = r["_type"]
        if kind not in _OPS_TYPES:
            continue
        if kind == "SHIFT" and (not r.get("date") or not r.get("shift") or records.shift_start(r) >= cutoff):
            continue
        line = kind + " " + " | ".join(f"{k}={v}" for k, v in r.items() if k != "_type")
        if len(line) <= remaining:
            lines.append(line)
            remaining -= len(line) + 1
    return "\n".join(lines)


def _records_for(category: str, recs: list[dict], case_store: str) -> list[str]:
    want = {
        "ingredient_lot": ("LOT",), "supplier": ("SUPPLIER", "LOT"), "equipment": ("EQUIPMENT",),
        "environment": ("WEATHER",), "process": ("STAFF",),
    }[category]
    out = []
    for r in recs:
        if r["_type"] in want and (r.get("store") in (None, case_store) or r["_type"] in ("LOT", "SUPPLIER", "WEATHER")):
            out.append(" | ".join(f"{k}={v}" for k, v in r.items() if k != "_type" and k != "name"))
    return out[:30]


async def run_subagent(category: str, ctx: dict) -> dict:
    relevant = [d for d in ctx["differences"] if records.CATEGORY.get(d["attribute"]) == category
                or (category == "supplier" and d["attribute"] in ("sauce_lot", "cheese_lot"))]
    payload = {
        "category": category, "complaint_shifts": ctx["case_shifts"], "relevant_differences": relevant,
        "records": _records_for(category, ctx["records"], ctx["store_id"]),
        "owner_notes": ctx["owner_notes"][:1500], "lessons": ctx["lessons"][:1500],
        "evidence_ids": [e["id"] for e in ctx["trace"].items][:12],
    }
    res = await llm.json_chat("subagent", SUBAGENT_SYSTEM.format(category=category), payload)
    return {
        "category": category, "candidate": res.get("candidate") or "",
        "supports": bool(res.get("supports")), "note": res.get("note") or "",
        "in_cases": max([d.get("cases_matching", 0) for d in relevant], default=0),
        "in_controls": 0 if any(d.get("in_all_cases") for d in relevant) else (1 if relevant else 0),
        "evidence_ids": res.get("evidence_ids") or [],
    }


def code_checks(choice: dict, cases: list[dict], controls: list[dict], shifts: dict, recs: list[dict],
                ref: datetime, complaint_ids: set[str]) -> list[dict]:
    attr, d = choice["attribute"], choice["diff"]
    value = records.cause_value(d)
    first_case = min(c["date"] for c in cases)
    checks = [
        {"name": "coverage", "passed": bool(d["in_all_cases"]),
         "detail": f"{d['cases_matching']} of {len(cases)} complaint shifts have it."},
        {"name": "control_clear", "passed": bool(d["in_all_cases"]),
         "detail": f"Control shifts ({len(controls)}) show {', '.join(map(str, d['control_values'][:6]))}."},
    ]
    if attr in ("sauce_lot", "cheese_lot"):
        lot = next((r for r in records.by_type(recs, "LOT") if r.get("id") == value), {})
        received = lot.get("received")
        checks.append({"name": "timing", "passed": bool(received and received <= first_case),
                       "detail": f"Lot {value} received {received or 'unknown'}; first complaint shift {first_case}."})
        others = [s["id"] for s in shifts.values() if s.get(attr) == value and s["id"] not in {c["id"] for c in cases}
                  and records.shift_start(s) <= ref.replace(tzinfo=None) and s["id"] not in complaint_ids]
        checks.append({"name": "counter_example", "passed": not others,
                       "detail": ("No other shift used this lot without complaints." if not others
                                  else f"Used without complaints in: {', '.join(others[:4])}.")})
    elif d.get("direction"):
        checks.append({"name": "timing", "passed": True,
                       "detail": f"Readings are {d['direction']} on the complaint shifts and normal on controls."})
    else:
        seen = records.first_seen(cases[0]["store"], attr, value, shifts)
        checks.append({"name": "timing", "passed": bool(seen and seen <= first_case),
                       "detail": f"{attr}={value} first seen {seen}; first complaint shift {first_case}."})
    return checks


def build_graph(inc: dict, cases: list[dict], cause: dict | None, recs: list[dict], owner_hit: bool,
                lesson_hit: bool, weather: list[dict]) -> dict:
    nodes, edges = [], []

    def node(nid, label, ntype, hl=False):
        if not any(n["id"] == nid for n in nodes):
            nodes.append({"id": nid, "label": label, "type": ntype, "highlight": hl})

    stores = {r["id"]: r for r in records.by_type(recs, "STORE")}
    sid = inc["store_id"]
    node(sid, stores.get(sid, {}).get("name", sid), "Store", True)
    for pid in inc["post_ids"]:
        node(f"post_{pid}", f"Complaint {pid}", "Complaint", True)
        edges.append({"from": f"post_{pid}", "to": sid, "label": "at"})
    for c in cases:
        node(c["id"], f"{c['date']} {c['shift']}", "Shift", True)
        edges.append({"from": sid, "to": c["id"], "label": "runs"})
    if cause and cause.get("attribute"):
        attr, val = cause["attribute"], cause.get("value")
        if attr in ("sauce_lot", "cheese_lot"):
            node(val, f"Lot {val}", "IngredientLot", True)
            for c in cases:
                edges.append({"from": c["id"], "to": val, "label": "used lot"})
            lot = next((r for r in records.by_type(recs, "LOT") if r.get("id") == val), {})
            sup = next((r for r in records.by_type(recs, "SUPPLIER") if r.get("id") == lot.get("supplier")), None)
            if sup:
                node(sup["id"], sup.get("name", sup["id"]), "Supplier", True)
                edges.append({"from": val, "to": sup["id"], "label": "from"})
        else:
            ntype = {"walkin_max_f": "Equipment", "oven_avg_f": "Equipment", "courier": "Supplier"}.get(attr, "Process")
            cid = f"cause_{attr}"
            node(cid, cause.get("label", attr), ntype, True)
            for c in cases:
                edges.append({"from": c["id"], "to": cid, "label": attr})
    if weather:
        w = weather[0]
        wid = f"weather_{w.get('city')}_{w.get('date')}"
        node(wid, f"Weather {w.get('date')} low {w.get('low_f')}°F", "WeatherReading")
        edges.append({"from": cases[0]["id"] if cases else sid, "to": wid, "label": "weather"})
    if owner_hit:
        node("owner_note", "Owner note", "OwnerNote", True)
        target = cause.get("value") if cause and cause.get("attribute") in ("sauce_lot", "cheese_lot") else sid
        edges.append({"from": "owner_note", "to": target, "label": "informs"})
    if lesson_hit:
        node("lesson", "Lesson from past incident", "Lesson")
        edges.append({"from": "lesson", "to": sid, "label": "taught"})
    return {"nodes": nodes, "edges": edges}


async def investigate(inc_id: str) -> dict:
    inc = store.get_incident(inc_id)
    settings = config.load_settings()
    mode = settings["mode"]
    inc.update({"mode": mode, "memory_enabled": settings["memory_enabled"], "status": "investigating"})
    store.save_incident(inc)
    trace = Trace()
    t0 = time.monotonic()
    timing: dict[str, float] = {}

    def mark(step: str):
        timing[step] = round(time.monotonic() - t0, 2)

    sid, issue = inc["store_id"], inc["issue_type"]
    inc.pop("escalation", None)  # A follow-up can turn a single report into a cluster.
    if len(inc["post_ids"]) == 1 and (issue == "hygiene" or any(_HYGIENE.search(t) for t in inc["post_texts"])):
        # Send the safety check immediately, without waiting for retrieval or diagnosis.
        await _progress(inc, "assessment", f"Single hygiene report at {sid}. Alerting the store manager.")
        mark("assessment_s")
        reason = ("Single hygiene report: escalated to the store manager for an immediate food-safety check; "
                  "no root cause claimed from one report.")
        inc.update({
            "status": "reported", "cause": None, "unresolved": [reason], "findings": [],
            "escalation": {"kind": "hygiene", "to": "store manager", "reason": reason},
            "verifier": {"verdict": "unresolved", "checks": [
                {"name": "single_hygiene_report", "passed": False, "detail": reason}]},
            "diff": {"case_shifts": [], "control_shifts": [], "differing": []},
            "evidence": [], "graph": build_graph(inc, [], None, [], False, False, []),
            "lessons_used": "", "owner_notes_used": "", "timing": timing,
        })
        mark("diagnosis_s")
        store.save_incident(inc)
        if not inc.get("eval"):
            body = (f"Perform an immediate food-safety check at {sid}. Review report {inc['post_ids'][0]} "
                    f"and document the findings for incident {inc['id']}. No cause has been established.")
            store.add_action(inc["id"], "ticket", "done", f"Hygiene check at {sid}", body)
        await _progress(inc, "final", f"Escalated to the {sid} manager for a hygiene check. "
                        "No root cause claimed from one report.")
        if not inc.get("eval"):
            await actions.after_report(inc)
            asyncio.create_task(remember_incident(inc))
        return inc

    ref = datetime.fromisoformat(inc["reference_time"])
    await _progress(inc, "assessment",
                    f"{len(inc['post_ids'])} {issue} complaint(s) at {sid}. Checking owner notes, lessons, "
                    f"lots, equipment and staffing" + ("." if settings["memory_enabled"] else " (Cognee is OFF)."))
    mark("assessment_s")

    # 1) Memory first: lessons and owner notes; 2) ops records from Cognee (in parallel).
    (lessons, owner_notes), (recs, shifts) = await asyncio.gather(
        recall_owner_and_lessons(sid, issue, trace), gather_ops(sid, trace))
    mark("memory_s")
    case_ids = sorted(set(inc["case_shift_ids"]))
    cases = [shifts[c] for c in case_ids if c in shifts]
    if mode == "llm_only":
        cases = [c for c in cases if records.shift_start(c) < ref.replace(tzinfo=None)]
    staff = records.by_type(recs, "STAFF")
    weather = [w for w in records.by_type(recs, "WEATHER") if w.get("date") in {c["date"] for c in cases}]
    unresolved: list[str] = []
    if not cases:
        unresolved.append("No shift records found in memory for the complaint times.")
    controls, differences = [], []
    findings: list[dict] = []
    if mode == "control_diff":
        complaint_ids = await all_complaint_shift_ids(trace)
        controls = records.select_controls(case_ids, shifts, ref, complaint_ids) if cases else []
        differences = records.diff_shifts(cases, controls)
        shared = ", ".join(d["attribute"] for d in differences if d["in_all_cases"])
        await _progress(inc, "progress",
                        f"Compared {len(cases)} complaint shift(s) with {len(controls)} control shift(s). "
                        f"Shared differences: {shared or 'none'}.")
        mark("diff_s")
        ctx = {"store_id": sid, "case_shifts": cases, "differences": differences, "records": recs,
               "owner_notes": owner_notes, "lessons": lessons, "trace": trace}
        # 3) Subagents in parallel, one per category.
        findings = list(await asyncio.gather(*[run_subagent(c, ctx) for c in CATEGORIES]))
        await _progress(inc, "progress", "Subagents reported: " + "; ".join(
            f"{f['category']}: {f['note'][:90]}" for f in findings if f["note"]))
        allowed = {d["attribute"]: d for d in differences if d["in_all_cases"]}
        pre_checks = {a: code_checks({"attribute": a, "diff": d}, cases, controls, shifts, recs, ref, complaint_ids)
                      for a, d in allowed.items()}
        supported = [a for a, ch in pre_checks.items() if all(c["passed"] for c in ch)]
        lead = await llm.json_chat("lead", LEAD_SYSTEM, {
            "mode": mode, "complaints": inc["post_texts"], "case_shifts": cases,
            "differences": differences, "candidate_checks": pre_checks, "findings": findings,
            "owner_notes": owner_notes[:2000], "lessons": lessons[:2000]}, model=config.AGENT_MODEL)
        attr = lead.get("attribute")
        # The code diff and checks stay the source of truth; the lead chooses among them.
        if attr not in allowed or (attr not in supported and supported):
            attr = (supported or list(allowed) or [None])[0]
    else:
        await _progress(inc, "progress", f"LLM-only review of {len(cases)} complaint shift(s) and recalled records.")
        lead = await llm.json_chat("lead", LLM_ONLY_SYSTEM, {
            "mode": mode, "complaints": inc["post_texts"], "complaint_shifts": cases,
            "recalled_records": _baseline_records(recs, sid, ref),
            "owner_notes": owner_notes, "lessons": lessons}, model=config.AGENT_MODEL)
        attr, allowed = lead.get("attribute"), {}

    cause = None
    verifier = {"verdict": None, "checks": []}
    if attr and attr in allowed:
        d = allowed[attr]
        cause = {"attribute": attr, "value": records.cause_value(d), "label": records.describe_cause(d, recs),
                 "summary": lead.get("summary") or "", "confidence": lead.get("confidence") or "medium"}
        # 4) Verifier: code checks first, then an LLM read of owner notes and lessons.
        checks = code_checks({"attribute": attr, "diff": d}, cases, controls, shifts, recs, ref, complaint_ids)
        passed = all(c["passed"] for c in checks)
        code_verdict = "supported" if passed else ("contradicted" if not d["in_all_cases"] else "unresolved")
        first_case = min(c["date"] for c in cases)
        v = await llm.json_chat("verifier", VERIFIER_SYSTEM, {
            "claim": cause, "checks": checks, "code_verdict": code_verdict, "first_case": first_case,
            "owner_notes": owner_notes[:1500], "lessons": lessons[:1500]}, model=config.AGENT_MODEL)
        verdict = code_verdict
        # Only a complete owner note can overturn a supported cause.
        cited = _cited(v.get("contradicting_line"), _on_record(owner_notes))
        if cited and not _can_overturn(cited, cause, first_case):
            cited = None
        if code_verdict == "supported" and v.get("verdict") in ("contradicted", "unresolved") and cited:
            verdict = "unresolved"
            checks.append({"name": "owner_notes", "passed": False, "detail": f"{v.get('reason', '')} On record: {cited}"})
        elif code_verdict == "supported" and v.get("verdict") in ("contradicted", "unresolved"):
            checks.append({"name": "owner_notes", "passed": True,
                           "detail": "No owner note or lesson on record contradicts the claim. "
                                     f"(Verifier concern not backed by a note: {v.get('reason', '')})"})
        else:
            checks.append({"name": "owner_notes", "passed": True, "detail": v.get("reason", "No contradiction found.")})
        cause["verdict"] = verdict
        verifier = {"verdict": verdict, "checks": checks}
    elif attr and mode == "llm_only":
        cause = {"attribute": attr, "value": lead.get("value"), "label": f"{attr} = {lead.get('value')}",
                 "summary": lead.get("summary") or "", "confidence": lead.get("confidence") or "medium",
                 "verdict": "unverified"}
    else:
        fallback = ("No input differs between complaint and control shifts." if mode == "control_diff"
                    else "The recalled records do not establish a cause.")
        unresolved += lead.get("unresolved") or [fallback]

    mark("diagnosis_s")
    if cause:
        if isinstance(cause["value"], str):
            cause["value"] = _strip_names(cause["value"], staff)
        if cause["attribute"] in {"new_hire_on_shift", "staff", "employee"}:
            cause["label"] = "Possible process or training gap on the shift"
        else:
            cause["label"] = _strip_names(cause["label"], staff)
        cause["summary"] = _strip_names(cause["summary"], staff)

    owner_hit = bool(cause and owner_notes and cause.get("value") and (
        str(cause["value"]).lower() in owner_notes.lower()
        or any(w in owner_notes.lower() for w in ("supplier", "courier", "delivery", "fridge", "oven"))))
    lesson_hit = bool(lessons and sid.split("-")[0] in lessons.lower())
    inc.update({
        "status": "reported", "cause": cause, "unresolved": unresolved, "findings": findings,
        "diff": {"case_shifts": cases, "control_shifts": controls, "differing": differences},
        "evidence": trace.items, "verifier": verifier,
        "graph": build_graph(inc, cases, cause, recs, owner_hit, lesson_hit, weather),
        "lessons_used": lessons[:600], "owner_notes_used": owner_notes[:600], "timing": timing,
    })
    store.save_incident(inc)
    if cause:
        await _progress(inc, "final", f"Likely cause: {cause['label']} ({cause['verdict']}). {cause['summary']}")
    else:
        await _progress(inc, "final", "Cause unresolved. " + " ".join(unresolved))

    # 5) Actions, then write the incident back into memory for later investigations.
    if not inc.get("eval"):
        await actions.after_report(inc)
        asyncio.create_task(remember_incident(inc))
    return inc


async def remember_incident(inc: dict):
    cause = inc.get("cause") or {}
    line = (f"INCIDENT id={inc['id']} | date={inc.get('first_date', '')} | "
            f"store={inc['store_id']} | issue={inc['issue_type']} | cause={cause.get('label', 'unresolved')} | "
            f"verdict={cause.get('verdict')} | status={inc['status']}")
    findings = "\n".join(f"FINDING incident={inc['id']} | category={f['category']} | note={f['note']}"
                         for f in inc.get("findings", []))
    try:
        await memory.remember(line + "\n" + findings, "incidents", node_set=[inc["id"], inc["store_id"]])
    except Exception as exc:  # memory write must not break the report
        store.add_update(inc["id"], "info", f"Could not write incident to memory: {exc}")
