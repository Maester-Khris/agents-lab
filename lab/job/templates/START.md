# Start

Your working directory is `/job`. Read `/job/SPEC.md`, check your lane via `$$LANE`, and read `/job/progress.md` first.

## Research Loop
Run this loop until time is nearly up (`$$RUN_MINUTES` minutes in total):
1. Read `/job/ledger.jsonl` and every unread note in `/job/inbox/`.
2. Add new director ideas with `python3 /job/pod/ledger.py add --file /job/ledger.jsonl --json '{...}'` (`source`: `"director"`). Test a director idea under its own id and record its status there; do not add a copy as your own idea. Add your own ideas with `source`: `"lab"`.
3. Write your prediction BEFORE testing: `python3 /job/pod/ledger.py set --file /job/ledger.jsonl --id <id> --status running --disproving-test "..."`.
4. Test the change in `/work/repo` with `$dev_command` (or your own tests) against the unchanged baseline, and append results to `/job/results.jsonl` as one JSON object per line, each carrying `"idea": "<ledger id>"`.
5. Pass long runs to `python3 /job/wrapper/job.py start NAME -- <cmd>` and wait once with `python3 /job/wrapper/job.py wait NAME`.
6. Tell the other researcher what is useful with `python3 /job/pod/finding.py add --file /job/findings.jsonl --finding "..." --evidence <file> --try "..."`.
7. Record the outcome with `python3 /job/pod/ledger.py set --file /job/ledger.jsonl --id <id> --status supported|refuted|inconclusive --result "..." --sample-n <samples> --draws <repeats>`. `supported` or `refuted` needs at least 40 samples and at least 3 draws; with fewer it is recorded as `inconclusive`.
8. Before writing report section 2, read `git diff` against the base and list only changes that are in it. Rewrite `/job/REPORT.md`.

## Finishing and Limits
- Finish `/job/REPORT.md` with the seven sections (`## 1.` to `## 7.`), run `python3 /job/wrapper/check_report.py`, fix what it prints, then set the first line of `/job/progress.md` to `STATUS: DONE`.
- Read-only for the agent: `wrapper/`, `SPEC.md`, `START.md`, `pod/`, `ref/`.
- Keep `/job/progress.md` current. After 3 failed attempts on one step, write `STATUS: BLOCKED` with the finding to `/job/progress.md` and stop.
