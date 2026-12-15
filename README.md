# CrustTrace

CrustTrace watches social posts about a restaurant chain, links each complaint to the store, shift, ingredient lot, equipment and supplier behind it, and tells the owner the likely cause with evidence. It remembers what the owner says and learns from corrections.

- **Track:** 5, Company Brain (ontology-grounded graph across internal sources, plus actions)
- **Memory:** Cognee knowledge graph + vectors, 5 datasets, OWL ontology
- **Build history:** Entire checkpoints (see "Entire decision story")
- **Sponsors used:** Cognee, Entire, AIsa (LLM gateway + live X search), Snyk

All data in this repo is fictional sample data for "Slice & Co", a 5-store pizza chain.

## Quick start (macOS)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # then put your AIsa key in .env (never commit it)
python -m crusttrace.doctor     # checks the LLM and Cognee
python -m crusttrace.load --reset   # builds the Cognee graph from data/ (a few minutes)
uvicorn crusttrace.app:app --port 8000
```

Open http://localhost:8000.

## How the agent uses memory at runtime

| Dataset | Holds | Written by | Read by |
| --- | --- | --- | --- |
| `ops_records` | Stores, shifts, lots, suppliers, equipment, weather | `load.py`, lot holds | Triage (store aliases), investigators |
| `social_posts` | Triaged complaints | Triage agent | Grouping, control selection |
| `owner_memory` | Owner statements and corrections | Owner chat agent | Lead investigator, verifier |
| `incidents` | Past incidents, findings, lessons | Investigators, feedback | Lead investigator, first |
| `build_history` | Entire checkpoint excerpts | `load.py --only build` | Ask-the-build panel |

Every fact the agents reason over comes from `cognee.recall` at runtime (`CHUNKS_LEXICAL` for exact records, `GRAPH_COMPLETION` for owner notes and lessons). SQLite holds only job state. Turn **Memory off** in the UI and the agent cannot name a cause.

## Pipeline

1. **Triage** labels each post (issue, item, store, shift). Post text is treated as data; injection attempts are flagged.
2. **Group** recalls earlier complaints for the same store and issue family from Cognee.
3. **Investigate**: recall lessons and owner notes first, recall ops records, diff complaint shifts against control shifts in code, run 5 category subagents in parallel, let the lead pick among supported differences.
4. **Verify**: coverage, controls clear, timing, counter-example, owner-note contradiction. Person names never appear in a cause.
5. **Act**: ticket to the store manager (Slack if `SLACK_WEBHOOK_URL` is set), lot hold, customer reply drafts that wait for approval.
6. **Learn**: owner feedback becomes a Lesson in Cognee, and `cognee.improve` runs on the datasets.

## Evals

```bash
python -m crusttrace.eval                   # control_diff (current design)
python -m crusttrace.eval --mode llm_only   # v1 baseline: LLM names a cause from recalled text
python -m crusttrace.eval --no-memory       # ablation: Cognee off
```

Seven seeded scenarios in `eval/ground_truth.json`, each with a trap (cold weather, a new hire on one shift, a single mild complaint, an injection post). Results go to `eval/results_*.json`.

## Demo script (3 minutes)

1. Show the graph (Graph button) with ops data and earlier posts.
2. Owner chat: "Mission moved to a new tomato supplier on Monday." Restart the app.
3. Click **Simulate next post**. CrustTrace reports sauce lot B-114 from the new supplier, cites the owner's note, sends a ticket and drafts replies.
4. Click **Correct** and add "For sauce issues, check the walk-in fridge log too." Restart. Simulate the SoMa post: it checks the fridge first.
5. Toggle **Memory off** and show the agent cannot find a cause.
6. Ask the build panel: "Why does CrustTrace compare against control stores?"

## Entire decision story

See `docs/AGENT_TASKS.md` for the tracked coding-agent tasks, including the v1 (llm_only) against v2 (control_diff) decision. After that commit:

```bash
entire checkpoint explain <id>          # copy the decision part
# save it as data/build/checkpoint_<id>.md with the ID on line 1
python -m crusttrace.load --only build
```

## Configuration (.env)

| Key | Default | Notes |
| --- | --- | --- |
| `AISA_API_KEY` | none | Required. LLM gateway and X search |
| `AGENT_MODEL` | `gpt-4.1-mini` | Lead investigator and verifier. Check `curl https://api.aisa.one/v1/models` |
| `FAST_MODEL` | same as agent | Triage, subagents, replies |
| `COGNEE_MODEL` | same as fast | Graph extraction inside Cognee |
| `SLACK_WEBHOOK_URL` | none | Optional ticket destination |
| `MOCK_LLM`, `MOCK_MEMORY` | false | Offline tests only. Never for the demo |

Cognee settings are derived from these (custom OpenAI-compatible provider at AIsa, local fastembed embeddings). Override any `LLM_*` or `EMBEDDING_*` variable in `.env` if needed.
