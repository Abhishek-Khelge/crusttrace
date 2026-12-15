# Tracked coding-agent tasks (run in Claude Code or Codex with Entire enabled)

Rules for every session:
- Never open, print or `cat` `.env`. Entire saves transcripts in public checkpoints.
- Commit after each task with a clear message. Small commits make small, readable checkpoints.
- Run tasks A and D in parallel in two Git worktrees if you have two agents.

## A. Setup and smoke test
```
Read README.md and CONTRACTS.md. Create .venv, install requirements.txt, then run
`python -m crusttrace.doctor`. If the LLM or Cognee check fails, fix it in crusttrace/config.py
or crusttrace/memory.py (not in .env, and never print .env). Re-run doctor until both pass.
Commit each fix separately.
```

## B. Build memory
```
Run `python -m crusttrace.load --reset`. If any dataset fails to load, fix the cause and rerun.
Then run `python -m crusttrace.eval`. Fix any scenario that fails because of a code bug
(not by changing the data). Commit.
```

## C. Decision story (this is the checkpoint for the demo)
```
Run `python -m crusttrace.eval --mode llm_only` and `python -m crusttrace.eval --mode control_diff`.
Compare the two results per scenario (eval/results_*.json). Write docs/DECISION.md with:
what we tried (v1: the LLM names a cause from recalled memory), what we learned (which scenarios
v1 got wrong and what it blamed, e.g. weather or a new hire), and what changed (v2: control-shift
diff in code + verifier, kept as the default mode). Include the precision and recall numbers.
Commit with the message "Decision: control-shift diff + verifier instead of LLM-only diagnosis".
```

## D. Security (Snyk)
```
Scan this repo for security vulnerabilities in my code and third-party libraries using Snyk,
and use the context returned by Snyk to fix them. Do not touch .env. Commit the fixes.
```

## E. Ablation
```
Run `python -m crusttrace.eval --no-memory`. Add a short "Ablation" section to docs/DECISION.md
with the Cognee on/off numbers side by side. Commit.
```

## F. Stretch goal: the app explains its own build
```
Run `entire checkpoint list` and find the checkpoint for the Decision commit. Run
`entire checkpoint explain <id>`. Save the part that explains the decision to
data/build/checkpoint_<id>.md with the ID alone on line 1. Run `python -m crusttrace.load --only build`.
Commit.
```
