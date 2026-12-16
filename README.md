# Why Was It Soggy?

*Restaurant complaint root-cause agent (codename CrustTrace: the Python package and commands keep that name).*

CrustTrace watches social posts about a restaurant chain, links each complaint to the store, shift, ingredient lot, equipment and supplier behind it, and tells the owner the likely cause with evidence. It remembers what the owner says and learns from corrections.

- **Track:** 5, Company Brain (ontology-grounded graph across internal sources, plus actions)
- **Memory:** Cognee knowledge graph + vectors, 5 datasets, OWL ontology
- **Build history:** Entire checkpoints (see "Entire decision story")
- **Sponsors used:** Cognee, Entire, AIsa (LLM gateway + live X and Reddit search), Snyk (see "Sponsor tools and where they run")

All data in this repo is fictional sample data for "Slice & Co", a 5-store pizza chain.

## For judges (start here)

**[docs/JUDGES.md](docs/JUDGES.md)** maps every mandatory and bonus requirement to the file, commit or command that shows it, and says plainly what works and what was not built.

| Result (seeded scenarios, measured) | Value |
| --- | --- |
| Control comparison + verifier, Cognee on | 7/7 correct, precision 1.00, recall 1.00, 13.6 s per investigation |
| LLM-only baseline (v1) | 6/7, precision 0.83: it blamed a sauce lot that 3 of 5 control shifts also used |
| Cognee off (ablation) | recall 0.00: the agent cannot name any cause |
| Integrated `main`, S1 to S8 | 8/8; first assessment 1.5 s against a 30 s target |
| Decision commit (Entire) | [`893b65d`](https://github.com/Abhishek-Khelge/crusttrace/commit/893b65d), write-up in [docs/DECISION.md](docs/DECISION.md) |
| One-command check | `bash scripts/verify.sh` prints PASS or FAIL |

## Quick start (macOS)

```bash
python3 -m venv .venv && source .venv/bin/activate   # Python 3.10-3.13
pip install -r requirements.txt
cp .env.example .env            # then put your AIsa key in .env (never commit it)
python -m crusttrace.doctor     # checks the LLM and Cognee
python -m crusttrace.load --reset   # builds the Cognee graph from data/ (a few minutes)
uvicorn crusttrace.app:app --port 8000
```

Open http://localhost:8000.

## Verify in one command (for judges)

```bash
cp .env.example .env            # put your AIsa key in .env first
bash scripts/verify.sh
```

From a fresh clone the script creates `.venv` (with `uv` if installed), installs `requirements.txt`, stops with a clear message if `.env` or `AISA_API_KEY` is missing (the key is never printed), runs `python -m crusttrace.doctor` and `eval/check_data.py`, builds the Cognee memory only if `.cognee_data/` does not exist yet (a few minutes), then runs eval scenario S1 (`python -m crusttrace.eval --only S1`). It ends with `PASS` or `FAIL` and exits 0 or 1.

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

1. **Collect** posts from the sample feed (`data/posts/live.json`, via **Simulate next post**) or live from X and Reddit. `crusttrace/social.py` searches both through AIsa (`search_x`, `search_reddit`, and `search_social`, which runs both at once and keeps going if one fails). Author handles are stored only as a 6-character hash. Live posts are shown, never saved to the repo.
2. **Triage** labels each post (issue, item, store, shift). Post text is treated as data; injection attempts are flagged.
3. **Group** recalls earlier complaints for the same store and issue family from Cognee.
4. **Investigate**: recall lessons and owner notes first, recall ops records, diff complaint shifts against control shifts in code, run 5 category subagents in parallel, let the lead pick among supported differences.
5. **Verify**: coverage, controls clear, timing, counter-example, owner-note contradiction. Person names never appear in a cause.
6. **Act**: ticket to the store manager (Slack if `SLACK_WEBHOOK_URL` is set), lot hold, customer reply drafts that wait for approval.
7. **Learn**: owner feedback becomes a Lesson in Cognee, and `cognee.improve` runs on the datasets.

## Evals

```bash
python -m crusttrace.eval                   # control_diff (current design)
python -m crusttrace.eval --mode llm_only   # v1 baseline: LLM names a cause from recalled text
python -m crusttrace.eval --no-memory       # ablation: Cognee off
python -m crusttrace.eval --only S1         # one scenario (or S1,S3)
python eval/check_data.py                   # offline check that the sample data matches eval/ground_truth.json
```

Eight seeded scenarios in `eval/ground_truth.json`, each with a trap (cold weather, a new hire on one shift, a single mild complaint, an injection post, a hair in a pizza with nothing in the records to explain it). Results go to `eval/results_*.json`.

## Demo script (3 minutes)

1. Show the graph (Graph button) with ops data and earlier posts.
2. Owner chat: "Mission moved to a new tomato supplier on Monday." Restart the app.
3. Click **Simulate next post**. CrustTrace reports sauce lot B-114 from the new supplier, cites the owner's note, sends a ticket and drafts replies.
4. Click **Correct** and add "For sauce issues, check the walk-in fridge log too." Restart. Simulate the SoMa post: it checks the fridge first.
5. Toggle **Memory off** and show the agent cannot find a cause.
6. Ask the build panel: "Why does CrustTrace compare against control stores?"

## Sponsor tools and where they run

| Sponsor | What it does here | Where it runs |
| --- | --- | --- |
| Cognee | Knowledge graph and vector memory for all 5 datasets, OWL ontology, `recall` at runtime, `improve` after owner feedback | In the app process on your machine. Data in `.cognee_data/`. Embeddings are local (fastembed); graph extraction calls the AIsa LLM |
| AIsa | One key for the LLM gateway (agent, fast and Cognee models) and for live X and Reddit search in the collector | `https://api.aisa.one` (`/v1` for the LLM, `/apis/v1` for search) |
| Entire | Records each coding-agent commit as a checkpoint with its session. The decision story and the Ask-the-build panel come from these | On the developer's machine (git hooks, `.entire/`). Checkpoint excerpts are loaded into `build_history` |
| Snyk | Scans our code and `requirements.txt` for vulnerabilities (task D in `docs/AGENT_TASKS.md`) | Build time, from the coding agent. Not part of the running app |

## Entire decision story

Entire is enabled in this repo, so each commit made in a Claude Code session becomes a checkpoint. The decision (v1 `llm_only` against v2 `control_diff`, with precision and recall) is written up in `docs/DECISION.md`. See `docs/AGENT_TASKS.md` for the tracked coding-agent tasks. After the decision commit:

```bash
entire checkpoint explain <id>          # copy the decision part
# save it as data/build/checkpoint_<id>.md with the ID on line 1
python -m crusttrace.load --only build
```

Sessions never open `.env`, because Entire transcripts are public.

## Configuration (.env)

Models run on the AIsa free tier. Qwen 3.x thinks by default, so `crusttrace/llm.py` turns thinking off (`enable_thinking: false`) to keep calls near one second.

| Key | Default | Notes |
| --- | --- | --- |
| `AISA_API_KEY` | none | Required. LLM gateway, X search and Reddit search |
| `AGENT_MODEL` | `qwen3.7-flash` | Lead investigator and verifier. Check `curl https://api.aisa.one/v1/models` |
| `FAST_MODEL` | `qwen-flash` | Triage, subagents, replies |
| `COGNEE_MODEL` | same as `FAST_MODEL` | Graph extraction inside Cognee |
| `SLACK_WEBHOOK_URL` | none | Optional ticket destination |
| `MOCK_LLM`, `MOCK_MEMORY` | false | Offline tests only. Never for the demo |

Cognee settings are derived from these (custom OpenAI-compatible provider at AIsa, local fastembed embeddings). Override any `LLM_*` or `EMBEDDING_*` variable in `.env` if needed.
