# CrustTrace handoff for submission

## Integrated on main

All three branches are merged locally. Nothing has been pushed.

| Merge | Branch | What landed |
| --- | --- | --- |
| `bbeb0c2` | `claude/collector-verify-ba3048` | X and Reddit collection, S8, judges' script and README |
| `ea2362a` | `claude/eval-decision-d19f34` | Memory fixes, verifier, hygiene escalation, fair baseline, decision record and isolated Cognee project export |
| `fdf5d9d` | `claude/ui-demo-1015e6` | Demo UI, API, timeouts, owner chat and feedback |

The only conflict was in `owner.py`. The UI version supplies chat, feedback and timeouts. Ask the Build uses the eval branch's project reader and checkpoint excerpts, wrapped in the UI timeouts. Memory off and placeholder-only input return without inventing answers.

Social pull now passes query and limit to both sources. Doctor hides the key and returns failure on failed checks. The judges' script uses the evaluator's strict exit status. Live grouping skips eval incidents so a simulated complaint can open a real ticket and lot hold.

## Verified on main

The main virtual environment passed compilation, app import and doctor. A full reset loaded all five datasets, including the new Oakland hygiene report. The live models were `qwen3.7-flash` and `qwen-flash`.

- **Control run** passed 8/8 with precision 1.00 and recall 1.00. Seven investigations averaged 10.6 seconds and peaked at 14.7 seconds. First assessment averaged 1.5 seconds and peaked at 2.4 seconds. S7 ended at triage.
- **S8** escalated to the store manager in both modes with no cause or person named.
- **Judges' check** ended in PASS with `bash scripts/verify.sh`.
- **API smoke test** sent `x_1101` first. Mission incident `inc_1` reported sauce lot B-114 (Redfield Tomato Co) as supported. The local ticket and lot hold were done. Replies remained unapproved drafts. Owner chat saved the supplier change to `owner_memory`. The server is stopped.
- **Demo state** already contains the smoke-test incident and owner note. To replay from a clean queue, run `.venv/bin/python -m crusttrace.load --reset` before starting the server. This clears local demo state. Run one load or eval at a time.
- **Ask the Build** answered “Why does CrustTrace compare against control stores?” with both the Cognee project export and Entire checkpoint `01M9Y0FW45AHWQHK4SE3ZYJJ20` as sources. This is the checkpoint for integration result `ad7a931`. Entire reports no checkpoint for the original decision commit `893b65d`. Only the comparison excerpt was loaded into build history. The project export stays outside the operational graph. The optional direct cloud connection still needs server credentials.

See [the decision record](DECISION.md) for the original seven-scenario comparison and ablations. The API smoke test did not cover the entire browser walkthrough.

## Before submission

1. Authenticate with `npx snyk auth`, then run `npx snyk test --file=requirements.txt` and `npx snyk code test`. Review findings before publishing.
2. Confirm the Git author identity and review outgoing Entire checkpoints. The tracked-file scan found zero matches. The integration checkpoint had two broad matches, both scan commands, and zero key-shaped matches. Repeat the checks after further commits. Keep secrets and raw transcripts out of public output.
3. Push main and the intended checkpoints after review. Record a backup demo video and submit by 16:15 PST.
4. Rotate the AIsa key after judging.
