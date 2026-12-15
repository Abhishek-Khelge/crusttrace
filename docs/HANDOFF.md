# Handoff: state at 14:45 PST, Dec 15

## Done

**`main`** (3 commits)
- The scaffold is imported, and Entire is turned on for Claude Code (`.entire/`, `.claude/settings.json`).
- Models: AIsa free tier. `qwen3.7-flash` is the agent, `qwen-flash` is the fast model and Cognee's model. Qwen thinking is off, so calls take about 1 s. GPT and Claude models on AIsa return 402 (top-up required).
- `python -m crusttrace.doctor` passes. `python -m crusttrace.load --reset` builds the whole graph in about 2 min.

**`claude/eval-decision-d19f34`** (worktree `.claude/worktrees/eval-decision-d19f34`)
- `eval.py`: adds `--only S1`, `--strict`, `--no-owner-memory` and per-investigation timing.
- `llm.py`: caps parallel AIsa calls and backs off on 429 and 5xx.
- `memory.py`: `recall_chunks` ignored its dataset filter. It also lost 5 of 40 shift records when a chunk boundary split a record line.
- `investigate.py`: owner notes and lessons never reached the agents.
- Last commit is a WIP verifier fix that has not been run (see pending item 1).
- Last eval result (control_diff, before the WIP commit): the right attribute was found in all 5 cause scenarios. The verifier marked S1 to S3 "unresolved", so they don't count as reported. Precision is 1.0, recall 0.4, and 4 of 7 scenarios are correct. Each investigation takes about 14.6 s, and the first assessment comes after about 1.4 s.

**`claude/ui-demo-1015e6`** (worktree `.claude/worktrees/ui-demo-1015e6`)
- UI and API for the demo path: time limits, a status bar, a memory panel, an inline graph path, an Ask-the-build fallback, lessons that stay store-neutral, and memory-off steps shown as skipped.
- This session was stopped mid-turn, so the 7 demo steps are not all verified in a browser.

**`claude/collector-verify-ba3048`** (worktree `.claude/worktrees/collector-verify-ba3048`)
- `social.py`: adds `search_reddit` and `search_social` (X and Reddit together, author handles hashed). Both were tested live.
- Scenario S8: a hair-in-food post (`x_1009`, oakland-03, 2026-12-13 lunch). The correct result is unresolved.
- `scripts/verify.sh` prints PASS once `--only` from the eval branch is merged.
- README updated.

## Pending, in order
1. **Verifier:** finish the WIP commit on the eval branch so S1 to S3 come out `supported`. Rerun `python -m crusttrace.eval`.
2. **Merge:** merge the 3 branches into `main`. They touch different files, so conflicts should be small. Then run `python -m crusttrace.load --reset`, because S8 added a post.
3. **Small fixes:** in `crusttrace/app.py`, point `POST /api/social/pull` at `social.search_social`. In `crusttrace/doctor.py`, stop printing the key prefix and exit 1 when any check fails.
4. **Decision commit:** run `eval --mode llm_only` and `eval --mode control_diff`. Write `docs/DECISION.md`: v1 vs v2, what v1 blamed in each scenario, and precision and recall for both. Commit with the subject `Decision: control-shift diff + verifier instead of LLM-only diagnosis`.
5. **Ablation:** run `eval --no-memory` and `eval --no-owner-memory`. Add a table to `docs/DECISION.md` and commit.
6. **Demo:** run `uvicorn crusttrace.app:app --port 8000` and click through the 7 steps in README "Demo script".
7. **Entire stretch:** find the decision commit with `entire checkpoint list`. Save the output of `entire checkpoint explain <id>` to `data/build/checkpoint_<id>.md` with the ID on line 1. Run `python -m crusttrace.load --only build`, then ask the build panel. Optional: open a Trail on the verifier change.
8. **Snyk:** you sign in with `npx snyk auth`, then run `npx snyk test --file=requirements.txt` and `npx snyk code test`. Fix and commit.
9. **Before push:** run `entire checkpoint explain <id> --full` and look for keys. Check the git email. Push. Rotate the AIsa key after judging.
10. **Backup:** record a backup demo video.

## Rules
- Never open, cat or print `.env`. Entire checkpoints hold agent transcripts.
- Use AIsa Qwen models only. On a 429, lower concurrency.
- Commit small and often.
