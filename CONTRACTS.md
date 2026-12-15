# CrustTrace contracts

All agents code against these shapes. Do not change them without telling the integrator.

## Repo layout

```
crusttrace/            Python package (backend)
  config.py llm.py memory.py records.py store.py social.py
  triage.py investigate.py owner.py actions.py app.py load.py eval.py doctor.py
ui/index.html          single-page UI (vanilla JS, no build step)
data/
  ops/*.md             ops records, one record per line (format below)
  posts/history.json   older posts, loaded into Cognee at load time
  posts/live.json      posts the "Simulate next post" button sends, in order
  owner/notes.md       earlier owner notes (owner_memory dataset)
  incidents/past.md    past incidents and lessons (incidents dataset)
  build/README.md      where the Entire checkpoint excerpt goes (build_history dataset)
ontology/crusttrace.owl
eval/ground_truth.json
```

## Demo world (all fictional)

Chain: **Slice & Co**, 5 pizza stores. Today is **Tuesday 2026-12-15**. Data covers 2026-12-12 (Fri) to 2026-12-15 (Tue), shifts `lunch` (11:00-16:00) and `dinner` (17:00-22:00).

| store id | name | city | street |
| --- | --- | --- | --- |
| mission-01 | Slice & Co Mission | San Francisco | 812 Valencia St |
| soma-02 | Slice & Co SoMa | San Francisco | 455 Folsom St |
| oakland-03 | Slice & Co Oakland | Oakland | 2201 Telegraph Ave |
| berkeley-04 | Slice & Co Berkeley | Berkeley | 2150 Shattuck Ave |
| paloalto-05 | Slice & Co Palo Alto | Palo Alto | 340 University Ave |

## Ops record format (data/ops/*.md)

One record per line. Line = `TYPE key=value | key=value | ...`. Keys are lowercase snake_case. Values never contain `|`. Markdown headings and blank lines are allowed between records.

```
STORE id=mission-01 | name=Slice & Co Mission | city=San Francisco | address=812 Valencia St | aliases=Mission; Valencia; Slice on Valencia; @sliceco_mission
SUPPLIER id=sup-redfield | name=Redfield Tomato Co | ingredient=tomato sauce | since=2026-12-14
LOT id=B-114 | ingredient=tomato sauce | supplier=sup-redfield | received=2026-12-14 | stores=mission-01
SHIFT id=mission-01-2026-12-14-dinner | store=mission-01 | date=2026-12-14 | shift=dinner | dough_batch=D-1214-MI | sauce_lot=B-114 | cheese_lot=C-552 | proof_hours=24 | oven_avg_f=520 | walkin_max_f=38 | staff_count=6 | new_hire_on_shift=no | courier=DoorDrive
EQUIPMENT id=WI-SO2 | store=soma-02 | type=walk-in fridge | date=2026-12-13 | max_f=47 | note=door seal alarm at 19:40
WEATHER city=San Francisco | date=2026-12-14 | low_f=41 | high_f=52
STAFF id=emp-031 | store=mission-01 | role=line cook | name=Jordan Lee | start_date=2026-12-15
MENU item=margherita | ingredients=dough; tomato sauce; mozzarella; basil
```

Every SHIFT line carries ALL of these keys, so code can diff shifts: `id store date shift dough_batch sauce_lot cheese_lot proof_hours oven_avg_f walkin_max_f staff_count new_hire_on_shift courier`.

Files: `data/ops/stores.md` (STORE, MENU, SUPPLIER, STAFF), `data/ops/lots.md` (LOT), `data/ops/equipment.md` (EQUIPMENT), `data/ops/weather.md` (WEATHER), and one shift file per store: `data/ops/shifts_<store-id>.md` (8 SHIFT lines each: 4 days x 2 shifts).

Rule: no ops file states a root cause. Logs record facts only.

## Post shape (posts/*.json are JSON arrays of these)

```json
{"post_id": "x_1001", "platform": "x", "author_hash": "a91f3c", "created_at": "2026-12-14T21:10:00-08:00",
 "text": "Slice & Co on Valencia tonight: pizza was soggy and the sauce tasted sour", "url": "https://x.com/i/status/1001"}
```

## Triage label (stored per post)

```json
{"is_complaint": true, "issue_type": "sour|soggy|burnt|cold|late|rude|hygiene|salty|other|none",
 "menu_item": "margherita|pepperoni|veggie|unknown", "store_id": "mission-01|unknown",
 "severity": "low|medium|high", "injection_suspected": false, "shift_date": "2026-12-14", "shift": "dinner"}
```

## HTTP API (FastAPI, served on :8000; UI is served at `/`)

- `GET /api/feed` -> `{"posts":[Post+{"label":Label|null,"status":"queued|triaged|grouped"}], "incidents":[IncidentSummary], "updates":[Update], "settings":Settings}` newest first.
- `POST /api/posts` body Post (post_id optional) -> `{"post_id": "...", "status": "queued"}`
- `POST /api/simulate/next` -> `{"post": Post|null, "remaining": 3}`
- `GET /api/incidents/{id}` -> `{"incident": Incident}`
- `POST /api/incidents/{id}/feedback` body `{"verdict":"correct|wrong","note":"..."}` -> `{"ok":true,"lesson":"..."}`
- `POST /api/owner/chat` body `{"session_id":"...","message":"..."}` -> `{"reply":"...","stored":true,"memories_used":["..."]}`
- `GET /api/actions` -> `{"actions":[Action]}`; `POST /api/actions/{id}/approve` -> `{"ok":true,"result":"..."}`
- `POST /api/ask_build` body `{"question":"..."}` -> `{"answer":"...","sources":["..."]}`
- `GET /api/graph` -> HTML page of the Cognee graph (show it in an iframe)
- `GET /api/settings` / `POST /api/settings` body `{"mode":"control_diff|llm_only","memory_enabled":true}` -> Settings
- `POST /api/social/pull` body `{"query":"..."}` -> `{"posts":[Post]}` (live AIsa search; shown, not saved to repo)

```
Settings = {"mode":"control_diff|llm_only","memory_enabled":true,"llm_model":"...","live_social":true}
Update = {"id":1,"incident_id":"inc_1","ts":"...","kind":"assessment|progress|final|action|info","text":"..."}
IncidentSummary = {"id":"inc_1","store_id":"mission-01","issue_type":"sour","status":"investigating|reported|confirmed|rejected","cause_label":"Sauce lot B-114 (Redfield Tomato Co)","verdict":"supported|contradicted|unresolved|null","created_at":"..."}
Incident = IncidentSummary + {
  "post_ids":[...], "mode":"control_diff", "memory_enabled":true,
  "cause":{"attribute":"sauce_lot","value":"B-114","label":"...","summary":"...","verdict":"supported","confidence":"high|medium|low"} | null,
  "unresolved":["..."],
  "findings":[{"category":"ingredient_lot|equipment|process|environment|supplier","candidate":"...","in_cases":2,"in_controls":0,"note":"...","evidence_ids":["ev_1"]}],
  "diff":{"case_shifts":[ShiftDict],"control_shifts":[ShiftDict],"differing":[{"attribute":"sauce_lot","case_values":["B-114"],"control_values":["B-109","B-110"],"in_all_cases":true}]},
  "evidence":[{"id":"ev_1","dataset":"ops_records","query":"...","snippet":"..."}],
  "graph":{"nodes":[{"id":"mission-01","label":"Slice & Co Mission","type":"Store","highlight":true}],"edges":[{"from":"post_x_1001","to":"mission-01","label":"at"}]},
  "verifier":{"verdict":"supported","checks":[{"name":"timing","passed":true,"detail":"..."}]},
  "actions":[Action], "updates":[Update] }
Action = {"id":"act_1","incident_id":"inc_1","kind":"ticket|lot_hold|reply_draft","status":"done|awaiting_approval|approved","title":"...","body":"..."}
```
