# Goal prompt (session started in /job)
Read SPEC.md, then your own line in /job/pod/lanes/$LANE.md, and progress.md. You are one of two researchers. Do the research-lab job (your run's length in minutes is in `$RUN_MINUTES`) and write /job/REPORT.md.

Order of work:
1. **The wrapper has already run pre-flight.** Read /job/preflight.md and /job/pod/codemap.md; do not repeat the checks.
   If `/job/inbox/OWNER-TASK.md` exists, do it first, before the loop below.
2. Run the research loop until `lab.py` refuses (last 10 minutes of the run, or its row cap) or time is nearly up:
   - Read `/job/ledger.jsonl` and every unread note in `/job/inbox/` (e.g. `NOTE-<n>.md`).
   - Add director's new ideas to `/job/ledger.jsonl` via `python3 /job/pod/ledger.py add --file /job/ledger.jsonl --json '{...}'` (`source` `"director"`). Add your own ideas with `source` `"lab"`.
   - Pick the top open idea and write the prediction BEFORE testing (`python3 /job/pod/ledger.py set --file /job/ledger.jsonl --id <id> --status running --disproving-test "..."`).
   - From `/work/repo/backend`, run `. /job/pod/eval-env.sh; python3 /job/pod/lab.py test --idea <id> --model <m> --set /job/ref/sets/dev.jsonl --out /job/results.jsonl [--variant /job/variants/x.py] [--ids ...]`. Compare with the unchanged classifier on the same transcripts and model (for the model under test: `/job/ref/the floor file named in /job/pod/RUN.md`). Variant files in `/job/variants/` may define `transform(messages)->messages` and/or raise-only `post(severity, transcript)->str`.
   - Ideas about which QUESTIONS get asked cannot be judged by replay: use `/job/pod/eval_runner.py` on cases `18,3,9,22`.
   - When you learn something the other researcher can use, tell them: `python3 /job/pod/finding.py add --file /job/findings.jsonl --finding "..." --evidence <file> --try "what they should try"`. The director reads it.
   - Record the outcome with `python3 /job/pod/ledger.py set --file /job/ledger.jsonl --id <id> --status supported|refuted|inconclusive --result "..."`.
   - Rewrite `/job/REPORT.md` (paste tables from `python3 /job/pod/lab.py summary --out /job/results.jsonl`, never type by hand; never claim a win).
   - Read `/job/inbox/` and repeat. Finish the current test before following a new director direction; a director idea may be refuted with evidence.
3. Finish `/job/REPORT.md` with the seven numbered sections (`## 1.` to `## 7.`), run `python3 /job/wrapper/check_report.py`, fix what it prints, then set the first line of `progress.md` to `STATUS: DONE`.

wrapper/, SPEC.md, START.md, pod/ and ref/ are read-only for you; `/job/results.jsonl` is written only by `lab.py`. Keep `progress.md` current (first line `STATUS: ...`); update it after every test. After 3 failed attempts on one step, set `STATUS: BLOCKED` with the finding and stop.
